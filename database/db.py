from datetime import datetime, timedelta, timezone
import motor.motor_asyncio
from config import DB_NAME, DB_URI


def _parse_int_or_default(val, default):
    try:
        if val is None or str(val).strip() == "":
            return default
        return int(val)
    except (ValueError, TypeError):
        return default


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


class Database:

    def __init__(self, uri, database_name):
        self._client = motor.motor_asyncio.AsyncIOMotorClient(uri)
        self.db = self._client[database_name]
        self.col = self.db.users
        self.subs = self.db.subscriptions
        self.admins = self.db.admins
        self.settings = self.db.settings

    def new_user(self, id, name, username=None):
        now = datetime.now(timezone.utc)
        doc = dict(
            id=int(id),
            name=name,
            session=None,
            api_id=None,
            api_hash=None,
            joined_at=now,
            last_active=now,
            events=1,
            tasks=0,
        )
        if username:
            doc["username"] = str(username).lstrip("@").lower()
        return doc

    async def add_user(self, id, name, username=None):
        user = self.new_user(id, name, username=username)
        await self.col.insert_one(user)

    async def touch_user(self, id, name="User", username=None):
        now = datetime.now(timezone.utc)
        update_set = {"name": name, "last_active": now}
        if username is not None:
            cleaned = str(username).lstrip("@").lower()
            update_set["username"] = cleaned if cleaned else None
        await self.col.update_one(
            {"id": int(id)},
            {
                "$set": update_set,
                "$setOnInsert": {"id": int(id), "joined_at": now, "events": 0, "tasks": 0},
            },
            upsert=True,
        )

    async def record_user_event(self, user_id: int, is_task: bool = False):
        now = datetime.now(timezone.utc)
        inc = {"events": 1}
        if is_task:
            inc["tasks"] = 1
        await self.col.update_one(
            {"id": int(user_id)},
            {
                "$set": {"last_active": now},
                "$setOnInsert": {"id": int(user_id), "joined_at": now},
                "$inc": inc,
            },
            upsert=True,
        )

    async def is_user_exist(self, id):
        user = await self.col.find_one({"id": int(id)})
        return bool(user)

    async def total_users_count(self):
        return await self.col.count_documents({})

    async def get_total_users_count(self):
        return await self.col.count_documents({})

    async def get_active_users_count(self, days: int = 7):
        cutoff = datetime.now(timezone.utc) - timedelta(days=int(days))
        return await self.col.count_documents({"last_active": {"$gte": cutoff}})

    async def get_user_stats_breakdown(self, days: int = 7) -> dict:
        now = datetime.now(timezone.utc)
        cutoff = now - timedelta(days=int(days))
        total = await self.col.count_documents({})
        active = await self.col.count_documents({"last_active": {"$gte": cutoff}})
        inactive = max(0, total - active)
        one_time = await self.col.count_documents(
            {"$or": [{"events": {"$lte": 1}}, {"events": {"$exists": False}}]}
        )
        return {
            "total": total,
            "active": active,
            "inactive": inactive,
            "one_time": one_time,
        }

    async def get_subscribed_users_list(self, limit: int = 60) -> list[dict]:
        now = datetime.now(timezone.utc)
        subs = []
        cursor = self.subs.find({"expires_at": {"$gt": now}}).sort("expires_at", 1)
        async for s in cursor:
            uid = s.get("user_id")
            if uid is None:
                continue
            user = await self.col.find_one({"id": int(uid)})
            exp = s["expires_at"]
            if exp.tzinfo is None:
                exp = exp.replace(tzinfo=timezone.utc)
            subs.append(
                {
                    "id": int(uid),
                    "name": (user.get("name") if user else None) or "User",
                    "username": user.get("username") if user else None,
                    "expires_at": exp,
                    "last_active": user.get("last_active") if user else None,
                }
            )
            if len(subs) >= limit:
                break
        return subs

    async def search_users(self, query: str, limit: int = 15) -> list[dict]:
        q = (query or "").strip()
        if not q:
            return []
        q_clean = q.lstrip("@")
        conds = []
        if q_clean.isdigit():
            conds.append({"id": int(q_clean)})
        conds.append({"name": {"$regex": q_clean, "$options": "i"}})
        conds.append({"username": {"$regex": q_clean, "$options": "i"}})

        results = []
        cursor = self.col.find({"$or": conds}).sort("last_active", -1).limit(limit)
        async for u in cursor:
            uid = u.get("id")
            if uid is None:
                continue
            exp = await self.get_subscription(int(uid))
            results.append(
                {
                    "id": int(uid),
                    "name": u.get("name") or "User",
                    "username": u.get("username"),
                    "last_active": u.get("last_active"),
                    "events": int(u.get("events", 0) or 0),
                    "expires_at": exp,
                }
            )
        return results

    async def get_all_users(self):
        return self.col.find({})

    async def delete_user(self, user_id):
        await self.col.delete_many({"id": int(user_id)})

    async def set_session(self, id, session):
        await self.col.update_one({"id": int(id)}, {"$set": {"session": session}})

    async def get_session(self, id):
        user = await self.col.find_one({"id": int(id)})
        return user.get("session") if user else None

    async def set_api_id(self, id, api_id):
        await self.col.update_one({"id": int(id)}, {"$set": {"api_id": api_id}})

    async def get_api_id(self, id):
        user = await self.col.find_one({"id": int(id)})
        return user.get("api_id") if user else None

    async def set_api_hash(self, id, api_hash):
        await self.col.update_one({"id": int(id)}, {"$set": {"api_hash": api_hash}})

    async def get_api_hash(self, id):
        user = await self.col.find_one({"id": int(id)})
        return user.get("api_hash") if user else None

    # ----------------- SUBSCRIPTIONS -----------------

    async def set_subscription(self, user_id: int, days: int):
        now = datetime.now(timezone.utc)
        uid = int(user_id)
        existing = await self.subs.find_one({"user_id": uid})
        base_time = now
        if existing and existing.get("expires_at"):
            exp = existing["expires_at"]
            if exp.tzinfo is None:
                exp = exp.replace(tzinfo=timezone.utc)
            if exp > now:
                base_time = exp
        new_expiry = base_time + timedelta(days=int(days))
        await self.subs.update_one(
            {"user_id": uid},
            {
                "$set": {
                    "user_id": uid,
                    "expires_at": new_expiry,
                    "updated_at": now,
                }
            },
            upsert=True,
        )
        return new_expiry

    async def remove_subscription(self, user_id: int):
        await self.subs.delete_one({"user_id": int(user_id)})

    async def get_subscription(self, user_id: int):
        doc = await self.subs.find_one({"user_id": int(user_id)})
        if not doc or not doc.get("expires_at"):
            return None
        exp = doc["expires_at"]
        if exp.tzinfo is None:
            exp = exp.replace(tzinfo=timezone.utc)
        if exp <= datetime.now(timezone.utc):
            return None
        return exp

    async def count_active_subscriptions(self) -> int:
        now = datetime.now(timezone.utc)
        return await self.subs.count_documents({"expires_at": {"$gt": now}})

    # ----------------- DB ADMINS -----------------

    async def add_db_admin(self, user_id: int):
        uid = int(user_id)
        await self.admins.update_one(
            {"user_id": uid},
            {"$set": {"user_id": uid, "added_at": datetime.now(timezone.utc)}},
            upsert=True,
        )

    async def remove_db_admin(self, user_id: int):
        await self.admins.delete_one({"user_id": int(user_id)})

    async def is_db_admin(self, user_id: int) -> bool:
        doc = await self.admins.find_one({"user_id": int(user_id)})
        return doc is not None

    async def get_db_admins(self) -> list[int]:
        cursor = self.admins.find({})
        return [int(d["user_id"]) async for d in cursor if "user_id" in d]

    # ----------------- BOT SETTINGS -----------------

    async def get_setting(self, key: str):
        doc = await self.settings.find_one({"_id": key})
        return doc.get("value") if doc else None

    async def set_setting(self, key: str, value):
        await self.settings.update_one(
            {"_id": key},
            {"$set": {"value": value, "updated_at": datetime.now(timezone.utc)}},
            upsert=True,
        )


_resolved_db_name = DB_NAME.strip() if isinstance(DB_NAME, str) and DB_NAME.strip() else "TechVJDemoBot"
db = Database(DB_URI, _resolved_db_name)
