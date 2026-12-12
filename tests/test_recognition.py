from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from bot.services import audio_recognition


class TestRecognition(unittest.IsolatedAsyncioTestCase):
    async def test_mocked_recognition_returns_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "sample.wav"
            source.write_bytes(b"fake audio")
            with patch.object(
                audio_recognition.shazam_service,
                "recognize_file",
                new=AsyncMock(return_value={"title": "Song", "artist": "Artist"}),
            ):
                result = await audio_recognition.recognize_audio_file(source, directory)
        self.assertEqual(result, {"title": "Song", "artist": "Artist"})

    def test_provider_name_without_acr_credentials(self) -> None:
        env = {"ACR_HOST": "", "ACR_ACCESS_KEY": "", "ACR_ACCESS_SECRET": ""}
        with patch.dict(os.environ, env, clear=False):
            self.assertEqual(audio_recognition.recognition_provider_name(), "Shazamio")
            self.assertFalse(audio_recognition.acrcloud_configured())


if __name__ == "__main__":
    unittest.main()
