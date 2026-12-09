from __future__ import annotations

import logging
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from aiogram.types import User as TelegramUser
from sqlalchemy import delete, event, func, inspect, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from bot.config import load_config
from bot.constants import SESSION_TTL_HOURS
from bot.models import (
    AudioCache,
    Base,
    BotSetting,
    Channel,
    ChatJoinRequest,
    DownloadStat,
    KnownChat,
    MediaCache,
    SessionData,
    User,
)
from bot.utils import utcnow

logger = logging.getLogger(__name__)
_config = load_config()

DEFAULT_SETTINGS = {
    "sub_version": "0",
    "auto_broadcast_mode": "0",
    "hourly_promo_enabled": "1",
    "last_hourly_promo_ts": "0",
    "caption_ad": "",
}

EXPECTED_COLUMNS: dict[str, dict[str, str]] = {
    "users": {
        "user_id": "BIGINT",
        "full_name": "VARCHAR(255) DEFAULT ''",
        "username": "VARCHAR(64)",
        "is_active": "BOOLEAN DEFAULT 1 NOT NULL",
        "verified_sub_version": "INTEGER DEFAULT 0 NOT NULL",
        "last_promo_msg_id": "BIGINT",
        "created_at": "DATETIME",
    },
    "audio_cache": {
        "track_key": "VARCHAR(512)",
        "file_id": "VARCHAR(512)",
        "title": "VARCHAR(512) DEFAULT ''",
        "performer": "VARCHAR(512) DEFAULT ''",
        "duration": "INTEGER DEFAULT 0 NOT NULL",
        "created_at": "DATETIME",
    },
    "media_cache": {
        "url_hash": "VARCHAR(255)",
        "file_id": "VARCHAR(512)",
        "media_type": "VARCHAR(32) DEFAULT 'video'",
        "created_at": "DATETIME",
    },
    "channels": {
        "title": "VARCHAR(255)",
        "url": "TEXT",
        "chat_id": "VARCHAR(64)",
        "chat_type": "VARCHAR(32) DEFAULT 'channel'",
        "check_member": "BOOLEAN DEFAULT 1 NOT NULL",
        "created_at": "DATETIME",
    },
    "known_chats": {
        "title": "VARCHAR(255) DEFAULT ''",
        "username": "VARCHAR(64)",
        "chat_type": "VARCHAR(32) DEFAULT 'channel'",
        "invite_link": "TEXT",
        "updated_at": "DATETIME",
    },
    "chat_join_requests": {
        "chat_id": "VARCHAR(64)",
        "user_id": "BIGINT",
        "created_at": "DATETIME",
    },
    "bot_settings": {
        "value": "TEXT DEFAULT ''",
    },
    "download_stats": {
        "kind": "VARCHAR(32)",
        "created_at": "DATETIME",
    },
    "sessions": {
        "user_id": "BIGINT",
        "kind": "VARCHAR(32)",
        "data": "JSON",
        "created_at": "DATETIME",
    },
}


def normalize_database_url(url: str) -> str:
    value = url.strip()
    if value.startswith("postgres://"):
        value = "postgresql+asyncpg://" + value[len("postgres://") :]
    elif value.startswith("postgresql://"):
        value = "postgresql+asyncpg://" + value[len("postgresql://") :]
    elif value.startswith("sqlite://") and not value.startswith("sqlite+aiosqlite://"):
        value = "sqlite+aiosqlite://" + value[len("sqlite://") :]
    return value


def _prepare_database_url(url: str) -> str:
    normalized = normalize_database_url(url)
    parsed = make_url(normalized)
    if parsed.get_backend_name() != "sqlite":
        return normalized
    database = parsed.database
    if not database or database == ":memory:":
        return normalized
    path = Path(database)
    if not path.is_absolute():
        path = (_config.project_root / path).resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    return parsed.set(database=str(path)).render_as_string(hide_password=False)


DATABASE_URL = _prepare_database_url(_config.database_url)
IS_SQLITE = DATABASE_URL.startswith("sqlite")

if IS_SQLITE:
    engine = create_async_engine(DATABASE_URL, pool_pre_ping=True, connect_args={"timeout": 30})
else:
    engine = create_async_engine(DATABASE_URL, pool_pre_ping=True)
async_session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)


if IS_SQLITE:

    @event.listens_for(engine.sync_engine, "connect")
    def _sqlite_pragmas(dbapi_connection, _connection_record) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA synchronous=NORMAL")
        cursor.execute("PRAGMA busy_timeout=30000")
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


@asynccontextmanager
async def session_scope() -> AsyncIterator[AsyncSession]:
    async with async_session_factory() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


def _migrate_columns(sync_connection) -> None:
    inspector = inspect(sync_connection)
    existing_tables = set(inspector.get_table_names())
    for table_name, columns in EXPECTED_COLUMNS.items():
        if table_name not in existing_tables:
            continue
        existing_columns = {column["name"] for column in inspector.get_columns(table_name)}
        for column_name, ddl_type in columns.items():
            if column_name in existing_columns:
                continue
            statement = f"ALTER TABLE {table_name} ADD COLUMN {column_name} {ddl_type}"
            try:
                sync_connection.execute(text(statement))
                logger.info("Added missing column %s.%s", table_name, column_name)
            except Exception as exc:
                logger.warning("Column migration skipped %s.%s: %s", table_name, column_name, exc)


async def init_db() -> None:
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
        await connection.run_sync(_migrate_columns)
    async with session_scope() as session:
        for key, value in DEFAULT_SETTINGS.items():
            setting = await session.get(BotSetting, key)
            if setting is None:
                session.add(BotSetting(key=key, value=value))
    await cleanup_sessions()


async def close_db() -> None:
    await engine.dispose()


def sqlite_database_path() -> Path | None:
    if not IS_SQLITE:
        return None
    database = make_url(DATABASE_URL).database
    if not database or database == ":memory:":
        return None
    return Path(database)


def _full_name(tg_user: TelegramUser) -> str:
    parts = [tg_user.first_name or "", tg_user.last_name or ""]
    return " ".join(part.strip() for part in parts if part and part.strip())


async def upsert_user(tg_user: TelegramUser) -> None:
    now = utcnow()
    full_name = _full_name(tg_user)[:255]
    async with session_scope() as session:
        user = await session.get(User, tg_user.id)
        if user is None:
            session.add(
                User(
                    user_id=tg_user.id,
                    full_name=full_name,
                    username=tg_user.username,
                    is_active=True,
                    verified_sub_version=0,
                    created_at=now,
                )
            )
        else:
            user.full_name = full_name
            user.username = tg_user.username
            user.is_active = True


async def mark_user_inactive(user_id: int) -> None:
    async with session_scope() as session:
        user = await session.get(User, user_id)
        if user is not None:
            user.is_active = False


async def get_user_ids(active_only: bool = False) -> list[int]:
    async with session_scope() as session:
        query = select(User.user_id)
        if active_only:
            query = query.where(User.is_active.is_(True))
        result = await session.execute(query.order_by(User.user_id))
        return [row[0] for row in result.all()]


async def get_user_rows() -> list[dict[str, Any]]:
    async with session_scope() as session:
        result = await session.execute(select(User).order_by(User.user_id))
        users = result.scalars().all()
        return [
            {
                "id": user.user_id,
                "user_id": user.user_id,
                "full_name": user.full_name or "",
                "username": user.username or "",
                "is_active": bool(user.is_active),
                "verified_sub_version": int(user.verified_sub_version or 0),
                "joined_at": user.created_at.isoformat() if user.created_at else "",
                "created_at": user.created_at.isoformat() if user.created_at else "",
            }
            for user in users
        ]


async def get_promo_rows() -> list[dict[str, Any]]:
    async with session_scope() as session:
        result = await session.execute(
            select(User.user_id, User.last_promo_msg_id).where(User.is_active.is_(True)).order_by(User.user_id)
        )
        return [
            {"user_id": int(row[0]), "last_promo_msg_id": row[1]}
            for row in result.all()
        ]


async def update_last_promo_msg_id(user_id: int, message_id: int | None) -> None:
    async with session_scope() as session:
        user = await session.get(User, user_id)
        if user is not None:
            user.last_promo_msg_id = message_id


async def get_user_verified_sub_version(user_id: int) -> int:
    async with session_scope() as session:
        user = await session.get(User, user_id)
        if user is None:
            return 0
        return int(user.verified_sub_version or 0)


async def set_verified_sub_version(user_id: int, version: int) -> None:
    async with session_scope() as session:
        user = await session.get(User, user_id)
        if user is not None:
            user.verified_sub_version = int(version)


async def _get_setting(session: AsyncSession, key: str, default: str | None = None) -> str | None:
    setting = await session.get(BotSetting, key)
    if setting is not None:
        return setting.value
    return DEFAULT_SETTINGS.get(key, default)


async def get_setting(key: str, default: str | None = None) -> str | None:
    async with session_scope() as session:
        return await _get_setting(session, key, default)


async def get_int_setting(key: str, default: int = 0) -> int:
    value = await get_setting(key)
    try:
        return int(value or default)
    except (TypeError, ValueError):
        return default


async def set_setting(key: str, value: str) -> None:
    async with session_scope() as session:
        setting = await session.get(BotSetting, key)
        if setting is None:
            session.add(BotSetting(key=key, value=value))
        else:
            setting.value = value


async def set_int_setting(key: str, value: int) -> None:
    await set_setting(key, str(int(value)))


async def delete_setting(key: str) -> None:
    async with session_scope() as session:
        setting = await session.get(BotSetting, key)
        if setting is not None:
            await session.delete(setting)


async def get_sub_version() -> int:
    return await get_int_setting("sub_version", 0)


async def bump_sub_version() -> int:
    version = await get_sub_version() + 1
    await set_int_setting("sub_version", version)
    return version


async def record_download(kind: str) -> None:
    async with session_scope() as session:
        session.add(DownloadStat(kind=str(kind)[:32]))


async def get_stats() -> dict[str, int]:
    now = utcnow()
    async with session_scope() as session:
        total = (await session.execute(select(func.count()).select_from(User))).scalar_one()
        active = (
            await session.execute(select(func.count()).select_from(User).where(User.is_active.is_(True)))
        ).scalar_one()
        blocked = (
            await session.execute(select(func.count()).select_from(User).where(User.is_active.is_(False)))
        ).scalar_one()
        joined_24h = (
            await session.execute(
                select(func.count()).select_from(User).where(User.created_at >= now - timedelta(hours=24))
            )
        ).scalar_one()
        joined_7d = (
            await session.execute(
                select(func.count()).select_from(User).where(User.created_at >= now - timedelta(days=7))
            )
        ).scalar_one()
        cached_tracks = (await session.execute(select(func.count()).select_from(AudioCache))).scalar_one()
        cached_media = (await session.execute(select(func.count()).select_from(MediaCache))).scalar_one()
        downloads_total = (await session.execute(select(func.count()).select_from(DownloadStat))).scalar_one()
        by_kind: dict[str, int] = {}
        kind_rows = await session.execute(select(DownloadStat.kind, func.count()).group_by(DownloadStat.kind))
        for kind, count in kind_rows.all():
            by_kind[str(kind)] = int(count)
        return {
            "total_users": int(total),
            "active_users": int(active),
            "blocked_users": int(blocked),
            "joined_24h": int(joined_24h),
            "joined_7d": int(joined_7d),
            "downloads": int(downloads_total),
            "downloads_music": int(by_kind.get("music", 0)),
            "downloads_video": int(by_kind.get("video", 0)),
            "downloads_shazam": int(by_kind.get("shazam", 0)),
            "cached_tracks": int(cached_tracks),
            "cached_media": int(cached_media),
        }


async def get_channels() -> list[Channel]:
    async with session_scope() as session:
        result = await session.execute(select(Channel).order_by(Channel.id))
        return list(result.scalars().all())


async def add_channel(
    *,
    title: str,
    url: str,
    chat_id: str | None = None,
    chat_type: str = "channel",
    check_member: bool = True,
) -> Channel:
    async with session_scope() as session:
        channel = Channel(
            title=title[:255],
            url=url,
            chat_id=str(chat_id) if chat_id is not None else None,
            chat_type=chat_type or "channel",
            check_member=bool(check_member),
        )
        session.add(channel)
        await session.flush()
        return channel


async def delete_channel(channel_id: int) -> bool:
    async with session_scope() as session:
        channel = await session.get(Channel, channel_id)
        if channel is None:
            return False
        await session.delete(channel)
        return True


async def delete_all_channels() -> int:
    async with session_scope() as session:
        result = await session.execute(delete(Channel))
        return int(result.rowcount or 0)


async def update_channel_chat_id(
    channel_row_id: int,
    chat_id: str | int,
    chat_type: str | None = None,
    url: str | None = None,
) -> None:
    async with session_scope() as session:
        channel = await session.get(Channel, int(channel_row_id))
        if channel is None:
            return
        channel.chat_id = str(chat_id).strip()
        if chat_type:
            channel.chat_type = str(chat_type)
        if url:
            channel.url = url


async def upsert_known_chat(
    *,
    chat_id: str | int,
    title: str,
    username: str | None,
    chat_type: str,
    invite_link: str | None,
) -> KnownChat:
    chat_id_str = str(chat_id)
    async with session_scope() as session:
        known = await session.get(KnownChat, chat_id_str)
        if known is None:
            known = KnownChat(
                chat_id=chat_id_str,
                title=title or "",
                username=username,
                chat_type=chat_type or "channel",
                invite_link=invite_link,
            )
            session.add(known)
        else:
            known.title = title or known.title
            known.username = username or known.username
            known.chat_type = chat_type or known.chat_type
            known.invite_link = invite_link or known.invite_link
            known.updated_at = utcnow()
        await session.flush()
        return known


async def get_known_chats() -> list[KnownChat]:
    async with session_scope() as session:
        result = await session.execute(select(KnownChat).order_by(KnownChat.title, KnownChat.chat_id))
        return list(result.scalars().all())


async def get_known_chat(chat_id: str | int) -> KnownChat | None:
    async with session_scope() as session:
        return await session.get(KnownChat, str(chat_id))


async def add_join_request(chat_id: str | int, user_id: int) -> None:
    async with session_scope() as session:
        existing = await session.execute(
            select(ChatJoinRequest).where(
                ChatJoinRequest.chat_id == str(chat_id),
                ChatJoinRequest.user_id == int(user_id),
            )
        )
        if existing.scalar_one_or_none() is None:
            session.add(ChatJoinRequest(chat_id=str(chat_id), user_id=int(user_id)))


async def has_join_request(chat_id: str | int, user_id: int) -> bool:
    async with session_scope() as session:
        result = await session.execute(
            select(ChatJoinRequest.id).where(
                ChatJoinRequest.chat_id == str(chat_id),
                ChatJoinRequest.user_id == int(user_id),
            )
        )
        return result.first() is not None


async def delete_join_request(chat_id: str | int, user_id: int) -> None:
    async with session_scope() as session:
        await session.execute(
            delete(ChatJoinRequest).where(
                ChatJoinRequest.chat_id == str(chat_id),
                ChatJoinRequest.user_id == int(user_id),
            )
        )


async def get_audio_cache(track_key: str) -> AudioCache | None:
    async with session_scope() as session:
        return await session.get(AudioCache, str(track_key))


async def save_audio_cache(
    *,
    track_key: str,
    file_id: str,
    title: str,
    performer: str,
    duration: int,
) -> None:
    async with session_scope() as session:
        cached = await session.get(AudioCache, str(track_key))
        if cached is None:
            session.add(
                AudioCache(
                    track_key=str(track_key),
                    file_id=file_id,
                    title=title or "",
                    performer=performer or "",
                    duration=int(duration or 0),
                )
            )
        else:
            cached.file_id = file_id
            cached.title = title or ""
            cached.performer = performer or ""
            cached.duration = int(duration or 0)


async def delete_audio_cache(track_key: str) -> None:
    async with session_scope() as session:
        cached = await session.get(AudioCache, str(track_key))
        if cached is not None:
            await session.delete(cached)


async def get_media_cache(url_hash: str) -> MediaCache | None:
    async with session_scope() as session:
        return await session.get(MediaCache, str(url_hash))


async def save_media_cache(
    *,
    url_hash: str,
    file_id: str,
    media_type: str,
    title: str | None = None,
) -> None:
    async with session_scope() as session:
        cached = await session.get(MediaCache, str(url_hash))
        if cached is None:
            session.add(
                MediaCache(
                    url_hash=str(url_hash),
                    file_id=file_id,
                    media_type=media_type or "video",
                )
            )
        else:
            cached.file_id = file_id
            cached.media_type = media_type or cached.media_type


async def delete_media_cache(url_hash: str) -> None:
    async with session_scope() as session:
        cached = await session.get(MediaCache, str(url_hash))
        if cached is not None:
            await session.delete(cached)


async def create_session(
    *,
    user_id: int,
    kind: str,
    data: dict[str, Any],
    sid: str | None = None,
) -> str:
    session_id = sid or secrets.token_hex(8)
    async with session_scope() as session:
        for _attempt in range(5):
            existing = await session.get(SessionData, session_id)
            if existing is None:
                break
            session_id = secrets.token_hex(8)
        else:
            raise RuntimeError("Could not allocate a unique session id.")
        session.add(SessionData(sid=session_id, user_id=int(user_id), kind=kind, data=data))
    return session_id


async def get_session(session_id: str, kind: str | None = None) -> SessionData | None:
    async with session_scope() as session:
        data = await session.get(SessionData, session_id)
        if data is None:
            return None
        if kind is not None and data.kind != kind:
            return None
        return data


async def update_session_data(session_id: str, data: dict[str, Any]) -> None:
    async with session_scope() as session:
        stored = await session.get(SessionData, session_id)
        if stored is not None:
            stored.data = data


async def delete_session(session_id: str) -> None:
    async with session_scope() as session:
        stored = await session.get(SessionData, session_id)
        if stored is not None:
            await session.delete(stored)


async def cleanup_sessions() -> None:
    cutoff = utcnow() - timedelta(hours=SESSION_TTL_HOURS)
    async with session_scope() as session:
        await session.execute(delete(SessionData).where(SessionData.created_at < cutoff))


async def dump_all_tables() -> dict[str, list[dict[str, Any]]]:
    dump: dict[str, list[dict[str, Any]]] = {}
    async with session_scope() as session:
        for table in Base.metadata.sorted_tables:
            result = await session.execute(select(table))
            rows: list[dict[str, Any]] = []
            for row in result.mappings():
                item: dict[str, Any] = {}
                for key, value in row.items():
                    if isinstance(value, datetime):
                        item[key] = value.isoformat()
                    else:
                        item[key] = value
                rows.append(item)
            dump[table.name] = rows
    return dump
