import os
import html
import time
import asyncio
from datetime import datetime, timezone
import pyrogram
from pyrogram import Client, filters, enums
from pyrogram.errors import (
    FloodWait,
    UserIsBlocked,
    InputUserDeactivated,
    UserAlreadyParticipant,
    InviteHashExpired,
    UsernameNotOccupied,
)
from pyrogram.types import (
    InlineKeyboardMarkup,
    InlineKeyboardButton,
    Message,
    CallbackQuery,
)
from config import (
    API_ID,
    API_HASH,
    ERROR_MESSAGE,
    LOGIN_SYSTEM,
    STRING_SESSION,
    CHANNEL_ID,
    WAITING_TIME,
)
from database.db import db
from TechVJ.strings import HELP_TXT
from bot import TechVJUser

try:
    from config import ADMINS as CONFIG_ADMINS
except ImportError:
    CONFIG_ADMINS = []

try:
    from config import LOG_CHANNEL
except ImportError:
    LOG_CHANNEL = 0

try:
    from config import ACTIVE_USER_DAYS
except ImportError:
    ACTIVE_USER_DAYS = 7


class batch_temp(object):
    IS_BATCH = {}


def _safe_remove(path: str | None):
    if path and os.path.exists(path):
        try:
            os.remove(path)
        except Exception:
            pass


def _human_size(num_bytes: int) -> str:
    size = float(max(num_bytes, 0))
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024.0 or unit == "TB":
            return f"{size:.1f} {unit}" if unit != "B" else f"{int(size)} B"
        size /= 1024.0
    return f"{size:.1f} TB"


def _human_eta(seconds: float) -> str:
    if seconds <= 0 or seconds == float("inf"):
        return "0s"
    secs = int(seconds)
    mins, sec = divmod(secs, 60)
    hrs, mins = divmod(mins, 60)
    if hrs > 0:
        return f"{hrs}h {mins}m {sec}s"
    if mins > 0:
        return f"{mins}m {sec}s"
    return f"{sec}s"


def _make_bar(pct: float, length: int = 10) -> str:
    filled = max(0, min(length, int((pct / 100.0) * length)))
    return "■" * filled + "□" * (length - filled)


async def send_log(client: Client, text: str):
    if not LOG_CHANNEL:
        return
    try:
        await client.send_message(
            int(LOG_CHANNEL),
            text,
            parse_mode=enums.ParseMode.HTML,
            disable_web_page_preview=True,
        )
    except Exception as e:
        print(f"[log channel error] {e}")


async def is_admin(user_id: int) -> bool:
    if user_id in [int(x) for x in CONFIG_ADMINS if str(x).lstrip("-").isdigit()]:
        return True
    try:
        return await db.is_db_admin(user_id)
    except Exception:
        return False


async def check_user_access(user_id: int) -> tuple[bool, str, datetime | None]:
    if await is_admin(user_id):
        return True, "admin", None
    try:
        exp = await db.get_subscription(user_id)
        if exp:
            return True, "subscriber", exp
    except Exception as e:
        print(f"[subscription check error] {e}")
    return False, "none", None


def subscription_window_markup() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("💳 Check My Status", callback_data="sub_status"),
                InlineKeyboardButton("📩 Contact Admin", url="https://t.me/kingvj01"),
            ]
        ]
    )


async def send_subscription_window(client: Client, chat_id: int, reply_to_id: int | None = None):
    text = (
        "<b>🔒 Subscription Required</b>\n\n"
        "Your account does not currently have an active subscription plan.\n"
        "• <b>Admins:</b> Unlimited access\n"
        "• <b>Subscribers:</b> Active plan required\n\n"
        "Contact an admin to activate or renew your subscription."
    )
    await client.send_message(
        chat_id=chat_id,
        text=text,
        reply_markup=subscription_window_markup(),
        reply_to_message_id=reply_to_id,
        parse_mode=enums.ParseMode.HTML,
    )


async def progress(current: int, total: int, status_msg: Message, stage: str, state: dict):
    if not total or total <= 0:
        return

    now = time.monotonic()
    pct = min(100.0, max(0.0, (current * 100.0) / total))

    last_time = state.get("last_time")
    last_bytes = state.get("last_bytes", 0)
    speed = state.get("speed", 0.0)

    if last_time is not None and (now - last_time) > 0:
        delta_bytes = max(0, current - last_bytes)
        inst_speed = delta_bytes / (now - last_time)
        speed = inst_speed if speed == 0.0 else (0.7 * speed + 0.3 * inst_speed)
        state["speed"] = speed

    remaining_bytes = max(0, total - current)
    eta_text = _human_eta(remaining_bytes / speed) if speed > 1 else "calculating..."
    speed_text = f"{_human_size(int(speed))}/s" if speed > 0 else "0 B/s"

    is_done = current >= total
    if not is_done and last_time is not None and (now - last_time) < 2.5:
        return

    state["last_time"] = now
    state["last_bytes"] = current

    bar = _make_bar(pct)
    text = (
        f"**{stage}**\n"
        f"`[{bar}]` **{pct:.1f}%**\n"
        f"**Done:** `{_human_size(current)}` / `{_human_size(total)}`\n"
        f"**Speed:** `{speed_text}` | **ETA:** `{eta_text}`"
    )
    try:
        await status_msg.edit_text(text)
    except FloodWait as fw:
        await asyncio.sleep(fw.value + 1)
    except Exception:
        pass


@Client.on_message(filters.command(["start"]))
async def send_start(client: Client, message: Message):
    if not message.from_user:
        return
    uid = message.from_user.id
    fname = message.from_user.first_name or "User"

    is_new = False
    try:
        is_new = not await db.is_user_exist(uid)
        if is_new:
            await db.add_user(uid, fname)
        await db.touch_user(uid, fname)
    except Exception as e:
        print(f"[start db error] {e}")

    if is_new:
        await send_log(
            client,
            f"<b>🆕 New User Started Bot</b>\n"
            f"• <b>Name:</b> {html.escape(fname)}\n"
            f"• <b>User ID:</b> <code>{uid}</code>",
        )

    allowed, role, exp = await check_user_access(uid)
    if role == "admin":
        access_line = "<b>Access:</b> Unlimited (Admin)"
    elif role == "subscriber" and exp:
        access_line = f"<b>Access:</b> Active until <code>{exp.strftime('%Y-%m-%d %H:%M UTC')}</code>"
    else:
        access_line = "<b>Access:</b> No active subscription"

    buttons = [
        [InlineKeyboardButton("❣️ Developer", url="https://t.me/kingvj01")],
        [
            InlineKeyboardButton("🔍 sᴜᴘᴘᴏʀᴛ ɢʀᴏᴜᴘ", url="https://t.me/vj_bot_disscussion"),
            InlineKeyboardButton("🤖 ᴜᴘᴅᴀᴛᴇ ᴄʜᴀɴɴᴇʟ", url="https://t.me/vj_bots"),
        ],
    ]
    if not allowed:
        buttons.insert(0, [InlineKeyboardButton("🔒 Subscription Info", callback_data="sub_status")])

    reply_markup = InlineKeyboardMarkup(buttons)
    await client.send_message(
        chat_id=message.chat.id,
        text=(
            f"<b>👋 Hi {message.from_user.mention}, I am Save Restricted Content Bot, "
            f"I can send you restricted content by its post link.\n\n"
            f"{access_line}\n"
            f"For downloading restricted content /login first.\n\n"
            f"Know how to use bot by - /help</b>"
        ),
        reply_markup=reply_markup,
        reply_to_message_id=message.id,
        parse_mode=enums.ParseMode.HTML,
    )


@Client.on_message(filters.command(["help"]))
async def send_help(client: Client, message: Message):
    if message.from_user:
        try:
            await db.touch_user(message.from_user.id, message.from_user.first_name or "User")
        except Exception:
            pass
    await client.send_message(
        chat_id=message.chat.id,
        text=f"{HELP_TXT}",
    )


@Client.on_message(filters.command(["cancel"]))
async def send_cancel(client: Client, message: Message):
    if not message.from_user:
        return
    batch_temp.IS_BATCH[message.from_user.id] = True
    await client.send_message(
        chat_id=message.chat.id,
        text="**Batch Successfully Cancelled.**",
    )


@Client.on_callback_query(filters.regex(r"^sub_status$"))
async def cb_sub_status(client: Client, query: CallbackQuery):
    if not query.from_user:
        return
    uid = query.from_user.id
    _, role, exp = await check_user_access(uid)
    if role == "admin":
        msg = "Admin account: Unlimited access enabled."
    elif role == "subscriber" and exp:
        msg = f"Subscription active until {exp.strftime('%Y-%m-%d %H:%M UTC')}."
    else:
        msg = "No active subscription found. Contact an admin to get access."
    await query.answer(msg, show_alert=True)


# ----------------- ADMIN & SUBSCRIPTION COMMANDS -----------------

def admin_panel_markup() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("🟢 Active Users", callback_data="adm_active"),
                InlineKeyboardButton("📊 Stats", callback_data="adm_stats"),
            ],
            [
                InlineKeyboardButton("🛡️ Admins List", callback_data="adm_list"),
            ],
        ]
    )


@Client.on_message(filters.command(["admin"]))
async def admin_panel_cmd(client: Client, message: Message):
    if not message.from_user or not await is_admin(message.from_user.id):
        return
    text = (
        "<b>🛠️ Admin Control Panel</b>\n\n"
        "<b>Subscription Commands:</b>\n"
        "• <code>/addsub &lt;user_id&gt; &lt;days&gt;</code>\n"
        "• <code>/removesub &lt;user_id&gt;</code>\n"
        "• <code>/checksub [user_id]</code>\n\n"
        "<b>Admin &amp; Broadcast Commands:</b>\n"
        "• <code>/addadmin &lt;user_id&gt;</code>\n"
        "• <code>/deladmin &lt;user_id&gt;</code>\n"
        "• Reply to a post and send <code>/broadcast</code>"
    )
    await client.send_message(
        chat_id=message.chat.id,
        text=text,
        reply_markup=admin_panel_markup(),
        reply_to_message_id=message.id,
        parse_mode=enums.ParseMode.HTML,
    )


@Client.on_callback_query(filters.regex(r"^adm_(active|stats|list)$"))
async def cb_admin_panel(client: Client, query: CallbackQuery):
    if not query.from_user or not await is_admin(query.from_user.id):
        await query.answer("Admin only.", show_alert=True)
        return

    action = query.data.split("_", 1)[1]
    if action == "active":
        total = await db.get_total_users_count()
        active = await db.get_active_users_count(ACTIVE_USER_DAYS)
        text = (
            f"<b>🟢 Active Users ({ACTIVE_USER_DAYS}d window)</b>\n\n"
            f"• <b>Active Users:</b> <code>{active}</code>\n"
            f"• <b>Total Registered Users:</b> <code>{total}</code>"
        )
        await query.message.edit_text(
            text, reply_markup=admin_panel_markup(), parse_mode=enums.ParseMode.HTML
        )
        await query.answer(f"Active ({ACTIVE_USER_DAYS}d): {active}")

    elif action == "stats":
        total = await db.get_total_users_count()
        active = await db.get_active_users_count(ACTIVE_USER_DAYS)
        subs = await db.count_active_subscriptions()
        text = (
            "<b>📊 Bot Statistics</b>\n\n"
            f"• <b>Total Users:</b> <code>{total}</code>\n"
            f"• <b>Active Users ({ACTIVE_USER_DAYS}d):</b> <code>{active}</code>\n"
            f"• <b>Active Subscriptions:</b> <code>{subs}</code>"
        )
        await query.message.edit_text(
            text, reply_markup=admin_panel_markup(), parse_mode=enums.ParseMode.HTML
        )
        await query.answer()

    elif action == "list":
        db_admins = await db.get_db_admins()
        cfg_admins = [int(x) for x in CONFIG_ADMINS if str(x).lstrip("-").isdigit()]
        all_admins = sorted(set(cfg_admins + db_admins))
        lines = "\n".join(f"• <code>{aid}</code>" for aid in all_admins) or "• None"
        text = f"<b>🛡️ Admins (Unlimited Access)</b>\n\n{lines}"
        await query.message.edit_text(
            text, reply_markup=admin_panel_markup(), parse_mode=enums.ParseMode.HTML
        )
        await query.answer()


@Client.on_message(filters.command(["addsub"]))
async def add_sub_cmd(client: Client, message: Message):
    if not message.from_user or not await is_admin(message.from_user.id):
        return
    parts = (message.text or "").split()
    if len(parts) < 3 or not parts[1].isdigit() or not parts[2].isdigit():
        await message.reply_text("Usage: `/addsub <user_id> <days>`")
        return
    target_id = int(parts[1])
    days = int(parts[2])
    if days <= 0:
        await message.reply_text("Days must be greater than 0.")
        return
    exp = await db.set_subscription(target_id, days)
    exp_str = exp.strftime("%Y-%m-%d %H:%M UTC")
    await message.reply_text(
        f"✅ Subscription added for `{target_id}` (+{days} days).\nExpires: `{exp_str}`"
    )
    await send_log(
        client,
        f"<b>💳 Subscription Granted</b>\n"
        f"• <b>User ID:</b> <code>{target_id}</code>\n"
        f"• <b>Days:</b> <code>{days}</code>\n"
        f"• <b>Expires:</b> <code>{exp_str}</code>\n"
        f"• <b>By Admin:</b> <code>{message.from_user.id}</code>",
    )


@Client.on_message(filters.command(["removesub"]))
async def remove_sub_cmd(client: Client, message: Message):
    if not message.from_user or not await is_admin(message.from_user.id):
        return
    parts = (message.text or "").split()
    if len(parts) < 2 or not parts[1].isdigit():
        await message.reply_text("Usage: `/removesub <user_id>`")
        return
    target_id = int(parts[1])
    await db.remove_subscription(target_id)
    await message.reply_text(f"🗑️ Subscription removed for `{target_id}`.")
    await send_log(
        client,
        f"<b>🗑️ Subscription Removed</b>\n"
        f"• <b>User ID:</b> <code>{target_id}</code>\n"
        f"• <b>By Admin:</b> <code>{message.from_user.id}</code>",
    )


@Client.on_message(filters.command(["checksub"]))
async def check_sub_cmd(client: Client, message: Message):
    if not message.from_user:
        return
    parts = (message.text or "").split()
    if len(parts) >= 2 and parts[1].isdigit() and await is_admin(message.from_user.id):
        target_id = int(parts[1])
    else:
        target_id = message.from_user.id

    _, role, exp = await check_user_access(target_id)
    if role == "admin":
        await message.reply_text(f"User `{target_id}` is an **Admin** (unlimited access).")
    elif role == "subscriber" and exp:
        await message.reply_text(
            f"User `{target_id}` has an **Active Subscription** until `{exp.strftime('%Y-%m-%d %H:%M UTC')}`."
        )
    else:
        await message.reply_text(f"User `{target_id}` has **no active subscription**.")


@Client.on_message(filters.command(["addadmin"]))
async def add_admin_cmd(client: Client, message: Message):
    if not message.from_user or not await is_admin(message.from_user.id):
        return
    parts = (message.text or "").split()
    if len(parts) < 2 or not parts[1].isdigit():
        await message.reply_text("Usage: `/addadmin <user_id>`")
        return
    target_id = int(parts[1])
    await db.add_db_admin(target_id)
    await message.reply_text(f"🛡️ Promoted `{target_id}` to Admin (unlimited access).")
    await send_log(
        client,
        f"<b>🛡️ Admin Promoted</b>\n"
        f"• <b>New Admin ID:</b> <code>{target_id}</code>\n"
        f"• <b>Promoted By:</b> <code>{message.from_user.id}</code>",
    )


@Client.on_message(filters.command(["deladmin"]))
async def del_admin_cmd(client: Client, message: Message):
    if not message.from_user or not await is_admin(message.from_user.id):
        return
    parts = (message.text or "").split()
    if len(parts) < 2 or not parts[1].isdigit():
        await message.reply_text("Usage: `/deladmin <user_id>`")
        return
    target_id = int(parts[1])
    await db.remove_db_admin(target_id)
    await message.reply_text(f"⬇️ Removed `{target_id}` from database admins.")
    await send_log(
        client,
        f"<b>⬇️ Admin Demoted</b>\n"
        f"• <b>User ID:</b> <code>{target_id}</code>\n"
        f"• <b>By Admin:</b> <code>{message.from_user.id}</code>",
    )


@Client.on_message(filters.command(["broadcast"]))
async def broadcast_cmd(client: Client, message: Message):
    if not message.from_user or not await is_admin(message.from_user.id):
        return
    if not message.reply_to_message:
        await message.reply_text("Reply to a message with `/broadcast` to send it to users.")
        return

    bmsg = await message.reply_text("**Starting broadcast...**")
    sent = 0
    failed = 0
    total = 0

    cursor = db.get_all_users()
    async for user in cursor:
        uid = user.get("id")
        if not uid:
            continue
        total += 1
        try:
            await message.reply_to_message.copy(chat_id=int(uid))
            sent += 1
        except FloodWait as fw:
            await asyncio.sleep(fw.value + 1)
            try:
                await message.reply_to_message.copy(chat_id=int(uid))
                sent += 1
            except Exception:
                failed += 1
        except (UserIsBlocked, InputUserDeactivated):
            failed += 1
        except Exception:
            failed += 1

        if total % 25 == 0:
            try:
                await bmsg.edit_text(
                    f"**Broadcasting...**\nProcessed: `{total}` | Sent: `{sent}` | Failed: `{failed}`"
                )
            except Exception:
                pass
        await asyncio.sleep(0.05)

    summary = (
        f"**Broadcast Complete**\n"
        f"• Total Checked: `{total}`\n"
        f"• Delivered: `{sent}`\n"
        f"• Failed/Blocked: `{failed}`"
    )
    try:
        await bmsg.edit_text(summary)
    except Exception:
        pass

    await send_log(
        client,
        f"<b>📢 Broadcast Completed</b>\n"
        f"• <b>Admin:</b> <code>{message.from_user.id}</code>\n"
        f"• <b>Total:</b> <code>{total}</code>\n"
        f"• <b>Sent:</b> <code>{sent}</code>\n"
        f"• <b>Failed:</b> <code>{failed}</code>",
    )


# ----------------- MAIN LINK & BATCH HANDLER -----------------

@Client.on_message(filters.text)
async def save(client: Client, message: Message):
    if not message.from_user or not message.text:
        return
    if message.text.startswith("/"):
        return

    user_id = message.from_user.id
    first_name = message.from_user.first_name or "User"

    try:
        await db.touch_user(user_id, first_name)
    except Exception:
        pass

    allowed, _, _ = await check_user_access(user_id)
    if not allowed:
        await send_subscription_window(client, message.chat.id, reply_to_id=message.id)
        return

    if (
        "https://t.me/+" in message.text or "https://t.me/joinchat/" in message.text
    ) and LOGIN_SYSTEM is False:
        if TechVJUser is None:
            await client.send_message(
                message.chat.id, "String Session is not Set", reply_to_message_id=message.id
            )
            return
        try:
            await TechVJUser.join_chat(message.text)
            await client.send_message(
                message.chat.id, "Chat Joined", reply_to_message_id=message.id
            )
        except UserAlreadyParticipant:
            await client.send_message(
                message.chat.id, "Chat already Joined", reply_to_message_id=message.id
            )
        except InviteHashExpired:
            await client.send_message(
                message.chat.id, "Invalid Link", reply_to_message_id=message.id
            )
        except Exception as e:
            await client.send_message(
                message.chat.id, f"Error : {e}", reply_to_message_id=message.id
            )
        return

    if "https://t.me/" in message.text:
        if batch_temp.IS_BATCH.get(user_id) is False:
            return await message.reply_text(
                "**One Task Is Already Processing. Wait For Complete It. "
                "If You Want To Cancel This Task Then Use - /cancel**"
            )

        datas = message.text.split("/")
        temp = datas[-1].replace("?single", "").split("-")
        try:
            fromID = int(temp[0].strip())
            toID = int(temp[1].strip()) if len(temp) > 1 else fromID
        except ValueError:
            await message.reply_text("**Invalid message ID in link.**")
            return

        acc = None
        connected_temp_client = False

        if LOGIN_SYSTEM is True:
            user_data = await db.get_session(user_id)
            if user_data is None:
                await message.reply(
                    "**For Downloading Restricted Content You Have To /login First.**"
                )
                return
            api_id = await db.get_api_id(user_id)
            api_hash = await db.get_api_hash(user_id)
            if not api_id or not api_hash:
                await message.reply("**API credentials missing. Please /login again.**")
                return
            try:
                acc = Client(
                    f"saverestricted_{user_id}",
                    session_string=user_data,
                    api_hash=api_hash,
                    api_id=int(api_id),
                )
                await acc.connect()
                connected_temp_client = True
            except Exception:
                return await message.reply(
                    "**Your Login Session Expired. So /logout First Then Login Again By - /login**"
                )
        else:
            if TechVJUser is None:
                await client.send_message(
                    message.chat.id,
                    "**String Session is not Set**",
                    reply_to_message_id=message.id,
                )
                return
            acc = TechVJUser

        batch_temp.IS_BATCH[user_id] = False
        await send_log(
            client,
            f"<b>📥 Batch Task Started</b>\n"
            f"• <b>User ID:</b> <code>{user_id}</code>\n"
            f"• <b>Chat ID:</b> <code>{message.chat.id}</code>\n"
            f"• <b>Range:</b> <code>{fromID} - {toID}</code>",
        )
        try:
            for msgid in range(fromID, toID + 1):
                if batch_temp.IS_BATCH.get(user_id):
                    break

                if "https://t.me/c/" in message.text:
                    if len(datas) < 5:
                        break
                    chatid = int("-100" + datas[4])
                    try:
                        await handle_private(client, acc, message, chatid, msgid)
                    except Exception as e:
                        print(f"[handle_private /c/ error] {e}")
                        await send_log(
                            client,
                            f"<b>⚠️ Task Error (/c/)</b>\n• <b>User:</b> <code>{user_id}</code>\n• <b>Error:</b> <code>{html.escape(str(e))}</code>",
                        )
                        if ERROR_MESSAGE is True:
                            await client.send_message(
                                message.chat.id, f"Error: {e}", reply_to_message_id=message.id
                            )

                elif "https://t.me/b/" in message.text:
                    if len(datas) < 5:
                        break
                    username = datas[4]
                    try:
                        await handle_private(client, acc, message, username, msgid)
                    except Exception as e:
                        print(f"[handle_private /b/ error] {e}")
                        await send_log(
                            client,
                            f"<b>⚠️ Task Error (/b/)</b>\n• <b>User:</b> <code>{user_id}</code>\n• <b>Error:</b> <code>{html.escape(str(e))}</code>",
                        )
                        if ERROR_MESSAGE is True:
                            await client.send_message(
                                message.chat.id, f"Error: {e}", reply_to_message_id=message.id
                            )

                else:
                    if len(datas) < 4:
                        break
                    username = datas[3]
                    try:
                        msg = await client.get_messages(username, msgid)
                    except UsernameNotOccupied:
                        await client.send_message(
                            message.chat.id,
                            "The username is not occupied by anyone",
                            reply_to_message_id=message.id,
                        )
                        return
                    try:
                        await client.copy_message(
                            message.chat.id, msg.chat.id, msg.id, reply_to_message_id=message.id
                        )
                    except Exception:
                        try:
                            await handle_private(client, acc, message, username, msgid)
                        except Exception as e:
                            print(f"[public fallback error] {e}")
                            await send_log(
                                client,
                                f"<b>⚠️ Task Error (public)</b>\n• <b>User:</b> <code>{user_id}</code>\n• <b>Error:</b> <code>{html.escape(str(e))}</code>",
                            )
                            if ERROR_MESSAGE is True:
                                await client.send_message(
                                    message.chat.id,
                                    f"Error: {e}",
                                    reply_to_message_id=message.id,
                                )

                if WAITING_TIME and int(WAITING_TIME) > 0:
                    await asyncio.sleep(int(WAITING_TIME))
        finally:
            if connected_temp_client and acc is not None:
                try:
                    await acc.disconnect()
                except Exception:
                    pass
            batch_temp.IS_BATCH[user_id] = True


async def handle_private(client: Client, acc, message: Message, chatid, msgid: int):
    if not message.from_user:
        return
    user_id = message.from_user.id
    msg: Message = await acc.get_messages(chatid, msgid)
    if not msg or msg.empty:
        return
    msg_type = get_message_type(msg)
    if not msg_type:
        return

    chat = message.chat.id
    reply_id = message.id

    if batch_temp.IS_BATCH.get(user_id):
        return

    if msg_type == "Text":
        try:
            safe_text = html.escape(msg.text or "")
            await client.send_message(
                chat,
                safe_text,
                reply_to_message_id=reply_id,
                parse_mode=enums.ParseMode.HTML,
            )
        except Exception as e:
            print(f"[send text error] {e}")
            if ERROR_MESSAGE is True:
                await client.send_message(
                    message.chat.id,
                    f"Error: {html.escape(str(e))}",
                    reply_to_message_id=message.id,
                    parse_mode=enums.ParseMode.HTML,
                )
        return

    file = None
    ph_path = None
    smsg = None
    dl_state = {"last_time": None, "last_bytes": 0, "speed": 0.0}
    ul_state = {"last_time": None, "last_bytes": 0, "speed": 0.0}

    try:
        smsg = await client.send_message(
            message.chat.id,
            "**Downloading**\n`[□□□□□□□□□□]` **0.0%**",
            reply_to_message_id=message.id,
        )
        try:
            file = await acc.download_media(
                msg, progress=progress, progress_args=(smsg, "Downloading", dl_state)
            )
        except Exception as e:
            print(f"[download_media error] {e}")
            if ERROR_MESSAGE is True:
                await client.send_message(
                    message.chat.id,
                    f"Download Error: {html.escape(str(e))}",
                    reply_to_message_id=message.id,
                    parse_mode=enums.ParseMode.HTML,
                )
            return

        if not file or batch_temp.IS_BATCH.get(user_id):
            return

        try:
            await smsg.edit_text("**Uploading**\n`[□□□□□□□□□□]` **0.0%**")
        except Exception:
            pass

        caption = html.escape(msg.caption) if msg.caption else None

        if msg_type == "Document":
            try:
                if msg.document and msg.document.thumbs:
                    ph_path = await acc.download_media(msg.document.thumbs[0].file_id)
            except Exception:
                ph_path = None
            try:
                await client.send_document(
                    chat,
                    file,
                    thumb=ph_path,
                    caption=caption,
                    reply_to_message_id=reply_id,
                    parse_mode=enums.ParseMode.HTML,
                    progress=progress,
                    progress_args=(smsg, "Uploading", ul_state),
                )
            except Exception as e:
                print(f"[send_document error] {e}")
                if ERROR_MESSAGE is True:
                    await client.send_message(
                        message.chat.id,
                        f"Upload Error: {html.escape(str(e))}",
                        reply_to_message_id=message.id,
                        parse_mode=enums.ParseMode.HTML,
                    )

        elif msg_type == "Video":
            try:
                if msg.video and msg.video.thumbs:
                    ph_path = await acc.download_media(msg.video.thumbs[0].file_id)
            except Exception:
                ph_path = None
            try:
                await client.send_video(
                    chat,
                    file,
                    duration=msg.video.duration,
                    width=msg.video.width,
                    height=msg.video.height,
                    thumb=ph_path,
                    caption=caption,
                    reply_to_message_id=reply_id,
                    parse_mode=enums.ParseMode.HTML,
                    progress=progress,
                    progress_args=(smsg, "Uploading", ul_state),
                )
            except Exception as e:
                print(f"[send_video error] {e}")
                if ERROR_MESSAGE is True:
                    await client.send_message(
                        message.chat.id,
                        f"Upload Error: {html.escape(str(e))}",
                        reply_to_message_id=message.id,
                        parse_mode=enums.ParseMode.HTML,
                    )

        elif msg_type == "Animation":
            try:
                await client.send_animation(
                    chat,
                    file,
                    caption=caption,
                    reply_to_message_id=reply_id,
                    parse_mode=enums.ParseMode.HTML,
                )
            except Exception as e:
                print(f"[send_animation error] {e}")
                if ERROR_MESSAGE is True:
                    await client.send_message(
                        message.chat.id,
                        f"Upload Error: {html.escape(str(e))}",
                        reply_to_message_id=message.id,
                        parse_mode=enums.ParseMode.HTML,
                    )

        elif msg_type == "Sticker":
            try:
                await client.send_sticker(
                    chat,
                    file,
                    reply_to_message_id=reply_id,
                )
            except Exception as e:
                print(f"[send_sticker error] {e}")
                if ERROR_MESSAGE is True:
                    await client.send_message(
                        message.chat.id,
                        f"Upload Error: {html.escape(str(e))}",
                        reply_to_message_id=message.id,
                        parse_mode=enums.ParseMode.HTML,
                    )

        elif msg_type == "Voice":
            try:
                await client.send_voice(
                    chat,
                    file,
                    caption=caption,
                    reply_to_message_id=reply_id,
                    parse_mode=enums.ParseMode.HTML,
                    progress=progress,
                    progress_args=(smsg, "Uploading", ul_state),
                )
            except Exception as e:
                print(f"[send_voice error] {e}")
                if ERROR_MESSAGE is True:
                    await client.send_message(
                        message.chat.id,
                        f"Upload Error: {html.escape(str(e))}",
                        reply_to_message_id=message.id,
                        parse_mode=enums.ParseMode.HTML,
                    )

        elif msg_type == "Audio":
            try:
                if msg.audio and msg.audio.thumbs:
                    ph_path = await acc.download_media(msg.audio.thumbs[0].file_id)
            except Exception:
                ph_path = None
            try:
                await client.send_audio(
                    chat,
                    file,
                    thumb=ph_path,
                    caption=caption,
                    reply_to_message_id=reply_id,
                    parse_mode=enums.ParseMode.HTML,
                    progress=progress,
                    progress_args=(smsg, "Uploading", ul_state),
                )
            except Exception as e:
                print(f"[send_audio error] {e}")
                if ERROR_MESSAGE is True:
                    await client.send_message(
                        message.chat.id,
                        f"Upload Error: {html.escape(str(e))}",
                        reply_to_message_id=message.id,
                        parse_mode=enums.ParseMode.HTML,
                    )

        elif msg_type == "Photo":
            try:
                await client.send_photo(
                    chat,
                    file,
                    caption=caption,
                    reply_to_message_id=reply_id,
                    parse_mode=enums.ParseMode.HTML,
                )
            except Exception as e:
                print(f"[send_photo error] {e}")
                if ERROR_MESSAGE is True:
                    await client.send_message(
                        message.chat.id,
                        f"Upload Error: {html.escape(str(e))}",
                        reply_to_message_id=message.id,
                        parse_mode=enums.ParseMode.HTML,
                    )
    finally:
        _safe_remove(file)
        _safe_remove(ph_path)
        if smsg:
            try:
                await client.delete_messages(message.chat.id, [smsg.id])
            except Exception:
                pass


def get_message_type(msg: pyrogram.types.messages_and_media.message.Message):
    if getattr(msg, "document", None):
        return "Document"
    if getattr(msg, "video", None):
        return "Video"
    if getattr(msg, "animation", None):
        return "Animation"
    if getattr(msg, "sticker", None):
        return "Sticker"
    if getattr(msg, "voice", None):
        return "Voice"
    if getattr(msg, "audio", None):
        return "Audio"
    if getattr(msg, "photo", None):
        return "Photo"
    if getattr(msg, "text", None):
        return "Text"
    return None
