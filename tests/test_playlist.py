from __future__ import annotations

import unittest
from unittest.mock import AsyncMock, patch

from sqlalchemy import delete

from bot.database import (
    close_db,
    get_playlist_tracks,
    init_db,
    remove_playlist_track,
    session_scope,
    shuffle_playlist,
)
from bot.models import Playlist, PlaylistTrack
from bot.services import playlist_engine
from bot.services.ai_engine import parse_intent_heuristic

USER_ID = 999000888


async def cleanup() -> None:
    async with session_scope() as session:
        playlists = await session.execute(delete(Playlist).where(Playlist.user_id == USER_ID))
        _ = playlists
        await session.execute(delete(PlaylistTrack).where(PlaylistTrack.playlist_id.notin_([-1])))


async def cleanup_user_playlists() -> None:
    async with session_scope() as session:
        from sqlalchemy import select

        rows = (
            await session.execute(select(Playlist.id).where(Playlist.user_id == USER_ID))
        ).scalars().all()
        for playlist_id in rows:
            await session.execute(delete(PlaylistTrack).where(PlaylistTrack.playlist_id == int(playlist_id)))
        await session.execute(delete(Playlist).where(Playlist.user_id == USER_ID))


class TestPlaylist(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        await init_db()
        await cleanup_user_playlists()

    async def asyncTearDown(self) -> None:
        await cleanup_user_playlists()
        await close_db()

    async def test_create_remove_shuffle_playlist(self) -> None:
        fake = [
            {
                "id": f"t{i}",
                "title": f"Song {i}",
                "performer": "Artist",
                "artist": "Artist",
                "duration": 120 + i,
                "url": "https://example.com/a.mp3",
                "webpage_url": "https://example.com/a.mp3",
                "direct_url": "https://example.com/a.mp3",
                "thumbnail": None,
                "source": "hitmotop",
            }
            for i in range(5)
        ]
        intent = parse_intent_heuristic("10 ta romantik playlist yarat")
        intent.count = 5
        with patch.object(
            playlist_engine, "search_for_playlist", new=AsyncMock(return_value=fake)
        ):
            playlist, tracks, _parsed = await playlist_engine.create_ai_playlist(
                "romantik playlist",
                user_id=USER_ID,
                intent=intent,
            )
        self.assertEqual(len(tracks), 5)
        self.assertTrue(await shuffle_playlist(int(playlist.id)))
        shuffled = await get_playlist_tracks(int(playlist.id))
        self.assertEqual([int(track.position) for track in shuffled], [1, 2, 3, 4, 5])
        self.assertTrue(await remove_playlist_track(int(playlist.id), 1))
        remaining = await get_playlist_tracks(int(playlist.id))
        self.assertEqual(len(remaining), 4)
        self.assertEqual([int(track.position) for track in remaining], [1, 2, 3, 4])


if __name__ == "__main__":
    unittest.main()
