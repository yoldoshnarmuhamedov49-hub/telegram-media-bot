from __future__ import annotations

import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from aiogram.types import User as TelegramUser
from sqlalchemy import delete, event, func, select
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from bot.config import load_config
from bot.constants import SESSION_TTL_HOURS, STAT_DOWNLOADS
from bot.models import (
    AudioCache,
    Base,
    MediaCache,
    SessionData,
    Setting,
    SubscriptionChannel,
    User,
)
from bot.utils import utcnow

_config = load_config()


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

_engine_kwargs: dict[str, Any] = {"pool_pre_ping": True}
if IS_SQLITE:
    _engine_kwargs["connect_args"] = {"timeout": 30}

engine = create_async_engine(DATABASE_URL, **_engine_kwargs)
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


async def init_db() -> None:
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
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


async def upsert_user(tg_user: TelegramUser) -> None:
    now = utcnow()
    async with session_scope() as session:
        user = await session.get(User, tg_user.id)
        if user is None:
            session.add(
                User(
                    id=tg_user.id,
                    username=tg_user.username,
                    first_name=tg_user.first_name,
                    last_name=tg_user.last_name,
                    is_active=True,
                    joined_at=now,
                    last_seen_at=now,
                )
            )
        else:
            user.username = tg_user.username
            user.first_name = tg_user.first_name
            user.last_name = tg_user.last_name
            user.is_active = True
            user.last_seen_at = now


async def mark_user_inactive(user_id: int) -> None:
    async with session_scope() as session:
        user = await session.get(User, user_id)
        if user is not None:
            user.is_active = False


async def get_user_ids(active_only: bool = False) -> list[int]:
    async with session_scope() as session:
        query = select(User.id)
        if active_only:
            query = query.where(User.is_active.is_(True))
        result = await session.execute(query.order_by(User.id))
        return [row[0] for row in result.all()]


async def get_user_rows() -> list[dict[str, Any]]:
    async with session_scope() as session:
        result = await session.execute(select(User).order_by(User.id))
        users = result.scalars().all()
        return [
            {
                "id": user.id,
                "username": user.username or "",
                "first_name": user.first_name or "",
                "last_name": user.last_name or "",
                "is_active": user.is_active,
                "joined_at": user.joined_at.isoformat() if user.joined_at else "",
                "last_seen_at": user.last_seen_at.isoformat() if user.last_seen_at else "",
            }
            for user in users
        ]


async def _get_setting(session: AsyncSession, key: str, default: str | None = None) -> str | None:
    setting = await session.get(Setting, key)
    return setting.value if setting is not None else default


async def get_setting(key: str, default: str | None = None) -> str | None:
    async with session_scope() as session:
        return await _get_setting(session, key, default)


async def set_setting(key: str, value: str) -> None:
    async with session_scope() as session:
        setting = await session.get(Setting, key)
        if setting is None:
            session.add(Setting(key=key, value=value))
        else:
            setting.value = value


async def delete_setting(key: str) -> None:
    async with session_scope() as session:
        setting = await session.get(Setting, key)
        if setting is not None:
            await session.delete(setting)


async def increment_stat(key: str, amount: int = 1) -> None:
    async with session_scope() as session:
        setting = await session.get(Setting, key)
        if setting is None:
            session.add(Setting(key=key, value=str(amount)))
        else:
            try:
                current = int(setting.value or "0")
            except ValueError:
                current = 0
            setting.value = str(current + amount)


async def get_stats() -> dict[str, int]:
    now = utcnow()
    async with session_scope() as session:
        total = (await session.execute(select(func.count()).select_from(User))).scalar_one()
        active = (
            await session.execute(
                select(func.count()).select_from(User).where(User.is_active.is_(True))
            )
        ).scalar_one()
        blocked = (
            await session.execute(
                select(func.count()).select_from(User).where(User.is_active.is_(False))
            )
        ).scalar_one()
        joined_24h = (
            await session.execute(
                select(func.count())
                .select_from(User)
                .where(User.joined_at >= now - timedelta(hours=24))
            )
        ).scalar_one()
        joined_7d = (
            await session.execute(
                select(func.count())
                .select_from(User)
                .where(User.joined_at >= now - timedelta(days=7))
            )
        ).scalar_one()
        cached_tracks = (
            await session.execute(select(func.count()).select_from(AudioCache))
        ).scalar_one()
        downloads_raw = await _get_setting(session, STAT_DOWNLOADS, "0")
        try:
            downloads = int(downloads_raw or "0")
        except ValueError:
            downloads = 0
        return {
            "total_users": int(total),
            "active_users": int(active),
            "blocked_users": int(blocked),
            "joined_24h": int(joined_24h),
            "joined_7d": int(joined_7d),
            "downloads": downloads,
            "cached_tracks": int(cached_tracks),
        }


async def get_channels() -> list[SubscriptionChannel]:
    async with session_scope() as session:
        result = await session.execute(select(SubscriptionChannel).order_by(SubscriptionChannel.id))
        return list(result.scalars().all())


async def get_channel(channel_id: int) -> SubscriptionChannel | None:
    async with session_scope() as session:
        return await session.get(SubscriptionChannel, channel_id)


async def add_channel(
    *,
    kind: str,
    title: str,
    invite_link: str,
    chat_id: str | None = None,
    username: str | None = None,
    check_enabled: bool = True,
) -> SubscriptionChannel:
    async with session_scope() as session:
        channel = SubscriptionChannel(
            kind=kind,
            title=title,
            invite_link=invite_link,
            chat_id=chat_id,
            username=username,
            check_enabled=check_enabled,
        )
        session.add(channel)
        await session.flush()
        return channel


async def delete_channel(channel_id: int) -> bool:
    async with session_scope() as session:
        channel = await session.get(SubscriptionChannel, channel_id)
        if channel is None:
            return False
        await session.delete(channel)
        return True


async def get_audio_cache(track_id: str) -> AudioCache | None:
    async with session_scope() as session:
        result = await session.execute(select(AudioCache).where(AudioCache.track_id == track_id))
        return result.scalar_one_or_none()


async def delete_audio_cache(track_id: str) -> None:
    async with session_scope() as session:
        result = await session.execute(select(AudioCache).where(AudioCache.track_id == track_id))
        cached = result.scalar_one_or_none()
        if cached is not None:
            await session.delete(cached)


async def save_audio_cache(
    *,
    track_id: str,
    file_id: str,
    title: str | None,
    performer: str | None,
    duration: int | None,
) -> None:
    async with session_scope() as session:
        result = await session.execute(select(AudioCache).where(AudioCache.track_id == track_id))
        cached = result.scalar_one_or_none()
        if cached is None:
            session.add(
                AudioCache(
                    track_id=track_id,
                    file_id=file_id,
                    title=title,
                    performer=performer,
                    duration=duration,
                )
            )
        else:
            cached.file_id = file_id
            cached.title = title
            cached.performer = performer
            cached.duration = duration


async def get_media_cache(cache_key: str) -> MediaCache | None:
    async with session_scope() as session:
        result = await session.execute(select(MediaCache).where(MediaCache.cache_key == cache_key))
        return result.scalar_one_or_none()


async def delete_media_cache(cache_key: str) -> None:
    async with session_scope() as session:
        result = await session.execute(select(MediaCache).where(MediaCache.cache_key == cache_key))
        cached = result.scalar_one_or_none()
        if cached is not None:
            await session.delete(cached)


async def save_media_cache(
    *,
    cache_key: str,
    file_id: str,
    media_type: str,
    title: str | None = None,
) -> None:
    async with session_scope() as session:
        result = await session.execute(select(MediaCache).where(MediaCache.cache_key == cache_key))
        cached = result.scalar_one_or_none()
        if cached is None:
            session.add(
                MediaCache(
                    cache_key=cache_key,
                    file_id=file_id,
                    media_type=media_type,
                    title=title,
                )
            )
        else:
            cached.file_id = file_id
            cached.media_type = media_type
            cached.title = title


async def create_session(
    *,
    user_id: int,
    kind: str,
    data: dict[str, Any],
    sid: str | None = None,
) -> str:
    session_id = sid or secrets.token_hex(8)
    async with session_scope() as session:
        for _ in range(5):
            existing = await session.get(SessionData, session_id)
            if existing is None:
                break
            session_id = secrets.token_hex(8)
        else:
            raise RuntimeError("Could not allocate a unique session id.")
        session.add(
            SessionData(
                sid=session_id,
                user_id=user_id,
                kind=kind,
                data=data,
            )
        )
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
