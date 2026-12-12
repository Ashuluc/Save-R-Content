<p align="center">
  <img src="https://i.ibb.co/dJ0gpJf1/photo-2025-06-16-12-07-05-7516517596376596504.jpg" alt="VJ Save Restricted Bot Logo">
</p>
<h1 align="center">
  VJ Save Restricted Bot
</h1>


*A Telegram Bot, Which Can Send You Accessible Content By Its Post Link With <b>Login Feature, Subscription Access, Admin Panel &amp; Log Channel.</b>*

*Added **TG Account Protection** Security To Prevent Account From Ban Issue, Not Totally But Now TG Account Ban Chance Is Low.*

---

<b>Watch Video Tutorial - [Click Here](https://youtu.be/BFEvSX5vIMg)</b>

---

## Features &amp; Behavior

- **Direct Chat Delivery:** Uploads/sends processed items directly in the chat or group where the link was sent (with live download/upload progress bar, speed, and ETA).
- **Subscription Gating:** Regular users require an active subscription in MongoDB; admins have unlimited access.
- **Admin Management &amp; Broadcast:** Admins can manage subscriptions, promote/demote database admins, check active users/stats, and broadcast messages.
- **Event Logging:** Key bot events, subscription changes, admin promotions, broadcast summaries, and errors can be sent to a dedicated log channel.

---

## Variables

- `LOGIN_SYSTEM` : Set `True` or `False` as per your need.
- `STRING_SESSION` : Your TG account session string; required if `LOGIN_SYSTEM` is `False`. ( ⚠️ Warning - Set `STRING_SESSION` in your deployment environment variables, not in the repo )
- `API_HASH` : Your API Hash from [Telegram Website](https://my.telegram.org) — Watch [Video Tutorial](https://youtu.be/LDtgwpI-N7M)
- `API_ID` : Your API ID from [Telegram Website](https://my.telegram.org) — Watch [Video Tutorial](https://youtu.be/LDtgwpI-N7M)
- `BOT_TOKEN` : Your Bot Token from [BotFather](https://telegram.me/BotFather) ( ⚠️ Warning - Set `BOT_TOKEN` in your deployment environment variables, not in the repo )
- `ADMINS` : Admin user ID(s) for unlimited access, subscriptions, admin management, and broadcasting (single ID or space/comma-separated IDs).
- `LOG_CHANNEL` : Log channel ID (e.g., `-1001234567890`) where bot logs and errors are saved; set to `0` to disable. Make your bot an admin in this channel.
- `ACTIVE_USER_DAYS` : Number of days used to calculate active users in `/admin` (default: `7`).
- `CHANNEL_ID` : Optional channel ID variable kept for compatibility; the link handler sends results directly to the chat where the link was posted.
- `DB_URI` : Your MongoDB database URL from [MongoDB](https://mongodb.com) — Watch [Video Tutorial](https://youtu.be/DAHRmFdw99o) ( ⚠️ Warning - Set `DB_URI` in your deployment environment variables, not in the repo )
- `DB_NAME` : MongoDB database name (default: `vjsavecontentbot`).
- `WAITING_TIME` : Delay in seconds between batch items to reduce floodwait and account risk (default: `10`).
- `ERROR_MESSAGE` : Set `True` or `False` to show or hide error messages in chat.
- `PYTHON_VERSION` : Recommended `3.11.11` (or `3.12.8`) on Render for dependency compatibility.

---

## Commands

### User Commands
- `/start` : Start the bot and view your access/subscription status
- `/help` : View usage instructions and command list
- `/checksub` : Check your subscription or admin status
- `/login` : Log in with your Telegram account session (when `LOGIN_SYSTEM` is `True`)
- `/logout` : Log out and clear your saved session
- `/cancel` : Cancel an ongoing batch task

### Admin Commands (Admins Only)
- `/admin` : Open the admin control panel with buttons for **Active Users**, **Stats**, and **Admins List**
- `/addsub <user_id> <days>` : Grant or extend a user's subscription by `<days>` days
- `/removesub <user_id>` : Remove a user's subscription
- `/checksub <user_id>` : Check a specific user's subscription status
- `/addadmin <user_id>` : Promote a user to admin (unlimited access)
- `/deladmin <user_id>` : Remove a user from database admins
- `/broadcast` : Reply to a message with `/broadcast` to send it to all registered users

---

## Usage

__FOR PUBLIC CHATS__

_Just send the post link (works in private chat or group)._


__FOR PRIVATE CHATS__

_First send the invite link of the chat (unnecessary if the logged-in/session account is already a member of the chat), then send the post link._


__FOR BOT CHATS__

_Send the link with `/b/`, the bot's username, and the message ID:_

