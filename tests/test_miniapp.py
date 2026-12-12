from __future__ import annotations

import hashlib
import hmac
import json
import time
import unittest
import urllib.parse

from aiogram import Bot, Dispatcher
from aiogram.client.session.aiohttp import AiohttpSession
from aiohttp.test_utils import TestClient, TestServer

from bot.config import load_config
from bot.miniapp_api import validate_init_data
from bot.web import create_web_app


def make_init_data(user_id: int, bot_token: str) -> str:
    values = {
        "auth_date": str(int(time.time())),
        "query_id": "test-query",
        "user": json.dumps(
            {"id": user_id, "first_name": "Test", "username": "testuser"},
            separators=(",", ":"),
        ),
    }
    check_items: list[str] = []
    for key in sorted(values):
        check_items.append(f"{key}={values[key]}")
    data_check_string = "\n".join(check_items)
    secret = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
    values["hash"] = hmac.new(secret, data_check_string.encode("utf-8"), hashlib.sha256).hexdigest()
    return urllib.parse.urlencode(values)


class TestMiniAppAuth(unittest.TestCase):
    def test_valid_init_data(self) -> None:
        token = "123456:test-token"
        init_data = make_init_data(999000777, token)
        user = validate_init_data(init_data, token)
        self.assertIsNotNone(user)
        assert user is not None
        self.assertEqual(user["id"], 999000777)

    def test_tampered_init_data_rejected(self) -> None:
        token = "123456:test-token"
        init_data = make_init_data(999000777, token).replace("999000777", "999000778")
        self.assertIsNone(validate_init_data(init_data, token))


class TestMiniAppRoutes(unittest.IsolatedAsyncioTestCase):
    async def test_app_page_and_ai_status_auth(self) -> None:
        config = load_config()
        bot = Bot(token=config.bot_token, session=AiohttpSession())
        app = create_web_app(
            bot=bot,
            dp=Dispatcher(),
            config=config,
            webhook_enabled=False,
            background_tasks=set(),
        )
        try:
            async with TestClient(TestServer(app)) as client:
                page = await client.get("/app")
                self.assertEqual(page.status, 200)
                html = await page.text()
                self.assertIn("Melody Music Station", html)
                self.assertIn('id="queueList"', html)
                self.assertIn("Oddiy chat", html)
                self.assertIn("Musiqa chat", html)
                self.assertIn("AI chat", html)
                self.assertIn("Karta", html)
                self.assertIn('id="snow"', html)
                self.assertIn("Yangi yil", html)
                self.assertIn('id="setAutoplay"', html)
                self.assertIn('id="setVolume"', html)
                self.assertIn('id="setSnow"', html)
                self.assertIn("Sozlamalar", html)

                unauthorized = await client.get("/api/ai-status")
                self.assertEqual(unauthorized.status, 401)

                init_data = make_init_data(999000777, config.bot_token)
                status = await client.get(
                    "/api/ai-status",
                    headers={"X-Init-Data": init_data},
                )
                self.assertEqual(status.status, 200)
                payload = await status.json()
                self.assertTrue(payload["ok"])
                self.assertIn("price", payload)
                self.assertIn("is_admin", payload)

                chat_no_auth = await client.post("/api/chat", json={"mode": "simple", "text": "salom"})
                self.assertEqual(chat_no_auth.status, 200)

                ai_no_auth = await client.post("/api/chat", json={"mode": "ai", "text": "salom"})
                self.assertEqual(ai_no_auth.status, 401)

                chat = await client.post(
                    "/api/chat",
                    json={"mode": "simple", "text": "salom"},
                    headers={"X-Init-Data": init_data},
                )
                self.assertEqual(chat.status, 200)
                chat_payload = await chat.json()
                self.assertTrue(chat_payload["ok"])
                self.assertIn("Salom", chat_payload["reply"])
        finally:
            await bot.session.close()


if __name__ == "__main__":
    unittest.main()
