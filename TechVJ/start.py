# Don't Remove Credit Tg - @VJ_Bots
# Subscribe YouTube Channel For Amazing Bot https://youtube.com/@Tech_VJ
# Ask Doubt on telegram @KingVJ01

import os
import asyncio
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
from pyrogram.types import InlineKeyboardMarkup, InlineKeyboardButton, Message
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


class batch_temp(object):
    IS_BATCH = {}


def _safe_remove(path: str | None):
    if path and os.path.exists(path):
        try:
            os.remove(path)
        except Exception:
            pass


async def downstatus(client, statusfile, message, chat):
    while not os.path.exists(statusfile):
        await asyncio.sleep(3)

    while os.path.exists(statusfile):
        try:
            with open(statusfile, "r", encoding="utf-8") as downread:
                txt = downread.read()
            await client.edit_message_text(chat, message.id, f"**Downloaded:** **{txt}**")
            await asyncio.sleep(10)
        except asyncio.CancelledError:
            break
        except Exception:
            await asyncio.sleep(5)


async def upstatus(client, statusfile, message, chat):
    while not os.path.exists(statusfile):
        await asyncio.sleep(3)

    while os.path.exists(statusfile):
        try:
            with open(statusfile, "r", encoding="utf-8") as upread:
                txt = upread.read()
            await client.edit_message_text(chat, message.id, f"**Uploaded:** **{txt}**")
            await asyncio.sleep(10)
        except asyncio.CancelledError:
            break
        except Exception:
            await asyncio.sleep(5)


def progress(current, total, message, type):
    if not total:
        return
    with open(f"{message.id}{type}status.txt", "w", encoding="utf-8") as fileup:
        fileup.write(f"{current * 100 / total:.1f}%")


@Client.on_message(filters.command(["start"]))
async def send_start(client: Client, message: Message):
    if not message.from_user:
        return
    if not await db.is_user_exist(message.from_user.id):
        await db.add_user(message.from_user.id, message.from_user.first_name)
    buttons = [
        [InlineKeyboardButton("❣️ Developer", url="https://t.me/kingvj01")],
        [
            InlineKeyboardButton("🔍 sᴜᴘᴘᴏʀᴛ ɢʀᴏᴜᴘ", url="https://t.me/vj_bot_disscussion"),
            InlineKeyboardButton("🤖 ᴜᴘᴅᴀᴛᴇ ᴄʜᴀɴɴᴇʟ", url="https://t.me/vj_bots"),
        ],
    ]
    reply_markup = InlineKeyboardMarkup(buttons)
    await client.send_message(
        chat_id=message.chat.id,
        text=(
            f"<b>👋 Hi {message.from_user.mention}, I am Save Restricted Content Bot, "
            f"I can send you restricted content by its post link.\n\n"
            f"For downloading restricted content /login first.\n\n"
            f"Know how to use bot by - /help</b>"
        ),
        reply_markup=reply_markup,
        reply_to_message_id=message.id,
    )


@Client.on_message(filters.command(["help"]))
async def send_help(client: Client, message: Message):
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


@Client.on_message(filters.text & filters.private)
async def save(client: Client, message: Message):
    if not message.from_user or not message.text:
        return

    user_id = message.from_user.id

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

    if CHANNEL_ID:
        try:
            chat = int(CHANNEL_ID)
        except ValueError:
            chat = message.chat.id
    else:
        chat = message.chat.id

    if batch_temp.IS_BATCH.get(user_id):
        return

    if msg_type == "Text":
        try:
            await client.send_message(
                chat,
                msg.text,
                entities=msg.entities,
                reply_to_message_id=message.id,
                parse_mode=enums.ParseMode.HTML,
            )
        except Exception as e:
            if ERROR_MESSAGE is True:
                await client.send_message(
                    message.chat.id,
                    f"Error: {e}",
                    reply_to_message_id=message.id,
                    parse_mode=enums.ParseMode.HTML,
                )
        return

    down_status_file = f"{message.id}downstatus.txt"
    up_status_file = f"{message.id}upstatus.txt"
    file = None
    ph_path = None
    down_task = None
    up_task = None
    smsg = None

    try:
        smsg = await client.send_message(
            message.chat.id, "**Downloading**", reply_to_message_id=message.id
        )
        down_task = asyncio.create_task(downstatus(client, down_status_file, smsg, chat))
        try:
            file = await acc.download_media(
                msg, progress=progress, progress_args=[message, "down"]
            )
        except Exception as e:
            if ERROR_MESSAGE is True:
                await client.send_message(
                    message.chat.id,
                    f"Error: {e}",
                    reply_to_message_id=message.id,
                    parse_mode=enums.ParseMode.HTML,
                )
            return
        finally:
            _safe_remove(down_status_file)
            if down_task:
                down_task.cancel()

        if not file or batch_temp.IS_BATCH.get(user_id):
            return

        up_task = asyncio.create_task(upstatus(client, up_status_file, smsg, chat))
        caption = msg.caption if msg.caption else None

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
                    reply_to_message_id=message.id,
                    parse_mode=enums.ParseMode.HTML,
                    progress=progress,
                    progress_args=[message, "up"],
                )
            except Exception as e:
                if ERROR_MESSAGE is True:
                    await client.send_message(
                        message.chat.id,
                        f"Error: {e}",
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
                    reply_to_message_id=message.id,
                    parse_mode=enums.ParseMode.HTML,
                    progress=progress,
                    progress_args=[message, "up"],
                )
            except Exception as e:
                if ERROR_MESSAGE is True:
                    await client.send_message(
                        message.chat.id,
                        f"Error: {e}",
                        reply_to_message_id=message.id,
                        parse_mode=enums.ParseMode.HTML,
                    )

        elif msg_type == "Animation":
            try:
                await client.send_animation(
                    chat,
                    file,
                    reply_to_message_id=message.id,
                    parse_mode=enums.ParseMode.HTML,
                )
            except Exception as e:
                if ERROR_MESSAGE is True:
                    await client.send_message(
                        message.chat.id,
                        f"Error: {e}",
                        reply_to_message_id=message.id,
                        parse_mode=enums.ParseMode.HTML,
                    )

        elif msg_type == "Sticker":
            try:
                await client.send_sticker(
                    chat,
                    file,
                    reply_to_message_id=message.id,
                    parse_mode=enums.ParseMode.HTML,
                )
            except Exception as e:
                if ERROR_MESSAGE is True:
                    await client.send_message(
                        message.chat.id,
                        f"Error: {e}",
                        reply_to_message_id=message.id,
                        parse_mode=enums.ParseMode.HTML,
                    )

        elif msg_type == "Voice":
            try:
                await client.send_voice(
                    chat,
                    file,
                    caption=caption,
                    caption_entities=msg.caption_entities,
                    reply_to_message_id=message.id,
                    parse_mode=enums.ParseMode.HTML,
                    progress=progress,
                    progress_args=[message, "up"],
                )
            except Exception as e:
                if ERROR_MESSAGE is True:
                    await client.send_message(
                        message.chat.id,
                        f"Error: {e}",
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
                    reply_to_message_id=message.id,
                    parse_mode=enums.ParseMode.HTML,
                    progress=progress,
                    progress_args=[message, "up"],
                )
            except Exception as e:
                if ERROR_MESSAGE is True:
                    await client.send_message(
                        message.chat.id,
                        f"Error: {e}",
                        reply_to_message_id=message.id,
                        parse_mode=enums.ParseMode.HTML,
                    )

        elif msg_type == "Photo":
            try:
                await client.send_photo(
                    chat,
                    file,
                    caption=caption,
                    reply_to_message_id=message.id,
                    parse_mode=enums.ParseMode.HTML,
                )
            except Exception as e:
                if ERROR_MESSAGE is True:
                    await client.send_message(
                        message.chat.id,
                        f"Error: {e}",
                        reply_to_message_id=message.id,
                        parse_mode=enums.ParseMode.HTML,
                    )
    finally:
        _safe_remove(down_status_file)
        _safe_remove(up_status_file)
        _safe_remove(file)
        _safe_remove(ph_path)
        for task in (down_task, up_task):
            if task and not task.done():
                task.cancel()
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


# Don't Remove Credit @VJ_Bots
# Subscribe YouTube Channel For Amazing Bot @Tech_VJ
# Ask Doubt on telegram @KingVJ01
