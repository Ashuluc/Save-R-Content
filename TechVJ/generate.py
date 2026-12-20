import asyncio
from pyrogram import Client, filters
from pyrogram.errors import (
    ApiIdInvalid,
    FloodWait,
    PasswordHashInvalid,
    PhoneCodeExpired,
    PhoneCodeInvalid,
    PhoneNumberInvalid,
    SessionPasswordNeeded,
)
from pyrogram.types import Message
from config import API_HASH, API_ID
from database.db import db

SESSION_STRING_SIZE = 351


@Client.on_message(filters.private & ~filters.forwarded & filters.command(["logout"]))
async def logout(client: Client, message: Message):
    if not message.from_user:
        return
    user_data = await db.get_session(message.from_user.id)
    if user_data is None:
        await message.reply("**You are not logged in.**")
        return
    await db.set_session(message.from_user.id, session=None)
    await message.reply("**Logout Successfully** ♦")


@Client.on_message(filters.private & ~filters.forwarded & filters.command(["login"]))
async def main(bot: Client, message: Message):
    if not message.from_user:
        return
    user_id = int(message.from_user.id)
    user_data = await db.get_session(user_id)
    if user_data is not None:
        await message.reply(
            "**You are already logged in. First `/logout` your old session, then do `/login`.**"
        )
        return

    await message.reply(
        "**How To Create Api Id And Api Hash.\n\nVideo Link :- https://youtu.be/LDtgwpI-N7M**"
    )
    api_id_msg = await bot.ask(
        user_id,
        "<b>Send Your API ID.\n\nClick On /skip To Skip This Process\n\nNOTE :- If You Skip This Then Your Account Ban Chance Is High.</b>",
        filters=filters.text,
    )
    if api_id_msg.text == "/skip":
        api_id = API_ID
        api_hash = API_HASH
    else:
        try:
            api_id = int((api_id_msg.text or "").strip())
        except ValueError:
            await api_id_msg.reply(
                "**Api id must be an integer, start your process again by /login**",
                quote=True,
            )
            return
        api_hash_msg = await bot.ask(user_id, "**Now Send Me Your API HASH**", filters=filters.text)
        api_hash = (api_hash_msg.text or "").strip()

    phone_number_msg = await bot.ask(
        chat_id=user_id,
        text=(
            "<b>Please send your phone number which includes country code</b>\n"
            "<b>Example:</b> <code>+13124562345, +9171828181889</code>"
        ),
    )
    if phone_number_msg.text == "/cancel":
        return await phone_number_msg.reply("<b>process cancelled !</b>")
    phone_number = (phone_number_msg.text or "").strip()

    client = Client(":memory:", api_id, api_hash, sleep_threshold=60)
    await client.connect()
    await phone_number_msg.reply("Sending OTP...")
    try:
        code = await client.send_code(phone_number)
        phone_code_msg = await bot.ask(
            user_id,
            (
                "Please check for an OTP in official telegram account. If you got it, "
                "send OTP here after reading the below format.\n\n"
                "If OTP is `12345`, **please send it as** `1 2 3 4 5`.\n\n"
                "**Enter /cancel to cancel The Process**"
            ),
            filters=filters.text,
            timeout=600,
        )
    except ApiIdInvalid:
        await client.disconnect()
        await phone_number_msg.reply("**`API_ID` or `API_HASH` is invalid.**")
        return
    except PhoneNumberInvalid:
        await client.disconnect()
        await phone_number_msg.reply("`PHONE_NUMBER` **is invalid.**")
        return

    if phone_code_msg.text == "/cancel":
        await client.disconnect()
        return await phone_code_msg.reply("<b>process cancelled !</b>")

    try:
        phone_code = (phone_code_msg.text or "").replace(" ", "")
        await client.sign_in(phone_number, code.phone_code_hash, phone_code)
    except PhoneCodeInvalid:
        await client.disconnect()
        await phone_code_msg.reply("**OTP is invalid.**")
        return
    except PhoneCodeExpired:
        await client.disconnect()
        await phone_code_msg.reply("**OTP is expired.**")
        return
    except SessionPasswordNeeded:
        two_step_msg = await bot.ask(
            user_id,
            "**Your account has enabled two-step verification. Please provide the password.\n\nEnter /cancel to cancel The Process**",
            filters=filters.text,
            timeout=300,
        )
        if two_step_msg.text == "/cancel":
            await client.disconnect()
            return await two_step_msg.reply("<b>process cancelled !</b>")
        try:
            password = two_step_msg.text
            await client.check_password(password=password)
        except PasswordHashInvalid:
            await client.disconnect()
            await two_step_msg.reply("**Invalid Password Provided**")
            return

    string_session = await client.export_session_string()
    await client.disconnect()
    if len(string_session) < SESSION_STRING_SIZE:
        return await message.reply("<b>invalid session string</b>")

    try:
        uclient = Client(
            ":memory:",
            session_string=string_session,
            api_id=api_id,
            api_hash=api_hash,
            sleep_threshold=60,
        )
        await uclient.connect()
        await db.set_session(user_id, session=string_session)
        await db.set_api_id(user_id, api_id=api_id)
        await db.set_api_hash(user_id, api_hash=api_hash)
        try:
            await uclient.disconnect()
        except Exception:
            pass
    except Exception as e:
        return await message.reply_text(f"<b>ERROR IN LOGIN:</b> `{e}`")

    try:
        await bot.send_message(
            user_id,
            "<b>Account Login Successfully.\n\nIf You Get Any Error Related To AUTH KEY Then /logout first and /login again</b>",
        )
    except FloodWait as fw:
        await asyncio.sleep(int(getattr(fw, "value", 5)) + 1)
