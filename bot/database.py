import datetime
from contextlib import asynccontextmanager
from typing import AsyncIterator

from sqlalchemy import Boolean, DateTime, Integer, String, func, select
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from bot import config


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    telegram_id: Mapped[int] = mapped_column(Integer, unique=True, nullable=False, index=True)
    username: Mapped[str | None] = mapped_column(String(64), nullable=True)
    first_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=func.now(), nullable=False)

    def __repr__(self) -> str:
        return "User(telegram_id=%s)" % str(self.telegram_id)


class AudioCache(Base):
    __tablename__ = "audio_cache"

    track_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    file_id: Mapped[str] = mapped_column(String(255), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    performer: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    duration: Mapped[int] = mapped_column(Integer, nullable=True)
    thumbnail: Mapped[str] = mapped_column(String(255), nullable=True, default="")
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=func.now())


class Channel(Base):
    __tablename__ = "channels"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    chat_id: Mapped[int] = mapped_column(Integer, unique=True, nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    username: Mapped[str | None] = mapped_column(String(64), nullable=True)
    invite_link: Mapped[str | None] = mapped_column(String(255), nullable=True)
    type: Mapped[str] = mapped_column(String(20), nullable=False, default="telegram")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=func.now())


class BotSettings(Base):
    __tablename__ = "bot_settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(String(1024), nullable=False, default="")


class Stats(Base):
    __tablename__ = "stats"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    total_users: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    active_users: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    downloads: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


engine: AsyncEngine = create_async_engine(config.DATABASE_URL, echo=False, future=True)
AsyncSessionLocal = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False, autoflush=False)


async def init_db() -> None:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)


async def close_db() -> None:
    await engine.dispose()


@asynccontextmanager
async def get_db() -> AsyncIterator[AsyncSession]:
    async with AsyncSessionLocal() as session:
        yield session


async def get_user(session: AsyncSession, telegram_id: int):
    result = await session.execute(select(User).where(User.telegram_id == telegram_id))
    return result.scalar_one_or_none()


async def upsert_user(session: AsyncSession, telegram_id: int, username, first_name) -> User:
    user = await get_user(session, telegram_id)
    if user is None:
        user = User(telegram_id=telegram_id, username=username, first_name=first_name, is_active=True)
        session.add(user)
        await session.flush()
    else:
        user.username = username or user.username
        user.first_name = first_name or user.first_name
    return user


async def get_cache_entry(session: AsyncSession, track_id: str):
    return await session.get(AudioCache, track_id)


async def save_cache_entry(session: AsyncSession, track_id: str, file_id: str, title: str, performer: str, duration, thumbnail: str) -> None:
    entry = await session.get(AudioCache, track_id)
    if entry is None:
        entry = AudioCache(
            track_id=track_id,
            file_id=file_id,
            title=title,
            performer=performer,
            duration=duration,
            thumbnail=thumbnail,
        )
        session.add(entry)
    else:
        entry.file_id = file_id
        entry.title = title
        entry.performer = performer
        entry.duration = duration
        entry.thumbnail = thumbnail
    await session.flush()


async def delete_cache_entry(session: AsyncSession, track_id: str) -> None:
    entry = await session.get(AudioCache, track_id)
    if entry is not None:
        await session.delete(entry)


async def get_all_channels(session: AsyncSession):
    result = await session.execute(select(Channel).where(Channel.is_active == True).order_by(Channel.id))
    return list(result.scalars().all())


async def add_channel(session: AsyncSession, chat_id: int, title: str, username, invite_link: str, type: str) -> Channel:
    channel = Channel(chat_id=chat_id, title=title, username=username, invite_link=invite_link, type=type, is_active=True)
    session.add(channel)
    await session.flush()
    return channel


async def delete_channel(session: AsyncSession, chat_id: int) -> None:
    channel = await session.get(Channel, chat_id)
    if channel is not None:
        await session.delete(channel)


async def get_setting(session: AsyncSession, key: str, default: str = "") -> str:
    result = await session.execute(select(BotSettings).where(BotSettings.key == key))
    row = result.scalar_one_or_none()
    return row.value if row is not None else default


async def set_setting(session: AsyncSession, key: str, value: str) -> None:
    row = await session.get(BotSettings, key)
    if row is None:
        row = BotSettings(key=key, value=value)
        session.add(row)
    else:
        row.value = value
    await session.flush()


async def get_stats() -> dict:
    async with AsyncSessionLocal() as session:
        stats_row = await session.get(Stats, 1)
        total_users = (await session.execute(select(func.count()).select_from(User))).scalar() or 0
        active_users = (await session.execute(select(func.count()).select_from(User).where(User.is_active == True))).scalar() or 0
        downloads = stats_row.downloads if stats_row is not None else 0
        cache_count = (await session.execute(select(func.count()).select_from(AudioCache))).scalar() or 0
    return {
        "total_users": total_users,
        "active_users": active_users,
        "blocked_users": total_users - active_users,
        "downloads": downloads,
        "cached_tracks": cache_count,
    }


async def record_download() -> None:
    async with AsyncSessionLocal() as session:
        stats_row = await session.get(Stats, 1)
        if stats_row is None:
            stats_row = Stats(id=1, total_users=0, active_users=0, downloads=0)
            session.add(stats_row)
        stats_row.downloads = (stats_row.downloads or 0) + 1
        await session.flush()
