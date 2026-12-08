from __future__ import annotations

import asyncio
import os
import subprocess
import sys
from pathlib import Path

import aiohttp

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from bot.config import load_config

API = "https://api.render.com/v1"
SERVICE_NAME = "melody-music-station-bot"
REGION = os.getenv("RENDER_REGION", "frankfurt").strip() or "frankfurt"


def _git_remote() -> str:
    try:
        output = subprocess.run(
            ["git", "remote", "get-url", "origin"],
            cwd=ROOT,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=20,
            check=True,
        ).stdout.strip()
    except Exception as exc:
        raise RuntimeError("Git remote 'origin' topilmadi. Avval GitHub'ga push qiling.") from exc
    if output.startswith("git@github.com:"):
        output = "https://github.com/" + output[len("git@github.com:") :]
    output = output.removesuffix(".git")
    return output


async def _request(
    session: aiohttp.ClientSession,
    method: str,
    path: str,
    *,
    json_body: dict | None = None,
) -> tuple[int, object]:
    async with session.request(method, f"{API}{path}", json=json_body) as response:
        text = await response.text()
        try:
            payload = await response.json(content_type=None)
        except Exception:
            payload = text
        return response.status, payload


async def main() -> int:
    config = load_config()
    api_key = (os.getenv("RENDER_API_KEY") or "").strip()
    if not api_key:
        print("RENDER_API_KEY topilmadi.")
        print("Render Dashboard -> Account Settings -> API Keys orqali kalit yarating va qayta yuboring.")
        return 2
    repo = _git_remote()
    branch = os.getenv("RENDER_BRANCH", "master").strip() or "master"
    headers = {"Authorization": f"Bearer {api_key}", "Accept": "application/json"}
    timeout = aiohttp.ClientTimeout(total=60)

    async with aiohttp.ClientSession(headers=headers, timeout=timeout) as session:
        status, payload = await _request(session, "GET", "/owners?limit=20")
        if status != 200:
            print(f"Render owners so'rovi xato: HTTP {status}: {payload}")
            return 1
        owners = payload if isinstance(payload, list) else []
        owner_id = (os.getenv("RENDER_OWNER_ID") or "").strip()
        if not owner_id:
            if not owners:
                print("Render workspace topilmadi.")
                return 1
            first = owners[0]
            owner = first.get("owner", first) if isinstance(first, dict) else first
            owner_id = str(owner.get("id") or "")
            print(f"Workspace: {owner.get('name') or owner_id}")
        if not owner_id:
            print("ownerId aniqlanmadi.")
            return 1

        status, payload = await _request(
            session,
            "GET",
            f"/services?name={SERVICE_NAME}&limit=20",
        )
        if status == 200 and isinstance(payload, list):
            for item in payload:
                service = item.get("service", item) if isinstance(item, dict) else {}
                if service.get("name") == SERVICE_NAME:
                    service_id = service.get("id")
                    url = (service.get("serviceDetails") or {}).get("url") or ""
                    print(f"Service allaqachon mavjud: {service_id} {url}")
                    print("Yangi deploy uchun GitHub'ga push qilish kifoya.")
                    return 0

        body = {
            "type": "web_service",
            "name": SERVICE_NAME,
            "ownerId": owner_id,
            "repo": repo,
            "branch": branch,
            "autoDeployTrigger": "commit",
            "envVars": [
                {"key": "BOT_TOKEN", "value": config.bot_token},
                {"key": "ADMIN_ID", "value": str(config.admin_id)},
                {
                    "key": "DATABASE_URL",
                    "value": "sqlite+aiosqlite:///./data/bot.db",
                },
                {"key": "PORT", "value": "10000"},
            ],
            "serviceDetails": {
                "env": "docker",
                "runtime": "docker",
                "envSpecificDetails": {
                    "dockerfilePath": "./Dockerfile",
                    "dockerContext": ".",
                },
                "plan": "free",
                "region": REGION,
                "healthCheckPath": "/health",
            },
        }
        status, payload = await _request(session, "POST", "/services", json_body=body)
        if status not in (200, 201):
            print(f"Render service yaratish xato: HTTP {status}: {payload}")
            return 1
        service = payload.get("service", payload) if isinstance(payload, dict) else {}
        service_id = service.get("id")
        url = (service.get("serviceDetails") or {}).get("url") or ""
        print(f"Service yaratildi: {service_id}")
        if url:
            print(f"URL: {url}")
        print(f"Dashboard: https://dashboard.render.com/web/{service_id}")
        print("Birinchi deploy avtomatik boshlandi.")
        return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
