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


_RUNTIME_FORWARD_MODE = "user"  # "user" | "bot_anon"
_RUNTIME_USER_ACTIVITY = {}


def _safe_remove(path: str | None):
    if path and os.path.exists(path):
        try:
            os.remove(path)
        except Exception:
            pass


def _human_size(num_bytes: int) -> str:
    size = float(max(num_bytes or 0, 0))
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


async def safe_tg_call(coro_factory, retries: int = 6, label: str = "tg"):
    for attempt in range(1, retries + 1):
        try:
            return await coro_factory()
        except FloodWait as fw:
            wait_s = int(getattr(fw, "value", None) or getattr(fw, "x", 15))
            sleep_for = wait_s + 2
            print(f"[FloodWait] {label} attempt {attempt}/{retries} sleeping {sleep_for}s")
            await asyncio.sleep(sleep_for)
    raise RuntimeError(f"Exceeded FloodWait retries for {label}")


async def send_log(client: Client, text: str):
    if not LOG_CHANNEL:
        return
    try:
        await safe_tg_call(
            lambda: client.send_message(
                int(LOG_CHANNEL),
                text,
                parse_mode=enums.ParseMode.HTML,
                disable_web_page_preview=True,
            ),
            retries=4,
            label="send_log",
        )
    except Exception as e:
        print(f"[log channel error] {e}")


def _extract_media_meta(msg: Message) -> tuple[str, str, int]:
    if getattr(msg, "document", None):
        d = msg.document
        return "Document", d.file_name or "document", int(getattr(d, "file_size", 0) or 0)
    if getattr(msg, "video", None):
        v = msg.video
        return "Video", v.file_name or "video.mp4", int(getattr(v, "file_size", 0) or 0)
    if getattr(msg, "animation", None):
        a = msg.animation
        return "Animation", a.file_name or "animation.mp4", int(getattr(a, "file_size", 0) or 0)
    if getattr(msg, "audio", None):
        au = msg.audio
        return "Audio", au.file_name or "audio.mp3", int(getattr(au, "file_size", 0) or 0)
    if getattr(msg, "voice", None):
        vo = msg.voice
        return "Voice", "voice.ogg", int(getattr(vo, "file_size", 0) or 0)
    if getattr(msg, "photo", None):
        p = msg.photo
        return "Photo", "photo.jpg", int(getattr(p, "file_size", 0) or 0)
    if getattr(msg, "sticker", None):
        s = msg.sticker
        return "Sticker", s.file_unique_id or "sticker", int(getattr(s, "file_size", 0) or 0)
    if getattr(msg, "text", None):
        txt = msg.text or ""
        return "Text", "text_message", len(txt.encode("utf-8"))
    return "Unknown", "n/a", 0


def _fmt_chat(chat_obj_or_id) -> str:
    if isinstance(chat_obj_or_id, pyrogram.types.Chat):
        title = (
            chat_obj_or_id.title
            or chat_obj_or_id.first_name
            or chat_obj_or_id.username
            or "chat"
        )
        return f"{html.escape(title)} (<code>{chat_obj_or_id.id}</code>)"
    return f"<code>{html.escape(str(chat_obj_or_id))}</code>"


async def record_activity(
    user_id: int, fname: str = "User", username: str | None = None, is_task: bool = False
):
    now = time.time()
    rec = _RUNTIME_USER_ACTIVITY.setdefault(
        user_id, {"first_seen": now, "last_seen": now, "events": 0, "tasks": 0}
    )
    rec["last_seen"] = now
    rec["events"] += 1
    if is_task:
        rec["tasks"] += 1
    try:
        await db.touch_user(user_id, fname, username=username)
    except TypeError:
        try:
            await db.touch_user(user_id, fname)
        except Exception:
            pass
    except Exception:
        pass
    if hasattr(db, "record_user_event"):
        try:
            await db.record_user_event(user_id, is_task=is_task)
        except Exception:
            pass


async def get_user_breakdown() -> dict:
    now = time.time()
    active_window = int(ACTIVE_USER_DAYS) * 86400

    if hasattr(db, "get_user_stats_breakdown"):
        try:
            stats = await db.get_user_stats_breakdown(int(ACTIVE_USER_DAYS))
            if isinstance(stats, dict) and "total" in stats:
                return stats
        except Exception:
            pass

    docs = []
    try:
        cursor = db.get_all_users()
        if hasattr(cursor, "__await__"):
            cursor = await cursor
        async for u in cursor:
            docs.append(u)
    except Exception:
        pass

    total = len(docs) if docs else len(_RUNTIME_USER_ACTIVITY)
    active = 0
    inactive = 0
    one_time = 0

    for u in docs:
        uid = u.get("id") or u.get("_id")
        mem = _RUNTIME_USER_ACTIVITY.get(uid, {})
        last_seen = u.get("last_active") or u.get("last_seen") or mem.get("last_seen") or u.get("joined_at") or now
        if isinstance(last_seen, datetime):
            last_seen = last_seen.timestamp()
        events = u.get("events", mem.get("events", 1))
        if (now - float(last_seen)) <= active_window:
            active += 1
        else:
            inactive += 1
        if int(events or 1) <= 1:
            one_time += 1

    if not docs and _RUNTIME_USER_ACTIVITY:
        for mem in _RUNTIME_USER_ACTIVITY.values():
            if (now - mem["last_seen"]) <= active_window:
                active += 1
            else:
                inactive += 1
            if mem["events"] <= 1:
                one_time += 1

    return {
        "total": total,
        "active": active,
        "inactive": inactive,
        "one_time": one_time,
    }


async def get_forward_mode() -> str:
    global _RUNTIME_FORWARD_MODE
    if hasattr(db, "get_setting"):
        try:
            val = await db.get_setting("forward_mode")
            if val in ("user", "bot_anon"):
                _RUNTIME_FORWARD_MODE = val
                return val
        except Exception:
            pass
    return _RUNTIME_FORWARD_MODE


async def set_forward_mode(mode: str):
    global _RUNTIME_FORWARD_MODE
    mode = "bot_anon" if mode == "bot_anon" else "user"
    _RUNTIME_FORWARD_MODE = mode
    if hasattr(db, "set_setting"):
        try:
            await db.set_setting("forward_mode", mode)
        except Exception:
            pass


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
                InlineKeyboardButton("📩 Contact Admin", url="https://t.me/Helping_sos_bot"),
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
    await safe_tg_call(
        lambda: client.send_message(
            chat_id=chat_id,
            text=text,
            reply_markup=subscription_window_markup(),
            reply_to_message_id=reply_to_id,
            parse_mode=enums.ParseMode.HTML,
        ),
        label="sub_window",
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
    if not is_done and last_time is not None and (now - last_time) < 4.0:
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
        await asyncio.sleep(int(getattr(fw, "value", 5)) + 2)
    except Exception:
        pass


@Client.on_message(filters.command(["start"]))
async def send_start(client: Client, message: Message):
    if not message.from_user:
        return
    uid = message.from_user.id
    fname = message.from_user.first_name or "User"
    uname = message.from_user.username

    is_new = False
    try:
        is_new = not await db.is_user_exist(uid)
        if is_new:
            try:
                await db.add_user(uid, fname, username=uname)
            except TypeError:
                await db.add_user(uid, fname)
    except Exception as e:
        print(f"[start db error] {e}")
    await record_activity(uid, fname, username=uname, is_task=False)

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
       # [InlineKeyboardButton("❣️ Developer", url="https://t.me/kingvj01")],
        [
            InlineKeyboardButton("🔍 Admin sᴜᴘᴘᴏʀᴛ", url="https://t.me/Helping_sos_bot"),
            InlineKeyboardButton("🤖 ᴜᴘᴅᴀᴛᴇ ᴄʜᴀɴɴᴇʟ", url="https://t.me/GMsuppor"),
        ],
    ]
    if not allowed:
        buttons.insert(0, [InlineKeyboardButton("🔒 Subscription Info", callback_data="sub_status")])

    reply_markup = InlineKeyboardMarkup(buttons)
    await safe_tg_call(
        lambda: client.send_message(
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
        ),
        label="start",
    )


@Client.on_message(filters.command(["users"]))
async def users_cmd(client: Client, message: Message):
    if not message.from_user:
        return
    uid = message.from_user.id
    await record_activity(
        uid, message.from_user.first_name or "User", username=message.from_user.username, is_task=False
    )
    stats = await get_user_breakdown()

    if not await is_admin(uid):
        await safe_tg_call(
            lambda: client.send_message(
                message.chat.id,
                f"👥 <b>Total Bot Users:</b> <code>{stats['total']}</code>",
                reply_to_message_id=message.id,
                parse_mode=enums.ParseMode.HTML,
            ),
            label="users_non_admin",
        )
        return

    mode = await get_forward_mode()
    text = (
        f"<b>📊 Bot Users Breakdown ({ACTIVE_USER_DAYS}d active window)</b>\n\n"
        f"• <b>Total Users:</b> <code>{stats['total']}</code>\n"
        f"• <b>Active Users:</b> <code>{stats['active']}</code>\n"
        f"• <b>Inactive Users:</b> <code>{stats['inactive']}</code>\n"
        f"• <b>One-Time Only (≤1 use):</b> <code>{stats['one_time']}</code>\n"
        f"• <b>Forward Mode:</b> <code>{mode}</code>"
    )
    await safe_tg_call(
        lambda: client.send_message(
            message.chat.id,
            text,
            reply_to_message_id=message.id,
            parse_mode=enums.ParseMode.HTML,
        ),
        label="users_admin",
    )


@Client.on_message(filters.command(["help"]))
async def send_help(client: Client, message: Message):
    if message.from_user:
        await record_activity(
            message.from_user.id,
            message.from_user.first_name or "User",
            username=message.from_user.username,
            is_task=False,
        )
    await safe_tg_call(
        lambda: client.send_message(chat_id=message.chat.id, text=f"{HELP_TXT}"),
        label="help",
    )


@Client.on_message(filters.command(["cancel"]))
async def send_cancel(client: Client, message: Message):
    if not message.from_user:
        return
    batch_temp.IS_BATCH[message.from_user.id] = True
    await safe_tg_call(
        lambda: client.send_message(chat_id=message.chat.id, text="**Batch Successfully Cancelled.**"),
        label="cancel",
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


# ----------------- ADMIN, MODE & SUBSCRIPTION COMMANDS -----------------

def admin_panel_markup(mode: str = "user") -> InlineKeyboardMarkup:
    user_lbl = ("✓ " if mode == "user" else "") + "Mode: User Session"
    anon_lbl = ("✓ " if mode == "bot_anon" else "") + "Mode: Anonymous Bot"
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("🟢 Active Users", callback_data="adm_active"),
                InlineKeyboardButton("📊 Stats", callback_data="adm_stats"),
            ],
            [
                InlineKeyboardButton("💳 Subscribed List", callback_data="adm_sub_list"),
                InlineKeyboardButton("🛡️ Admins List", callback_data="adm_list"),
            ],
            [
                InlineKeyboardButton(user_lbl, callback_data="fwdmode_user"),
                InlineKeyboardButton(anon_lbl, callback_data="fwdmode_bot_anon"),
            ],
        ]
    )


@Client.on_message(filters.command(["fwdmode"]))
async def fwdmode_cmd(client: Client, message: Message):
    if not message.from_user or not await is_admin(message.from_user.id):
        return
    mode = await get_forward_mode()
    await safe_tg_call(
        lambda: client.send_message(
            chat_id=message.chat.id,
            text=(
                "<b>⚙️ Group Forwarding Mode</b>\n\n"
                f"• <b>Current:</b> <code>{mode}</code>\n"
                "• <b>user:</b> Uses logged-in session (<code>acc</code>) for private/restricted chats.\n"
                "• <b>bot_anon:</b> Uses bot client (<code>client</code>) as forwarder in groups where permitted."
            ),
            reply_markup=admin_panel_markup(mode),
            reply_to_message_id=message.id,
            parse_mode=enums.ParseMode.HTML,
        ),
        label="fwdmode_cmd",
    )


@Client.on_callback_query(filters.regex(r"^fwdmode_(user|bot_anon)$"))
async def cb_fwdmode(client: Client, query: CallbackQuery):
    if not query.from_user or not await is_admin(query.from_user.id):
        await query.answer("Admin only.", show_alert=True)
        return
    new_mode = query.data.split("_", 1)[1]
    await set_forward_mode(new_mode)
    await send_log(
        client,
        f"<b>⚙️ Forwarding Mode Changed</b>\n"
        f"• <b>Admin:</b> <code>{query.from_user.id}</code>\n"
        f"• <b>New Mode:</b> <code>{new_mode}</code>",
    )
    try:
        await query.message.edit_reply_markup(reply_markup=admin_panel_markup(new_mode))
    except Exception:
        pass
    await query.answer(f"Mode set to {new_mode}", show_alert=True)


@Client.on_message(filters.command(["admin"]))
async def admin_panel_cmd(client: Client, message: Message):
    if not message.from_user or not await is_admin(message.from_user.id):
        return
    mode = await get_forward_mode()
    text = (
        "<b>🛠️ Admin Control Panel</b>\n\n"
        f"<b>Forwarding Mode:</b> <code>{mode}</code> (<code>/fwdmode</code>)\n"
        "<b>User Breakdown:</b> <code>/users</code>\n"
        "<b>Search Users:</b> <code>/finduser &lt;id | name | @username&gt;</code>\n\n"
        "<b>Subscription Commands:</b>\n"
        "• <code>/addsub &lt;user_id&gt; &lt;days&gt;</code>\n"
        "• <code>/removesub &lt;user_id&gt;</code>\n"
        "• <code>/checksub [user_id]</code>\n\n"
        "<b>Admin &amp; Broadcast Commands:</b>\n"
        "• <code>/addadmin &lt;user_id&gt;</code>\n"
        "• <code>/deladmin &lt;user_id&gt;</code>\n"
        "• Reply to a post and send <code>/broadcast</code>"
    )
    await safe_tg_call(
        lambda: client.send_message(
            chat_id=message.chat.id,
            text=text,
            reply_markup=admin_panel_markup(mode),
            reply_to_message_id=message.id,
            parse_mode=enums.ParseMode.HTML,
        ),
        label="admin_panel",
    )


@Client.on_message(filters.command(["finduser"]))
async def find_user_cmd(client: Client, message: Message):
    if not message.from_user or not await is_admin(message.from_user.id):
        return
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) < 2 or not parts[1].strip():
        await message.reply_text("Usage: `/finduser <user_id | name | @username>`")
        return

    query_str = parts[1].strip()
    if not hasattr(db, "search_users"):
        await message.reply_text("User search is not available in this database version.")
        return

    results = await db.search_users(query_str, limit=15)
    if not results:
        await message.reply_text(f"No users found matching `{query_str}`.")
        return

    blocks = []
    for u in results:
        uname = f" (@{html.escape(u['username'])})" if u.get("username") else ""
        if u.get("expires_at"):
            sub_line = f"Subscribed until <code>{u['expires_at'].strftime('%Y-%m-%d %H:%M UTC')}</code>"
        else:
            sub_line = "Unsubscribed"
        last_act = (
            u["last_active"].strftime("%Y-%m-%d %H:%M UTC")
            if isinstance(u.get("last_active"), datetime)
            else "unknown"
        )
        blocks.append(
            f"• <b>{html.escape(u['name'])}</b>{uname}\n"
            f"  ID: <code>{u['id']}</code> | {sub_line}\n"
            f"  Last active: <code>{last_act}</code> | Events: <code>{u['events']}</code>\n"
            f"  Quick: <code>/addsub {u['id']} 30</code>"
        )

    text = (
        f"<b>🔍 Search Results for</b> <code>{html.escape(query_str)}</code> "
        f"(<b>{len(results)}</b>)\n\n" + "\n\n".join(blocks)
    )
    if len(text) > 4000:
        text = text[:3950] + "\n\n<i>Truncated. Narrow your search query.</i>"

    await safe_tg_call(
        lambda: client.send_message(
            message.chat.id,
            text,
            reply_to_message_id=message.id,
            parse_mode=enums.ParseMode.HTML,
        ),
        label="finduser",
    )


@Client.on_callback_query(filters.regex(r"^adm_(active|stats|list|sub_list)$"))
async def cb_admin_panel(client: Client, query: CallbackQuery):
    if not query.from_user or not await is_admin(query.from_user.id):
        await query.answer("Admin only.", show_alert=True)
        return

    action = query.data.split("_", 1)[1]
    mode = await get_forward_mode()
    stats = await get_user_breakdown()

    if action == "active":
        text = (
            f"<b>🟢 Active Users ({ACTIVE_USER_DAYS}d window)</b>\n\n"
            f"• <b>Active Users:</b> <code>{stats['active']}</code>\n"
            f"• <b>Inactive Users:</b> <code>{stats['inactive']}</code>\n"
            f"• <b>One-Time Only:</b> <code>{stats['one_time']}</code>\n"
            f"• <b>Total Registered Users:</b> <code>{stats['total']}</code>"
        )
        await query.message.edit_text(
            text, reply_markup=admin_panel_markup(mode), parse_mode=enums.ParseMode.HTML
        )
        await query.answer(f"Active ({ACTIVE_USER_DAYS}d): {stats['active']}")

    elif action == "stats":
        subs = await db.count_active_subscriptions()
        text = (
            "<b>📊 Bot Statistics</b>\n\n"
            f"• <b>Total Users:</b> <code>{stats['total']}</code>\n"
            f"• <b>Active Users ({ACTIVE_USER_DAYS}d):</b> <code>{stats['active']}</code>\n"
            f"• <b>Inactive Users:</b> <code>{stats['inactive']}</code>\n"
            f"• <b>One-Time Only:</b> <code>{stats['one_time']}</code>\n"
            f"• <b>Active Subscriptions:</b> <code>{subs}</code>\n"
            f"• <b>Forward Mode:</b> <code>{mode}</code>"
        )
        await query.message.edit_text(
            text, reply_markup=admin_panel_markup(mode), parse_mode=enums.ParseMode.HTML
        )
        await query.answer()

    elif action == "sub_list":
        subs = (
            await db.get_subscribed_users_list(limit=60)
            if hasattr(db, "get_subscribed_users_list")
            else []
        )
        if not subs:
            lines = "• No active subscriptions right now."
        else:
            rows = []
            for s in subs:
                uname = f" (@{html.escape(s['username'])})" if s.get("username") else ""
                exp_str = s["expires_at"].strftime("%Y-%m-%d")
                rows.append(
                    f"• <code>{s['id']}</code> — {html.escape(s['name'])}{uname} (exp <code>{exp_str}</code>)"
                )
            lines = "\n".join(rows)
        text = (
            f"<b>💳 Subscribed Users ({len(subs)})</b>\n\n"
            f"{lines}\n\n"
            "<i>Search unsubscribed/any user:</i> <code>/finduser &lt;id | name | @username&gt;</code>"
        )
        if len(text) > 4000:
            text = text[:3950] + "\n\n<i>Truncated.</i>"
        await query.message.edit_text(
            text, reply_markup=admin_panel_markup(mode), parse_mode=enums.ParseMode.HTML
        )
        await query.answer()

    elif action == "list":
        db_admins = await db.get_db_admins()
        cfg_admins = [int(x) for x in CONFIG_ADMINS if str(x).lstrip("-").isdigit()]
        all_admins = sorted(set(cfg_admins + db_admins))
        lines = "\n".join(f"• <code>{aid}</code>" for aid in all_admins) or "• None"
        text = f"<b>🛡️ Admins (Unlimited Access)</b>\n\n{lines}"
        await query.message.edit_text(
            text, reply_markup=admin_panel_markup(mode), parse_mode=enums.ParseMode.HTML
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
            await safe_tg_call(
                lambda u=int(uid): message.reply_to_message.copy(chat_id=u),
                retries=5,
                label="broadcast_copy",
            )
            sent += 1
        except (UserIsBlocked, InputUserDeactivated):
            failed += 1
        except Exception:
            failed += 1

        if total % 25 == 0:
            try:
                await bmsg.edit_text(
                    f"**Broadcasting...**\nProcessed: `{total}` | Sent: `{sent}` | Failed: `{failed}`"
                )
            except FloodWait as fw:
                await asyncio.sleep(int(getattr(fw, "value", 5)) + 2)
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
    await record_activity(user_id, first_name, username=message.from_user.username, is_task=True)

    allowed, _, _ = await check_user_access(user_id)
    if not allowed:
        await send_subscription_window(client, message.chat.id, reply_to_id=message.id)
        return

    if (
        "https://t.me/+" in message.text or "https://t.me/joinchat/" in message.text
    ) and LOGIN_SYSTEM is False:
        if TechVJUser is None:
            await safe_tg_call(
                lambda: client.send_message(
                    message.chat.id, "String Session is not Set", reply_to_message_id=message.id
                ),
                label="join_no_user",
            )
            return
        try:
            await safe_tg_call(lambda: TechVJUser.join_chat(message.text), label="join_chat")
            await message.reply_text("Chat Joined")
        except UserAlreadyParticipant:
            await message.reply_text("Chat already Joined")
        except InviteHashExpired:
            await message.reply_text("Invalid Link")
        except Exception as e:
            await message.reply_text(f"Error : {e}")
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
                    sleep_threshold=60,
                )
                await acc.connect()
                connected_temp_client = True
            except Exception:
                return await message.reply(
                    "**Your Login Session Expired. So /logout First Then Login Again By - /login**"
                )
        else:
            if TechVJUser is None:
                await safe_tg_call(
                    lambda: client.send_message(
                        message.chat.id,
                        "**String Session is not Set**",
                        reply_to_message_id=message.id,
                    ),
                    label="no_string_session",
                )
                return
            acc = TechVJUser

        mode = await get_forward_mode()
        batch_temp.IS_BATCH[user_id] = False
        await send_log(
            client,
            f"<b>📥 Batch Task Started</b>\n"
            f"• <b>User:</b> <code>{user_id}</code> ({html.escape(first_name)})\n"
            f"• <b>Destination:</b> {_fmt_chat(message.chat)}\n"
            f"• <b>Mode:</b> <code>{mode}</code>\n"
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
                        await handle_private(client, acc, message, chatid, msgid, mode)
                    except Exception as e:
                        print(f"[handle_private /c/ error] {e}")
                        await send_log(
                            client,
                            f"<b>⚠️ Task Error (/c/)</b>\n• <b>User:</b> <code>{user_id}</code>\n• <b>Error:</b> <code>{html.escape(str(e))}</code>",
                        )
                        if ERROR_MESSAGE is True and not isinstance(e, FloodWait):
                            try:
                                await safe_tg_call(
                                    lambda: client.send_message(
                                        message.chat.id,
                                        f"Error: {e}",
                                        reply_to_message_id=message.id,
                                    ),
                                    label="err_c",
                                )
                            except Exception:
                                pass

                elif "https://t.me/b/" in message.text:
                    if len(datas) < 5:
                        break
                    username = datas[4]
                    try:
                        await handle_private(client, acc, message, username, msgid, mode)
                    except Exception as e:
                        print(f"[handle_private /b/ error] {e}")
                        await send_log(
                            client,
                            f"<b>⚠️ Task Error (/b/)</b>\n• <b>User:</b> <code>{user_id}</code>\n• <b>Error:</b> <code>{html.escape(str(e))}</code>",
                        )
                        if ERROR_MESSAGE is True and not isinstance(e, FloodWait):
                            try:
                                await safe_tg_call(
                                    lambda: client.send_message(
                                        message.chat.id,
                                        f"Error: {e}",
                                        reply_to_message_id=message.id,
                                    ),
                                    label="err_b",
                                )
                            except Exception:
                                pass

                else:
                    if len(datas) < 4:
                        break
                    username = datas[3]
                    t0 = time.monotonic()
                    try:
                        msg = await safe_tg_call(
                            lambda: client.get_messages(username, msgid), label="get_pub_msg"
                        )
                    except UsernameNotOccupied:
                        await safe_tg_call(
                            lambda: client.send_message(
                                message.chat.id,
                                "The username is not occupied by anyone",
                                reply_to_message_id=message.id,
                            ),
                            label="user_not_occupied",
                        )
                        return
                    if not msg or msg.empty:
                        continue
                    mtype, fname, fsize = _extract_media_meta(msg)
                    try:
                        await safe_tg_call(
                            lambda: client.copy_message(
                                message.chat.id,
                                msg.chat.id,
                                msg.id,
                                reply_to_message_id=message.id,
                            ),
                            label="copy_pub_msg",
                        )
                        await send_log(
                            client,
                            f"<b>✅ Forwarded (Public)</b>\n"
                            f"• <b>User:</b> <code>{user_id}</code>\n"
                            f"• <b>From:</b> {_fmt_chat(msg.chat or username)} (msg <code>{msgid}</code>)\n"
                            f"• <b>To:</b> {_fmt_chat(message.chat)}\n"
                            f"• <b>Mode:</b> <code>{mode}</code>\n"
                            f"• <b>Type/File:</b> <code>{mtype}</code> — <code>{html.escape(fname)}</code>\n"
                            f"• <b>Size:</b> <code>{_human_size(fsize)}</code>\n"
                            f"• <b>Elapsed:</b> <code>{time.monotonic() - t0:.2f}s</code>",
                        )
                    except Exception:
                        try:
                            await handle_private(client, acc, message, username, msgid, mode)
                        except Exception as e:
                            print(f"[public fallback error] {e}")
                            await send_log(
                                client,
                                f"<b>⚠️ Task Error (public)</b>\n• <b>User:</b> <code>{user_id}</code>\n• <b>Error:</b> <code>{html.escape(str(e))}</code>",
                            )
                            if ERROR_MESSAGE is True and not isinstance(e, FloodWait):
                                try:
                                    await safe_tg_call(
                                        lambda: client.send_message(
                                            message.chat.id,
                                            f"Error: {e}",
                                            reply_to_message_id=message.id,
                                        ),
                                        label="err_pub",
                                    )
                                except Exception:
                                    pass

                if WAITING_TIME and int(WAITING_TIME) > 0:
                    await asyncio.sleep(int(WAITING_TIME))
        finally:
            if connected_temp_client and acc is not None:
                try:
                    await acc.disconnect()
                except Exception:
                    pass
            batch_temp.IS_BATCH[user_id] = True


async def handle_private(
    client: Client, acc, message: Message, chatid, msgid: int, mode: str = "user"
):
    if not message.from_user:
        return
    user_id = message.from_user.id
    t0 = time.monotonic()

    msg: Message = await safe_tg_call(
        lambda: acc.get_messages(chatid, msgid), label="get_priv_msg"
    )
    if not msg or msg.empty:
        return
    msg_type = get_message_type(msg)
    if not msg_type:
        return

    mtype, fname, fsize = _extract_media_meta(msg)
    src_label = _fmt_chat(msg.chat or chatid)
    dst_label = _fmt_chat(message.chat)
    chat = message.chat.id
    reply_id = message.id

    if batch_temp.IS_BATCH.get(user_id):
        return

    if mode == "bot_anon" and message.chat.type in (
        enums.ChatType.GROUP,
        enums.ChatType.SUPERGROUP,
        enums.ChatType.CHANNEL,
    ):
        try:
            await safe_tg_call(
                lambda: client.copy_message(
                    chat,
                    msg.chat.id if msg.chat else chatid,
                    msg.id,
                    reply_to_message_id=reply_id,
                ),
                label="anon_copy",
            )
            await send_log(
                client,
                f"<b>✅ Forwarded (bot_anon)</b>\n"
                f"• <b>User:</b> <code>{user_id}</code>\n"
                f"• <b>From:</b> {src_label} (msg <code>{msgid}</code>)\n"
                f"• <b>To:</b> {dst_label}\n"
                f"• <b>Type/File:</b> <code>{mtype}</code> — <code>{html.escape(fname)}</code>\n"
                f"• <b>Size:</b> <code>{_human_size(fsize)}</code>\n"
                f"• <b>Elapsed:</b> <code>{time.monotonic() - t0:.2f}s</code>",
            )
            return
        except Exception:
            pass

    if msg_type == "Text":
        try:
            safe_text = html.escape(msg.text or "")
            await safe_tg_call(
                lambda: client.send_message(
                    chat,
                    safe_text,
                    reply_to_message_id=reply_id,
                    parse_mode=enums.ParseMode.HTML,
                ),
                label="send_text",
            )
            await send_log(
                client,
                f"<b>✅ Sent Text</b>\n"
                f"• <b>User:</b> <code>{user_id}</code>\n"
                f"• <b>From:</b> {src_label} (msg <code>{msgid}</code>)\n"
                f"• <b>To:</b> {dst_label}\n"
                f"• <b>Size:</b> <code>{_human_size(fsize)}</code>",
            )
        except Exception as e:
            print(f"[send text error] {e}")
            await send_log(
                client,
                f"<b>⚠️ Text Failed</b>\n• <b>User:</b> <code>{user_id}</code>\n• <b>Error:</b> <code>{html.escape(str(e))}</code>",
            )
            if ERROR_MESSAGE is True and not isinstance(e, FloodWait):
                try:
                    await safe_tg_call(
                        lambda: client.send_message(
                            message.chat.id,
                            f"Error: {html.escape(str(e))}",
                            reply_to_message_id=message.id,
                            parse_mode=enums.ParseMode.HTML,
                        ),
                        label="err_text",
                    )
                except Exception:
                    pass
        return

    file = None
    ph_path = None
    smsg = None
    dl_state = {"last_time": None, "last_bytes": 0, "speed": 0.0}
    ul_state = {"last_time": None, "last_bytes": 0, "speed": 0.0}

    try:
        smsg = await safe_tg_call(
            lambda: client.send_message(
                message.chat.id,
                f"**Downloading** `{fname}` (`{_human_size(fsize)}`)\n`[□□□□□□□□□□]` **0.0%**",
                reply_to_message_id=message.id,
            ),
            label="dl_status",
        )
        try:
            file = await safe_tg_call(
                lambda: acc.download_media(
                    msg, progress=progress, progress_args=(smsg, "Downloading", dl_state)
                ),
                label="download_media",
            )
        except Exception as e:
            print(f"[download_media error] {e}")
            await send_log(
                client,
                f"<b>❌ Download Failed</b>\n"
                f"• <b>User:</b> <code>{user_id}</code>\n"
                f"• <b>From:</b> {src_label} → <b>To:</b> {dst_label}\n"
                f"• <b>File:</b> <code>{html.escape(fname)}</code> (<code>{_human_size(fsize)}</code>)\n"
                f"• <b>Error:</b> <code>{html.escape(str(e))}</code>",
            )
            if ERROR_MESSAGE is True and not isinstance(e, FloodWait):
                try:
                    await safe_tg_call(
                        lambda: client.send_message(
                            message.chat.id,
                            f"Download Error: {html.escape(str(e))}",
                            reply_to_message_id=message.id,
                            parse_mode=enums.ParseMode.HTML,
                        ),
                        label="err_dl",
                    )
                except Exception:
                    pass
            return

        if not file or batch_temp.IS_BATCH.get(user_id):
            return

        try:
            await smsg.edit_text("**Uploading**\n`[□□□□□□□□□□]` **0.0%**")
        except Exception:
            pass

        caption = html.escape(msg.caption) if msg.caption else None

        async def _upload():
            nonlocal ph_path
            if msg_type == "Document":
                if msg.document and msg.document.thumbs:
                    try:
                        ph_path = await acc.download_media(msg.document.thumbs[0].file_id)
                    except Exception:
                        ph_path = None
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
            elif msg_type == "Video":
                if msg.video and msg.video.thumbs:
                    try:
                        ph_path = await acc.download_media(msg.video.thumbs[0].file_id)
                    except Exception:
                        ph_path = None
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
            elif msg_type == "Animation":
                await client.send_animation(
                    chat,
                    file,
                    caption=caption,
                    reply_to_message_id=reply_id,
                    parse_mode=enums.ParseMode.HTML,
                )
            elif msg_type == "Sticker":
                await client.send_sticker(chat, file, reply_to_message_id=reply_id)
            elif msg_type == "Voice":
                await client.send_voice(
                    chat,
                    file,
                    caption=caption,
                    reply_to_message_id=reply_id,
                    parse_mode=enums.ParseMode.HTML,
                    progress=progress,
                    progress_args=(smsg, "Uploading", ul_state),
                )
            elif msg_type == "Audio":
                if msg.audio and msg.audio.thumbs:
                    try:
                        ph_path = await acc.download_media(msg.audio.thumbs[0].file_id)
                    except Exception:
                        ph_path = None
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
            elif msg_type == "Photo":
                await client.send_photo(
                    chat,
                    file,
                    caption=caption,
                    reply_to_message_id=reply_id,
                    parse_mode=enums.ParseMode.HTML,
                )

        try:
            await safe_tg_call(_upload, retries=6, label=f"upload_{msg_type.lower()}")
            await send_log(
                client,
                f"<b>✅ Forwarded ({mode})</b>\n"
                f"• <b>User:</b> <code>{user_id}</code>\n"
                f"• <b>From:</b> {src_label} (msg <code>{msgid}</code>)\n"
                f"• <b>To:</b> {dst_label}\n"
                f"• <b>Type:</b> <code>{mtype}</code>\n"
                f"• <b>File:</b> <code>{html.escape(fname)}</code>\n"
                f"• <b>Size:</b> <code>{_human_size(fsize)}</code>\n"
                f"• <b>Elapsed:</b> <code>{time.monotonic() - t0:.2f}s</code>",
            )
        except Exception as e:
            print(f"[upload {msg_type.lower()} error] {e}")
            await send_log(
                client,
                f"<b>❌ Upload Failed ({mode})</b>\n"
                f"• <b>User:</b> <code>{user_id}</code>\n"
                f"• <b>From:</b> {src_label} → <b>To:</b> {dst_label}\n"
                f"• <b>File:</b> <code>{html.escape(fname)}</code> (<code>{_human_size(fsize)}</code>)\n"
                f"• <b>Error:</b> <code>{html.escape(str(e))}</code>",
            )
            if ERROR_MESSAGE is True and not isinstance(e, FloodWait):
                try:
                    await safe_tg_call(
                        lambda: client.send_message(
                            message.chat.id,
                            f"Upload Error: {html.escape(str(e))}",
                            reply_to_message_id=message.id,
                            parse_mode=enums.ParseMode.HTML,
                        ),
                        label="err_ul",
                    )
                except Exception:
                    pass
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
