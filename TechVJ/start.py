import os
import html
import time
import asyncio
from collections import OrderedDict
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


FREE_QUOTA_LIMIT = 5


class batch_temp(object):
    IS_BATCH = {}


MAX_PANEL_STACKS = 2000
_RUNTIME_FORWARD_MODE = "user"  # "user" | "bot_anon"
_RUNTIME_USER_ACTIVITY = {}
_RUNTIME_FIRST_START = {}
_RUNTIME_FREE_QUOTA_USED: dict[int, int] = {}
_PANEL_NAV_STACK: OrderedDict[tuple[int, int], list[str]] = OrderedDict()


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


def _truncate_html_lines(header: str, lines: list[str], footer: str = "", limit: int = 3950) -> str:
    kept: list[str] = []
    current_len = len(header) + len(footer)
    for line in lines:
        add_len = len(line) + (1 if kept else 0)
        if current_len + add_len > limit:
            break
        kept.append(line)
        current_len += add_len
    body = "\n".join(kept) if kept else "• No entries to display."
    truncated_note = "\n\n<i>Truncated to fit Telegram limits.</i>" if len(kept) < len(lines) else ""
    return f"{header}{body}{footer}{truncated_note}"


def _format_help_html(raw_help: str) -> str:
    parts = raw_help.split("**")
    out = []
    for idx, part in enumerate(parts):
        escaped = html.escape(part)
        out.append(f"<b>{escaped}</b>" if idx % 2 == 1 else escaped)
    return "".join(out)


def _user_link(user_id: int, name: str) -> str:
    safe_name = html.escape(name or "User")
    return f'<a href="tg://user?id={int(user_id)}">{safe_name}</a>'


def _msg_link(chat_id: int, message_id: int | None) -> str | None:
    if not message_id:
        return None
    s = str(chat_id)
    if s.startswith("-100"):
        return f"https://t.me/c/{s[4:]}/{int(message_id)}"
    return None


async def _get_free_used(user_id: int) -> int:
    uid = int(user_id)
    used = _RUNTIME_FREE_QUOTA_USED.get(uid, 0)
    if hasattr(db, "get_setting"):
        try:
            saved = await db.get_setting(f"free_quota:{uid}")
            if saved is not None:
                db_used = max(0, int(saved))
                used = max(used, db_used)
                _RUNTIME_FREE_QUOTA_USED[uid] = used
        except Exception:
            pass
    return used


async def _get_free_remaining(user_id: int) -> int:
    used = await _get_free_used(user_id)
    return max(0, FREE_QUOTA_LIMIT - used)


async def _consume_free_quota(user_id: int) -> int:
    uid = int(user_id)
    used = (await _get_free_used(uid)) + 1
    _RUNTIME_FREE_QUOTA_USED[uid] = used
    if hasattr(db, "set_setting"):
        try:
            await db.set_setting(f"free_quota:{uid}", used)
        except Exception:
            pass
    return max(0, FREE_QUOTA_LIMIT - used)


async def _get_first_start_meta(user_id: int) -> tuple[str | None, str | None]:
    uid = int(user_id)
    if uid in _RUNTIME_FIRST_START:
        meta = _RUNTIME_FIRST_START[uid]
        return meta.get("ts"), meta.get("link")
    if hasattr(db, "get_setting"):
        try:
            saved = await db.get_setting(f"first_start:{uid}")
            if isinstance(saved, dict):
                ts = saved.get("ts")
                link = saved.get("link")
                _RUNTIME_FIRST_START[uid] = {"ts": ts, "link": link}
                return ts, link
        except Exception:
            pass
    return None, None


async def _set_first_start_meta(user_id: int, ts: str, link: str | None):
    uid = int(user_id)
    if uid in _RUNTIME_FIRST_START:
        return
    _RUNTIME_FIRST_START[uid] = {"ts": ts, "link": link}
    if hasattr(db, "set_setting"):
        try:
            existing = await db.get_setting(f"first_start:{uid}")
            if not existing:
                await db.set_setting(f"first_start:{uid}", {"ts": ts, "link": link})
        except Exception:
            pass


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


async def send_log(
    client: Client,
    text: str,
    user: pyrogram.types.User | None = None,
    user_id: int | None = None,
    name: str | None = None,
    username: str | None = None,
    message: Message | None = None,
):
    if not LOG_CHANNEL:
        return

    uid = user.id if user else user_id
    uname = user.username if user else username
    fname = (user.first_name or "User") if user else (name or "User")

    actor_block = ""
    if uid is not None:
        uname_part = f" (@{html.escape(uname)})" if uname else ""
        first_ts, first_link = await _get_first_start_meta(int(uid))
        first_line = ""
        if first_ts or first_link:
            link_html = f' — <a href="{html.escape(first_link)}">start msg</a>' if first_link else ""
            ts_html = f"<code>{html.escape(first_ts)}</code>" if first_ts else ""
            first_line = f"\n• <b>First Start:</b> {ts_html}{link_html}"

        msg_line = ""
        if message is not None:
            mlink = _msg_link(message.chat.id, message.id)
            msg_line = (
                f"\n• <b>Msg:</b> <code>{message.id}</code> in {_fmt_chat(message.chat)}"
                + (f' (<a href="{html.escape(mlink)}">link</a>)' if mlink else "")
            )

        actor_block = (
            f"\n• <b>User:</b> {_user_link(int(uid), fname)}{uname_part}"
            f"\n• <b>User ID:</b> <code>{int(uid)}</code>"
            f"{first_line}{msg_line}"
        )

    payload = f"{text}{actor_block}"
    if len(payload) > 4050:
        payload = payload[:4000] + "\n<i>...truncated</i>"

    try:
        await safe_tg_call(
            lambda: client.send_message(
                int(LOG_CHANNEL),
                payload,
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


# ----------------- NAVIGATION / PANEL HELPERS -----------------

def _nav_row(include_back: bool = True) -> list[InlineKeyboardButton]:
    row = []
    if include_back:
        row.append(InlineKeyboardButton("⬅️ Back", callback_data="nav_back"))
    row.append(InlineKeyboardButton("❌ Close", callback_data="nav_close"))
    return row


def _push_nav(chat_id: int, message_id: int, panel_key: str):
    key = (int(chat_id), int(message_id))
    stack = _PANEL_NAV_STACK.get(key, [])
    if not stack or stack[-1] != panel_key:
        stack = [*stack[-19:], panel_key]
    _PANEL_NAV_STACK[key] = stack
    _PANEL_NAV_STACK.move_to_end(key)
    while len(_PANEL_NAV_STACK) > MAX_PANEL_STACKS:
        _PANEL_NAV_STACK.popitem(last=False)


def _pop_nav(chat_id: int, message_id: int) -> str:
    key = (int(chat_id), int(message_id))
    stack = _PANEL_NAV_STACK.get(key, [])
    if key in _PANEL_NAV_STACK:
        _PANEL_NAV_STACK.move_to_end(key, last=True)
    if len(stack) >= 2:
        stack.pop()
        return stack[-1]
    return "main"


async def _safe_edit_panel(
    query: CallbackQuery,
    text: str,
    markup: InlineKeyboardMarkup,
    toast: str | None = None,
):
    try:
        await query.message.edit_text(text, reply_markup=markup, parse_mode=enums.ParseMode.HTML)
        await query.answer(toast or "")
    except Exception as e:
        if "MESSAGE_NOT_MODIFIED" in str(e):
            await query.answer(toast or "Already up to date.")
        else:
            await query.answer("Could not refresh panel.", show_alert=False)


async def _build_main_panel(client: Client, uid: int, mention: str) -> tuple[str, InlineKeyboardMarkup]:
    allowed, role, exp = await check_user_access(uid)
    free_left = await _get_free_remaining(uid)
    if role == "admin":
        access_line = "<b>Access:</b> Unlimited (Admin)"
    elif role == "subscriber" and exp:
        access_line = f"<b>Access:</b> Active until <code>{exp.strftime('%Y-%m-%d %H:%M UTC')}</code>"
    else:
        access_line = f"<b>Access:</b> Free trial (<code>{free_left}/{FREE_QUOTA_LIMIT}</code> files left)"

    buttons = [
        [
            InlineKeyboardButton("🔍 Admin sᴜᴘᴘᴏʀᴛ", url="https://t.me/Helping_sos_bot"),
            InlineKeyboardButton("🤖 ᴜᴘᴅᴀᴛᴇ ᴄʜᴀɴɴᴇʟ", url="https://t.me/GMsuppor"),
        ],
        [
            InlineKeyboardButton("📖 Help Menu", callback_data="panel_help"),
            InlineKeyboardButton("💳 My Status", callback_data="panel_sub"),
        ],
    ]
    if await is_admin(uid):
        buttons.append([InlineKeyboardButton("🛠️ Admin Panel", callback_data="panel_admin")])
    if not allowed:
        buttons.insert(0, [InlineKeyboardButton("🔒 Subscription Info", callback_data="sub_status")])

    text = (
        f"<b>👋 Hi {mention}, I am Save Restricted Content Bot, "
        f"I can send you restricted content by its post link.\n\n"
        f"{access_line}\n"
        f"Optional: /login is only needed for private/member-restricted chats.\n\n"
        f"Know how to use bot by - /help</b>"
    )
    return text, InlineKeyboardMarkup(buttons)


async def _build_panel(client: Client, uid: int, mention: str, panel_key: str) -> tuple[str, InlineKeyboardMarkup]:
    if panel_key == "main":
        return await _build_main_panel(client, uid, mention)

    if panel_key == "help":
        kb = InlineKeyboardMarkup([_nav_row(include_back=True)])
        return _format_help_html(HELP_TXT), kb

    if panel_key == "sub":
        allowed, role, exp = await check_user_access(uid)
        free_used = await _get_free_used(uid)
        free_left = max(0, FREE_QUOTA_LIMIT - free_used)
        if role == "admin":
            status_line = "<b>Status:</b> Admin (Unlimited access)"
        elif role == "subscriber" and exp:
            status_line = f"<b>Status:</b> Active until <code>{exp.strftime('%Y-%m-%d %H:%M UTC')}</code>"
        else:
            status_line = (
                f"<b>Status:</b> Free trial (<code>{free_left}</code>/<code>{FREE_QUOTA_LIMIT}</code> "
                f"files remaining, <code>{free_used}</code> used)"
            )
        text = (
            f"<b>💳 Subscription Status</b>\n\n"
            f"• <b>User ID:</b> <code>{uid}</code>\n"
            f"• {status_line}"
        )
        kb = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("🔄 Refresh", callback_data="panel_sub"),
                    InlineKeyboardButton("📩 Contact Admin", url="https://t.me/Helping_sos_bot"),
                ],
                _nav_row(include_back=True),
            ]
        )
        return text, kb

    if panel_key == "admin":
        if not await is_admin(uid):
            return "<b>Admin only.</b>", InlineKeyboardMarkup([_nav_row(include_back=True)])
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
        return text, admin_panel_markup(mode, include_back=True)

    if panel_key == "adm_active":
        stats = await get_user_breakdown()
        text = (
            f"<b>🟢 Active Users ({ACTIVE_USER_DAYS}d window)</b>\n\n"
            f"• <b>Active Users:</b> <code>{stats['active']}</code>\n"
            f"• <b>Inactive Users:</b> <code>{stats['inactive']}</code>\n"
            f"• <b>One-Time Only:</b> <code>{stats['one_time']}</code>\n"
            f"• <b>Total Registered Users:</b> <code>{stats['total']}</code>"
        )
        return text, admin_panel_markup(await get_forward_mode(), include_back=True)

    if panel_key == "adm_stats":
        stats = await get_user_breakdown()
        mode = await get_forward_mode()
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
        return text, admin_panel_markup(mode, include_back=True)

    if panel_key == "adm_sub_list":
        subs = (
            await db.get_subscribed_users_list(limit=60)
            if hasattr(db, "get_subscribed_users_list")
            else []
        )
        rows = []
        for s in subs:
            uname = f" (@{html.escape(s['username'])})" if s.get("username") else ""
            exp_str = s["expires_at"].strftime("%Y-%m-%d")
            rows.append(
                f"• <code>{s['id']}</code> — {html.escape(s['name'])}{uname} (exp <code>{exp_str}</code>)"
            )
        header = f"<b>💳 Subscribed Users ({len(subs)})</b>\n\n"
        footer = "\n\n<i>Search unsubscribed/any user:</i> <code>/finduser &lt;id | name | @username&gt;</code>"
        text = _truncate_html_lines(header, rows, footer=footer, limit=3900)
        return text, admin_panel_markup(await get_forward_mode(), include_back=True)

    if panel_key == "adm_list":
        db_admins = await db.get_db_admins()
        cfg_admins = [int(x) for x in CONFIG_ADMINS if str(x).lstrip("-").isdigit()]
        all_admins = sorted(set(cfg_admins + db_admins))
        lines = "\n".join(f"• <code>{aid}</code>" for aid in all_admins) or "• None"
        text = f"<b>🛡️ Admins (Unlimited Access)</b>\n\n{lines}"
        return text, admin_panel_markup(await get_forward_mode(), include_back=True)

    return await _build_main_panel(client, uid, mention)


# ----------------- FORWARDED MESSAGE ID EXTRACTOR -----------------

def _extract_forward_info(msg: Message) -> dict:
    info = {
        "is_forwarded": False,
        "kind": "none",
        "user_id": None,
        "user_name": None,
        "username": None,
        "sender_name": None,
        "chat_id": None,
        "chat_title": None,
        "chat_username": None,
        "msg_id": None,
        "date": None,
    }

    origin = getattr(msg, "forward_origin", None)
    if origin is not None:
        info["is_forwarded"] = True
        info["date"] = getattr(origin, "date", None)
        sender_user = getattr(origin, "sender_user", None)
        sender_chat = getattr(origin, "sender_chat", None)
        chat = getattr(origin, "chat", None)
        sender_user_name = getattr(origin, "sender_user_name", None)
        if sender_user is not None:
            info["kind"] = "user"
            info["user_id"] = getattr(sender_user, "id", None)
            info["user_name"] = " ".join(
                p for p in (getattr(sender_user, "first_name", None), getattr(sender_user, "last_name", None)) if p
            ) or "User"
            info["username"] = getattr(sender_user, "username", None)
        elif sender_user_name:
            info["kind"] = "hidden_user"
            info["sender_name"] = sender_user_name
        elif chat is not None:
            info["kind"] = "channel_or_chat"
            info["chat_id"] = getattr(chat, "id", None)
            info["chat_title"] = getattr(chat, "title", None) or getattr(chat, "first_name", None)
            info["chat_username"] = getattr(chat, "username", None)
            info["msg_id"] = getattr(origin, "message_id", None)
        elif sender_chat is not None:
            info["kind"] = "sender_chat"
            info["chat_id"] = getattr(sender_chat, "id", None)
            info["chat_title"] = getattr(sender_chat, "title", None)
            info["chat_username"] = getattr(sender_chat, "username", None)
        return info

    fwd_from = getattr(msg, "forward_from", None)
    fwd_chat = getattr(msg, "forward_from_chat", None)
    fwd_sender_name = getattr(msg, "forward_sender_name", None)
    fwd_msg_id = getattr(msg, "forward_from_message_id", None)
    fwd_date = getattr(msg, "forward_date", None)

    if fwd_from or fwd_chat or fwd_sender_name or fwd_date:
        info["is_forwarded"] = True
        info["date"] = fwd_date
        info["msg_id"] = fwd_msg_id
        if fwd_from:
            info["kind"] = "user"
            info["user_id"] = getattr(fwd_from, "id", None)
            info["user_name"] = " ".join(
                p for p in (getattr(fwd_from, "first_name", None), getattr(fwd_from, "last_name", None)) if p
            ) or "User"
            info["username"] = getattr(fwd_from, "username", None)
        elif fwd_chat:
            info["kind"] = "channel_or_chat"
            info["chat_id"] = getattr(fwd_chat, "id", None)
            info["chat_title"] = getattr(fwd_chat, "title", None) or getattr(fwd_chat, "first_name", None)
            info["chat_username"] = getattr(fwd_chat, "username", None)
        elif fwd_sender_name:
            info["kind"] = "hidden_user"
            info["sender_name"] = fwd_sender_name

    return info


@Client.on_message(filters.command(["id", "getid"]))
async def get_id_cmd(client: Client, message: Message):
    if not message.from_user:
        return
    uid = message.from_user.id
    await record_activity(
        uid, message.from_user.first_name or "User", username=message.from_user.username, is_task=False
    )

    lines = [
        "<b>🆔 ID Lookup</b>",
        f"• <b>Your ID:</b> <code>{uid}</code>",
        f"• <b>Chat ID:</b> <code>{message.chat.id}</code>",
    ]

    target = message.reply_to_message
    if target:
        lines.append(f"• <b>Replied Message ID:</b> <code>{target.id}</code>")
        if target.from_user:
            uname = f" (@{html.escape(target.from_user.username)})" if target.from_user.username else ""
            lines.append(
                f"• <b>Replied Author:</b> {html.escape(target.from_user.first_name or 'User')}{uname} — <code>{target.from_user.id}</code>"
            )

        fwd = _extract_forward_info(target)
        if fwd["is_forwarded"]:
            lines.append("\n<b>↪️ Forwarded Origin</b>")
            if fwd["kind"] == "user":
                uname = f" (@{html.escape(fwd['username'])})" if fwd["username"] else ""
                lines.append(f"• <b>Forwarded User:</b> {html.escape(fwd['user_name'] or 'User')}{uname}")
                lines.append(f"• <b>Forwarded User ID:</b> <code>{fwd['user_id']}</code>")
            elif fwd["kind"] == "hidden_user":
                lines.append(f"• <b>Forwarded Sender:</b> {html.escape(fwd['sender_name'] or 'Hidden User')}")
                lines.append("• <b>Forwarded User ID:</b> <i>Hidden by user's privacy settings</i>")
            elif fwd["kind"] in ("channel_or_chat", "sender_chat"):
                uname = f" (@{html.escape(fwd['chat_username'])})" if fwd["chat_username"] else ""
                lines.append(f"• <b>Forwarded Chat:</b> {html.escape(fwd['chat_title'] or 'Chat')}{uname}")
                lines.append(f"• <b>Forwarded Chat ID:</b> <code>{fwd['chat_id']}</code>")
                if fwd["msg_id"] is not None:
                    lines.append(f"• <b>Original Message ID:</b> <code>{fwd['msg_id']}</code>")
        else:
            lines.append("\n<i>Replied message has no forward tag.</i>")

    await safe_tg_call(
        lambda: client.send_message(
            chat_id=message.chat.id,
            text="\n".join(lines),
            reply_to_message_id=message.id,
            parse_mode=enums.ParseMode.HTML,
        ),
        label="id_cmd",
    )
    await send_log(
        client,
        "<b>🆔 ID Lookup Used</b>"
        + (f"\n• <b>Replied To:</b> <code>{target.id}</code>" if target else ""),
        user=message.from_user,
        message=message,
    )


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


async def has_forward_permission(user_id: int) -> tuple[bool, str, datetime | None, int]:
    allowed, role, exp = await check_user_access(user_id)
    if allowed:
        return True, role, exp, FREE_QUOTA_LIMIT
    remaining = await _get_free_remaining(user_id)
    return remaining > 0, "free", None, remaining


def subscription_window_markup() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("💳 Check My Status", callback_data="sub_status"),
                InlineKeyboardButton("📩 Contact Admin", url="https://t.me/Helping_sos_bot"),
            ],
            _nav_row(include_back=True),
        ]
    )


async def send_subscription_window(
    client: Client,
    chat_id: int,
    reply_to_id: int | None = None,
    quota_exhausted: bool = False,
):
    header = (
        f"<b>🔒 Free Quota Exhausted ({FREE_QUOTA_LIMIT}/{FREE_QUOTA_LIMIT} Used)</b>\n\n"
        if quota_exhausted
        else "<b>🔒 Subscription Required</b>\n\n"
    )
    text = (
        f"{header}"
        "Your account does not currently have an active subscription plan.\n"
        "• <b>Admins:</b> Unlimited access\n"
        "• <b>Subscribers:</b> Active plan required\n"
        f"• <b>Free Trial:</b> {FREE_QUOTA_LIMIT} files total (public &amp; private combined)\n\n"
        "Contact an admin to activate or renew your subscription."
    )
    sent = await safe_tg_call(
        lambda: client.send_message(
            chat_id=chat_id,
            text=text,
            reply_markup=subscription_window_markup(),
            reply_to_message_id=reply_to_id,
            parse_mode=enums.ParseMode.HTML,
        ),
        label="sub_window",
    )
    if sent:
        _push_nav(sent.chat.id, sent.id, "sub")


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

    now_ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    start_link = _msg_link(message.chat.id, message.id)
    existing_ts, _ = await _get_first_start_meta(uid)
    if is_new or not existing_ts:
        await _set_first_start_meta(uid, now_ts, start_link)

    text, reply_markup = await _build_main_panel(client, uid, message.from_user.mention)
    sent = await safe_tg_call(
        lambda: client.send_message(
            chat_id=message.chat.id,
            text=text,
            reply_markup=reply_markup,
            reply_to_message_id=message.id,
            parse_mode=enums.ParseMode.HTML,
        ),
        label="start",
    )
    if sent:
        _PANEL_NAV_STACK[(sent.chat.id, sent.id)] = ["main"]

    await send_log(
        client,
        "<b>🆕 New User Started Bot</b>" if is_new else "<b>▶️ /start Clicked</b>",
        user=message.from_user,
        message=message,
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
                reply_markup=InlineKeyboardMarkup([_nav_row(include_back=False)]),
                parse_mode=enums.ParseMode.HTML,
            ),
            label="users_non_admin",
        )
        await send_log(client, "<b>👥 /users Clicked (Non-Admin)</b>", user=message.from_user, message=message)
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
    sent = await safe_tg_call(
        lambda: client.send_message(
            message.chat.id,
            text,
            reply_to_message_id=message.id,
            reply_markup=admin_panel_markup(mode, include_back=False),
            parse_mode=enums.ParseMode.HTML,
        ),
        label="users_admin",
    )
    if sent:
        _PANEL_NAV_STACK[(sent.chat.id, sent.id)] = ["main", "admin"]
    await send_log(client, "<b>📊 /users Clicked (Admin)</b>", user=message.from_user, message=message)


@Client.on_message(filters.command(["help"]))
async def send_help(client: Client, message: Message):
    if message.from_user:
        await record_activity(
            message.from_user.id,
            message.from_user.first_name or "User",
            username=message.from_user.username,
            is_task=False,
        )
    sent = await safe_tg_call(
        lambda: client.send_message(
            chat_id=message.chat.id,
            text=f"{HELP_TXT}",
            reply_markup=InlineKeyboardMarkup([_nav_row(include_back=False)]),
        ),
        label="help",
    )
    if sent:
        _PANEL_NAV_STACK[(sent.chat.id, sent.id)] = ["main", "help"]
    await send_log(client, "<b>📖 /help Clicked</b>", user=message.from_user, message=message)


@Client.on_message(filters.command(["cancel"]))
async def send_cancel(client: Client, message: Message):
    if not message.from_user:
        return
    batch_temp.IS_BATCH[message.from_user.id] = True
    await safe_tg_call(
        lambda: client.send_message(chat_id=message.chat.id, text="**Batch Successfully Cancelled.**"),
        label="cancel",
    )
    await send_log(client, "<b>🛑 /cancel Clicked</b>", user=message.from_user, message=message)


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
        left = await _get_free_remaining(uid)
        msg = f"No active subscription. Free trial left: {left}/{FREE_QUOTA_LIMIT} files."
    await query.answer(msg, show_alert=True)
    await send_log(
        client,
        f"<b>🖱️ Button Click:</b> <code>{html.escape(query.data)}</code> → <code>{role}</code>",
        user=query.from_user,
        message=query.message,
    )


@Client.on_callback_query(filters.regex(r"^nav_(back|close)$"))
async def cb_nav(client: Client, query: CallbackQuery):
    if not query.from_user or not query.message:
        return
    action = query.data.split("_", 1)[1]
    chat_id = query.message.chat.id
    msg_id = query.message.id

    if action == "close":
        _PANEL_NAV_STACK.pop((chat_id, msg_id), None)
        uid = query.from_user.id
        text, markup = await _build_main_panel(client, uid, query.from_user.mention)
        await _safe_edit_panel(query, text, markup, toast="Returned to main menu")
        await send_log(client, "<b>🖱️ Button Click:</b> Close → Main Menu", user=query.from_user, message=query.message)
        return

    prev_key = _pop_nav(chat_id, msg_id)
    text, markup = await _build_panel(client, query.from_user.id, query.from_user.mention, prev_key)
    await _safe_edit_panel(query, text, markup)
    await send_log(
        client,
        f"<b>🖱️ Button Click:</b> Back → <code>{html.escape(prev_key)}</code>",
        user=query.from_user,
        message=query.message,
    )


@Client.on_callback_query(filters.regex(r"^panel_(help|sub|admin)$"))
async def cb_panel_switch(client: Client, query: CallbackQuery):
    if not query.from_user or not query.message:
        return
    panel_key = query.data.split("_", 1)[1]
    if panel_key == "admin" and not await is_admin(query.from_user.id):
        await query.answer("Admin only.", show_alert=True)
        return
    _push_nav(query.message.chat.id, query.message.id, panel_key)
    text, markup = await _build_panel(client, query.from_user.id, query.from_user.mention, panel_key)
    await _safe_edit_panel(query, text, markup)
    await send_log(
        client,
        f"<b>🖱️ Button Click:</b> Panel → <code>{html.escape(panel_key)}</code>",
        user=query.from_user,
        message=query.message,
    )


# ----------------- ADMIN, MODE & SUBSCRIPTION COMMANDS -----------------

def admin_panel_markup(mode: str = "user", include_back: bool = True) -> InlineKeyboardMarkup:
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
            _nav_row(include_back=include_back),
        ]
    )


@Client.on_message(filters.command(["fwdmode"]))
async def fwdmode_cmd(client: Client, message: Message):
    if not message.from_user or not await is_admin(message.from_user.id):
        return
    mode = await get_forward_mode()
    sent = await safe_tg_call(
        lambda: client.send_message(
            chat_id=message.chat.id,
            text=(
                "<b>⚙️ Group Forwarding Mode</b>\n\n"
                f"• <b>Current:</b> <code>{mode}</code>\n"
                "• <b>user:</b> Uses logged-in session (<code>acc</code>) for private/restricted chats.\n"
                "• <b>bot_anon:</b> Uses bot client (<code>client</code>) as forwarder in groups where permitted."
            ),
            reply_markup=admin_panel_markup(mode, include_back=False),
            reply_to_message_id=message.id,
            parse_mode=enums.ParseMode.HTML,
        ),
        label="fwdmode_cmd",
    )
    if sent:
        _PANEL_NAV_STACK[(sent.chat.id, sent.id)] = ["main", "admin"]
    await send_log(client, f"<b>⚙️ /fwdmode Viewed</b> (<code>{mode}</code>)", user=message.from_user, message=message)


@Client.on_callback_query(filters.regex(r"^fwdmode_(user|bot_anon)$"))
async def cb_fwdmode(client: Client, query: CallbackQuery):
    if not query.from_user or not await is_admin(query.from_user.id):
        await query.answer("Admin only.", show_alert=True)
        return
    new_mode = query.data.split("_", 1)[1]
    await set_forward_mode(new_mode)
    await send_log(
        client,
        f"<b>⚙️ Forwarding Mode Changed</b>\n• <b>New Mode:</b> <code>{new_mode}</code>",
        user=query.from_user,
        message=query.message,
    )
    try:
        await query.message.edit_reply_markup(reply_markup=admin_panel_markup(new_mode, include_back=True))
    except Exception:
        pass
    await query.answer(f"Mode set to {new_mode}", show_alert=True)


@Client.on_message(filters.command(["admin"]))
async def admin_panel_cmd(client: Client, message: Message):
    if not message.from_user or not await is_admin(message.from_user.id):
        return
    uid = message.from_user.id
    text, markup = await _build_panel(client, uid, message.from_user.mention, "admin")
    sent = await safe_tg_call(
        lambda: client.send_message(
            chat_id=message.chat.id,
            text=text,
            reply_markup=markup,
            reply_to_message_id=message.id,
            parse_mode=enums.ParseMode.HTML,
        ),
        label="admin_panel",
    )
    if sent:
        _PANEL_NAV_STACK[(sent.chat.id, sent.id)] = ["main", "admin"]
    await send_log(client, "<b>🛠️ /admin Panel Opened</b>", user=message.from_user, message=message)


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

    header = f"<b>🔍 Search Results for</b> <code>{html.escape(query_str)}</code> (<b>{len(results)}</b>)\n\n"
    text = _truncate_html_lines(header, blocks, limit=3900)

    await safe_tg_call(
        lambda: client.send_message(
            message.chat.id,
            text,
            reply_to_message_id=message.id,
            parse_mode=enums.ParseMode.HTML,
        ),
        label="finduser",
    )
    await send_log(
        client,
        f"<b>🔍 /finduser Query:</b> <code>{html.escape(query_str)}</code> (matches: <code>{len(results)}</code>)",
        user=message.from_user,
        message=message,
    )


@Client.on_callback_query(filters.regex(r"^adm_(active|stats|list|sub_list)$"))
async def cb_admin_panel(client: Client, query: CallbackQuery):
    if not query.from_user or not await is_admin(query.from_user.id):
        await query.answer("Admin only.", show_alert=True)
        return

    panel_key = query.data
    if query.message:
        _push_nav(query.message.chat.id, query.message.id, panel_key)
    text, markup = await _build_panel(client, query.from_user.id, query.from_user.mention, panel_key)
    toast = None
    if panel_key == "adm_active":
        stats = await get_user_breakdown()
        toast = f"Active ({ACTIVE_USER_DAYS}d): {stats['active']}"
    await _safe_edit_panel(query, text, markup, toast=toast)
    await send_log(
        client,
        f"<b>🖱️ Admin Button Click:</b> <code>{html.escape(panel_key)}</code>",
        user=query.from_user,
        message=query.message,
    )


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
        f"<b>💳 Subscription Granted</b>\n• <b>Target ID:</b> <code>{target_id}</code>\n• <b>Days:</b> <code>{days}</code>\n• <b>Expires:</b> <code>{exp_str}</code>",
        user=message.from_user,
        message=message,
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
        f"<b>🗑️ Subscription Removed</b>\n• <b>Target ID:</b> <code>{target_id}</code>",
        user=message.from_user,
        message=message,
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
        left = await _get_free_remaining(target_id)
        await message.reply_text(
            f"User `{target_id}` has **no active subscription** "
            f"(Free trial: `{left}/{FREE_QUOTA_LIMIT}` files left)."
        )
    await send_log(
        client,
        f"<b>💳 /checksub</b> → Target: <code>{target_id}</code> (<code>{role}</code>)",
        user=message.from_user,
        message=message,
    )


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
        f"<b>🛡️ Admin Promoted</b>\n• <b>New Admin ID:</b> <code>{target_id}</code>",
        user=message.from_user,
        message=message,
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
        f"<b>⬇️ Admin Demoted</b>\n• <b>Target ID:</b> <code>{target_id}</code>",
        user=message.from_user,
        message=message,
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
        f"<b>📢 Broadcast Completed</b>\n• <b>Total:</b> <code>{total}</code>\n• <b>Sent:</b> <code>{sent}</code>\n• <b>Failed:</b> <code>{failed}</code>",
        user=message.from_user,
        message=message,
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

    preview = message.text.strip().replace("\n", " ")
    if len(preview) > 300:
        preview = preview[:300] + "..."
    await send_log(
        client,
        f"<b>✉️ Message Sent to Bot</b>\n• <b>Text:</b> <code>{html.escape(preview)}</code>",
        user=message.from_user,
        message=message,
    )

    allowed, role, _, free_left = await has_forward_permission(user_id)
    if not allowed:
        await send_subscription_window(
            client, message.chat.id, reply_to_id=message.id, quota_exhausted=True
        )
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
        session_notice = None

        if LOGIN_SYSTEM is True:
            user_data = await db.get_session(user_id)
            api_id = await db.get_api_id(user_id)
            api_hash = await db.get_api_hash(user_id)
            if user_data and api_id and api_hash:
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
                    acc = TechVJUser
                    session_notice = (
                        "**Your saved login session could not be connected; trying shared/public fallback. "
                        "Use /logout then /login to refresh.**"
                    )
            else:
                acc = TechVJUser
                session_notice = (
                    "**Continuing without /login (public links still work; private/restricted chats may need /login).**"
                )
        else:
            acc = TechVJUser

        if session_notice and ("https://t.me/c/" in message.text or "https://t.me/b/" in message.text):
            await safe_tg_call(
                lambda: client.send_message(
                    message.chat.id, session_notice, reply_to_message_id=message.id
                ),
                label="soft_login_notice",
            )

        mode = await get_forward_mode()
        batch_temp.IS_BATCH[user_id] = False
        await send_log(
            client,
            f"<b>📥 Batch Task Started</b>\n• <b>Destination:</b> {_fmt_chat(message.chat)}\n• <b>Mode:</b> <code>{mode}</code>\n• <b>Range:</b> <code>{fromID} - {toID}</code>\n• <b>Access:</b> <code>{role}</code> (free left: <code>{free_left}</code>)",
            user=message.from_user,
            message=message,
        )
        try:
            for msgid in range(fromID, toID + 1):
                if batch_temp.IS_BATCH.get(user_id):
                    break

                can_item, _, _, _ = await has_forward_permission(user_id)
                if not can_item:
                    await send_subscription_window(
                        client, message.chat.id, reply_to_id=message.id, quota_exhausted=True
                    )
                    break

                if "https://t.me/c/" in message.text:
                    if len(datas) < 5:
                        break
                    if acc is None:
                        await safe_tg_call(
                            lambda: client.send_message(
                                message.chat.id,
                                "**Private `/c/` links require a session. Use `/login` or configure a shared session.**",
                                reply_to_message_id=message.id,
                            ),
                            label="no_acc_c",
                        )
                        break
                    chatid = int("-100" + datas[4])
                    try:
                        await handle_private(client, acc, message, chatid, msgid, mode)
                    except Exception as e:
                        print(f"[handle_private /c/ error] {e}")
                        await send_log(
                            client,
                            f"<b>⚠️ Task Error (/c/)</b>\n• <b>Error:</b> <code>{html.escape(str(e))}</code>",
                            user=message.from_user,
                            message=message,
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
                    if acc is None:
                        await safe_tg_call(
                            lambda: client.send_message(
                                message.chat.id,
                                "**Bot `/b/` links require a session. Use `/login` or configure a shared session.**",
                                reply_to_message_id=message.id,
                            ),
                            label="no_acc_b",
                        )
                        break
                    username = datas[4]
                    try:
                        await handle_private(client, acc, message, username, msgid, mode)
                    except Exception as e:
                        print(f"[handle_private /b/ error] {e}")
                        await send_log(
                            client,
                            f"<b>⚠️ Task Error (/b/)</b>\n• <b>Error:</b> <code>{html.escape(str(e))}</code>",
                            user=message.from_user,
                            message=message,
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
                        quota_note = ""
                        is_sub_or_admin, _, _ = await check_user_access(user_id)
                        if not is_sub_or_admin:
                            left_after = await _consume_free_quota(user_id)
                            quota_note = f"\n• <b>Free Quota Left:</b> <code>{left_after}/{FREE_QUOTA_LIMIT}</code>"
                        await send_log(
                            client,
                            f"<b>✅ Forwarded (Public)</b>\n• <b>From:</b> {_fmt_chat(msg.chat or username)} (msg <code>{msgid}</code>)\n• <b>To:</b> {_fmt_chat(message.chat)}\n• <b>Mode:</b> <code>{mode}</code>\n• <b>Type/File:</b> <code>{mtype}</code> — <code>{html.escape(fname)}</code>\n• <b>Size:</b> <code>{_human_size(fsize)}</code>\n• <b>Elapsed:</b> <code>{time.monotonic() - t0:.2f}s</code>{quota_note}",
                            user=message.from_user,
                            message=message,
                        )
                    except Exception:
                        if acc is None:
                            await safe_tg_call(
                                lambda: client.send_message(
                                    message.chat.id,
                                    "**Could not copy this post directly and no session is available for fallback.**",
                                    reply_to_message_id=message.id,
                                ),
                                label="no_acc_pub_fallback",
                            )
                            continue
                        try:
                            await handle_private(client, acc, message, username, msgid, mode)
                        except Exception as e:
                            print(f"[public fallback error] {e}")
                            await send_log(
                                client,
                                f"<b>⚠️ Task Error (public)</b>\n• <b>Error:</b> <code>{html.escape(str(e))}</code>",
                                user=message.from_user,
                                message=message,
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

    is_paid_or_admin, _, _ = await check_user_access(user_id)

    async def _after_private_success(tag: str):
        quota_note = ""
        if not is_paid_or_admin:
            left_after = await _consume_free_quota(user_id)
            quota_note = f"\n• <b>Free Quota Left:</b> <code>{left_after}/{FREE_QUOTA_LIMIT}</code>"
        await send_log(
            client,
            f"<b>✅ Forwarded ({tag})</b>\n• <b>From:</b> {src_label} (msg <code>{msgid}</code>)\n• <b>To:</b> {dst_label}\n• <b>Type/File:</b> <code>{mtype}</code> — <code>{html.escape(fname)}</code>\n• <b>Size:</b> <code>{_human_size(fsize)}</code>\n• <b>Elapsed:</b> <code>{time.monotonic() - t0:.2f}s</code>{quota_note}",
            user=message.from_user,
            message=message,
        )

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
            await _after_private_success("bot_anon")
            return
        except Exception as e:
            await send_log(
                client,
                f"<b>⚠️ bot_anon copy_message failed, falling back</b>\n• <b>Error:</b> <code>{html.escape(str(e))}</code>",
                user=message.from_user,
                message=message,
            )

            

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
            await _after_private_success("text")
        except Exception as e:
            print(f"[send text error] {e}")
            await send_log(
                client,
                f"<b>⚠️ Text Failed</b>\n• <b>Error:</b> <code>{html.escape(str(e))}</code>",
                user=message.from_user,
                message=message,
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
                f"<b>❌ Download Failed</b>\n• <b>From:</b> {src_label} → <b>To:</b> {dst_label}\n• <b>File:</b> <code>{html.escape(fname)}</code> (<code>{_human_size(fsize)}</code>)\n• <b>Error:</b> <code>{html.escape(str(e))}</code>",
                user=message.from_user,
                message=message,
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
            await _after_private_success(mode)
        except Exception as e:
            print(f"[upload {msg_type.lower()} error] {e}")
            await send_log(
                client,
                f"<b>❌ Upload Failed ({mode})</b>\n• <b>From:</b> {src_label} → <b>To:</b> {dst_label}\n• <b>File:</b> <code>{html.escape(fname)}</code> (<code>{_human_size(fsize)}</code>)\n• <b>Error:</b> <code>{html.escape(str(e))}</code>",
                user=message.from_user,
                message=message,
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
