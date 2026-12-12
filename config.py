import os


def _parse_bool(val, default: bool) -> bool:
    if val is None:
        return default
    if isinstance(val, bool):
        return val
    s = str(val).strip().lower()
    if s in ("1", "true", "yes", "on"):
        return True
    if s in ("0", "false", "no", "off"):
        return False
    return default


def _parse_int(val, default: int = 0) -> int:
    try:
        if val is None or str(val).strip() == "":
            return default
        return int(str(val).strip())
    except (ValueError, TypeError):
        return default


def _parse_admins(raw: str, fallback_id: int = 607352393) -> list[int]:
    if not raw or not raw.strip():
        return [fallback_id]
    tokens = raw.replace(",", " ").split()
    ids = [int(t) for t in tokens if t.lstrip("-").isdigit()]
    return ids if ids else [fallback_id]


# Login feature, if you want then True , if you don't want then False
LOGIN_SYSTEM = _parse_bool(os.environ.get("LOGIN_SYSTEM"), True)

if LOGIN_SYSTEM is False:
    # if login system is False then fill your tg account session below
    STRING_SESSION = os.environ.get("STRING_SESSION", "")
else:
    STRING_SESSION = None

# Bot token @Botfather
BOT_TOKEN = os.environ.get("BOT_TOKEN", "")

# Your API ID from my.telegram.org
API_ID = _parse_int(os.environ.get("API_ID"), 0)

# Your API Hash from my.telegram.org
API_HASH = os.environ.get("API_HASH", "")

# Your Owner / Admin Id(s) For Broadcast, Subscriptions & Unlimited Access
# Supports a single ID ("6073523936") or space/comma-separated IDs ("6073523936 123456")
ADMINS = _parse_admins(os.environ.get("ADMINS", "607352393"), 607352393)

# Log Channel ID (e.g. -1001234567890) where bot events and errors are saved; 0 disables
LOG_CHANNEL = _parse_int(os.environ.get("LOG_CHANNEL"), 0)

# Window (in days) used to count active users in /admin
ACTIVE_USER_DAYS = _parse_int(os.environ.get("ACTIVE_USER_DAYS"), 7)

# Your Channel Id In Which Bot Upload Downloaded Video/File/Message etc.
# And Make Your Bot Admin In this channel with full rights.
# if you don't want to upload in channel then leave it blank don't fill anything.
CHANNEL_ID = os.environ.get("CHANNEL_ID", "")

# Your Mongodb Database Url
# Warning - Give Db uri in deploy server environment variable, don't give in repo.
DB_URI = os.environ.get("DB_URI", "")
DB_NAME = os.environ.get("DB_NAME", "savecontentbot")

# Increase time as much as possible to avoid floodwait, spamming and tg account ban issues.
WAITING_TIME = _parse_int(os.environ.get("WAITING_TIME"), 10)

# If You Want Error Message In Your Personal Message Then Turn It True Else If You Don't Want Then False
ERROR_MESSAGE = _parse_bool(os.environ.get("ERROR_MESSAGE"), True)
