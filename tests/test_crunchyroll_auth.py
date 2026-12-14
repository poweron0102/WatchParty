import asyncio
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SRC_DIR = os.path.join(ROOT, "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from media_sources.errors import SourceUnavailable  # noqa: E402
from media_sources.plugins.crunchyroll.api import CrunchyrollApi, _cookie_value, _token_value  # noqa: E402
from media_sources.plugins.crunchyroll.backend import create_source  # noqa: E402
from media_sources.plugins.crunchyroll.browser_login import (  # noqa: E402
    CapturedSession,
    _extract_crunchyroll_cookies,
    _is_authenticated_crunchyroll_page,
    detect_browser,
)
from media_sources.plugins.crunchyroll.source import ManagedCrunchyrollSource  # noqa: E402
from media_sources.plugins.crunchyroll.worker_client import CrunchyrollWorkerClient  # noqa: E402


class CrunchyrollApiAuthTests(unittest.IsolatedAsyncioTestCase):
    async def test_auth_failure_never_calls_input_and_detects_cloudflare(self):
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                403,
                headers={"cf-mitigated": "challenge", "server": "cloudflare"},
                text="<html><title>Just a moment...</title></html>",
            )

        api = CrunchyrollApi("etp_rt=secret-cookie-123", "pt-BR", transport=httpx.MockTransport(handler))
        try:
            with patch("builtins.input", side_effect=AssertionError("input() must never be called")):
                with self.assertRaises(SourceUnavailable):
                    await api.ensure_token()
            status = api.status()
            self.assertEqual(status["state"], "cloudflare_blocked")
            self.assertEqual(status["last_status"], 403)
            self.assertTrue(status["has_cookie"])
            self.assertFalse(status["has_access_token"])
            self.assertNotIn("secret-cookie-123", json.dumps(status))
        finally:
            await api.close()

    async def test_auth_401_marks_session_expired(self):
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(401, json={"error": "invalid_grant"})

        api = CrunchyrollApi("expired-cookie", "pt-BR", transport=httpx.MockTransport(handler))
        try:
            with self.assertRaises(SourceUnavailable):
                await api.ensure_token()
            self.assertEqual(api.status()["state"], "expired")
            self.assertEqual(api.status()["last_status"], 401)
        finally:
            await api.close()

    async def test_auth_success_rotates_cookie_and_never_leaks_secrets(self):
        rotated = []

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/auth/v1/token":
                return httpx.Response(
                    200,
                    headers={"set-cookie": "etp_rt=rotated-cookie-456; Path=/; HttpOnly"},
                    json={"access_token": "jwt-token-xyz", "expires_in": 300},
                )
            self.assertEqual(request.headers.get("authorization"), "Bearer jwt-token-xyz")
            return httpx.Response(200, json={"data": [{"id": "G1", "title": "Anime"}]})

        api = CrunchyrollApi(
            "initial-cookie-123",
            "pt-BR",
            transport=httpx.MockTransport(handler),
            on_cookie_rotated=rotated.append,
        )
        try:
            payload = await api.get("/content/v2/discover/browse")
            self.assertEqual(payload["data"][0]["title"], "Anime")
            self.assertEqual(rotated, ["rotated-cookie-456"])
            status = api.status()
            self.assertEqual(status["state"], "authenticated")
            self.assertTrue(status["has_access_token"])
            self.assertGreater(status["expires_in"], 0)
            serialized = json.dumps(status)
            self.assertNotIn("jwt-token-xyz", serialized)
            self.assertNotIn("rotated-cookie-456", serialized)
            self.assertNotIn("initial-cookie-123", serialized)
        finally:
            await api.close()

    async def test_unconfigured_and_manual_access_token_flow(self):
        def handler(request: httpx.Request) -> httpx.Response:
            self.assertEqual(request.headers.get("authorization"), "Bearer manual-jwt-999")
            return httpx.Response(200, json={"data": []})

        api = CrunchyrollApi("", "pt-BR", transport=httpx.MockTransport(handler))
        try:
            self.assertEqual(api.status()["state"], "unconfigured")
            with self.assertRaises(SourceUnavailable):
                await api.ensure_token()

            api.set_credentials(access_token="Bearer manual-jwt-999", expires_in=240)
            self.assertEqual(api.status()["state"], "authenticated")
            self.assertEqual(await api.get("/content/v2/discover/browse"), {"data": []})

            api.clear_session()
            self.assertEqual(api.status()["state"], "unconfigured")
            self.assertFalse(api.status()["has_access_token"])
        finally:
            await api.close()

    def test_cookie_and_token_parsers(self):
        self.assertEqual(_cookie_value("foo=1; etp_rt=abc123; Path=/"), "abc123")
        self.assertEqual(_cookie_value("plain-cookie"), "plain-cookie")
        self.assertEqual(_token_value("Bearer jwt.abc.def"), "jwt.abc.def")
        self.assertEqual(_token_value("access_token=jwt.abc.def; Path=/"), "jwt.abc.def")


class BrowserLoginHelperTests(unittest.TestCase):
    def test_authenticated_page_detection_filters_login_and_cloudflare(self):
        self.assertFalse(_is_authenticated_crunchyroll_page({"type": "page", "url": "https://www.crunchyroll.com/login", "title": "Login"}))
        self.assertFalse(_is_authenticated_crunchyroll_page({"type": "page", "url": "https://www.crunchyroll.com/pt-br/login", "title": "Entrar"}))
        self.assertFalse(_is_authenticated_crunchyroll_page({"type": "page", "url": "https://sso.crunchyroll.com/login", "title": "SSO"}))
        self.assertFalse(_is_authenticated_crunchyroll_page({"type": "page", "url": "https://www.crunchyroll.com/", "title": "Just a moment..."}))
        self.assertTrue(_is_authenticated_crunchyroll_page({"type": "page", "url": "https://www.crunchyroll.com/pt-br/discover", "title": "Crunchyroll"}))
        self.assertTrue(_is_authenticated_crunchyroll_page({"type": "page", "url": "https://www.crunchyroll.com/", "title": "Crunchyroll"}))

    def test_cookie_extraction_scopes_to_crunchyroll_domain(self):
        cookies = [
            {"domain": ".other.com", "name": "etp_rt", "value": "wrong"},
            {"domain": ".crunchyroll.com", "name": "etp_rt", "value": "real-etp"},
            {"domain": ".crunchyroll.com", "name": "cf_clearance", "value": "real-cf"},
            {"domain": "www.crunchyroll.com", "name": "device_id", "value": "dev-1"},
        ]
        found = _extract_crunchyroll_cookies(cookies)
        self.assertEqual(found, {"etp_rt": "real-etp", "cf_clearance": "real-cf", "device_id": "dev-1"})

    def test_detect_browser_reports_headless_and_configured_path(self):
        with patch.dict(os.environ, {"WATCHPARTY_HEADLESS": "1"}):
            candidate, reason = detect_browser()
            self.assertIsNone(candidate)
            self.assertIn("headless", reason.lower())

        with tempfile.NamedTemporaryFile() as fake_browser:
            with patch.dict(os.environ, {"WATCHPARTY_HEADLESS": "0", "DISPLAY": ":0"}):
                candidate, reason = detect_browser(fake_browser.name)
                self.assertIsNotNone(candidate)
                self.assertIsNone(reason)
                self.assertEqual(candidate.path, fake_browser.name)


class WorkerClientUnifiedAuthTests(unittest.IsolatedAsyncioTestCase):
    async def test_worker_client_syncs_and_redacts_tokens(self):
        provider = AsyncMock(return_value={
            "etp_rt": "etp-secret",
            "access_token": "tok-secret",
            "token_expires_at": int(time.time()) + 300,
            "cf_clearance": "cf-secret",
            "user_agent": "Browser/1.0",
        })
        client = CrunchyrollWorkerClient("/nonexistent/worker", "etp-secret", {}, auth_provider=provider)
        await client._fetch_auth()
        redacted = client._safe_diagnostic("failed etp-secret tok-secret cf-secret https://secret.example/a")
        for secret in ("etp-secret", "tok-secret", "cf-secret", "secret.example"):
            self.assertNotIn(secret, redacted)

        # Simulate active process and verify sync_auth sends update_auth
        client._process = type("Proc", (), {"returncode": None})()
        sent = []

        async def fake_command(name, payload):
            sent.append((name, payload))
            return {"event": "completed"}

        client.command = fake_command
        await client.sync_auth({
            "etp_rt": "etp-new",
            "access_token": "tok-new",
            "token_expires_at": int(time.time()) + 200,
            "cf_clearance": "cf-new",
            "user_agent": "Browser/2.0",
        })
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0][0], "update_auth")
        self.assertEqual(sent[0][1]["access_token"], "tok-new")
        self.assertEqual(sent[0][1]["cf_clearance"], "cf-new")


class SourceHostAuthActionsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.persisted = []

        def fake_persist(source_id, key, value):
            self.persisted.append((source_id, key, value))
            return True

        self.source = ManagedCrunchyrollSource(
            "cr",
            Path(self.temp.name),
            "",
            "pt-BR",
            24,
            worker_path=None,
            worker_options={
                "audio_languages": ["pt-BR", "ja-JP"],
                "subtitle_languages": ["pt-BR"],
                "video_quality": "1080p",
                "audio_quality": "192k",
            },
            persist_option=fake_persist,
        )

        def mock_transport(request: httpx.Request) -> httpx.Response:
            cookie = request.headers.get("cookie", "")
            if "good-cookie" in cookie:
                return httpx.Response(200, json={"access_token": "fresh-jwt", "expires_in": 300})
            return httpx.Response(403, headers={"cf-mitigated": "challenge"}, text="Just a moment")

        self.source._api = CrunchyrollApi("", "pt-BR", transport=httpx.MockTransport(mock_transport))
        self.app = FastAPI()

        @self.app.api_route("/host/cr/{action:path}", methods=["GET", "POST", "PUT"])
        async def dispatch(action: str, request: Request):
            return await self.source.handle_host_action(action, request)

        self.client = TestClient(self.app)

    def tearDown(self):
        self.client.close()
        asyncio.run(self.source._api.close())
        self.temp.cleanup()

    def test_backend_allows_empty_or_omitted_etp_rt(self):
        with tempfile.TemporaryDirectory() as other_dir:
            base = {
                "cache_path": other_dir,
                "locale": "pt-BR",
                "audio_languages": ["pt-BR"],
                "subtitle_languages": ["pt-BR"],
                "video_quality": "1080p",
                "audio_quality": "192k",
                "metadata_ttl_hours": 24,
                "worker_idle_seconds": 60,
                "max_segment_downloads": 2,
                "max_playback_sessions": 2,
                "worker_path": "bin/crunchyroll-worker",
                "ffmpeg_path": "ffmpeg",
                "widevine_device_path": "secrets/device.wvd",
            }
            src = create_source("cr-empty", base)
            self.assertEqual(src._api.status()["state"], "unconfigured")

    def test_manual_auth_test_and_clear_actions(self):
        status = self.client.get("/host/cr/auth/status").json()
        self.assertEqual(status["state"], "unconfigured")
        self.assertIn("browser_login", status)

        # Manual cookie that succeeds
        applied = self.client.post("/host/cr/auth/manual", json={"etp_rt": "good-cookie", "persist": True}).json()
        self.assertTrue(applied["ok"])
        self.assertTrue(applied["persisted"])
        self.assertEqual(applied["auth"]["state"], "authenticated")
        self.assertEqual(self.persisted[-1], ("cr", "etp_rt", "good-cookie"))

        # Test connection action
        tested = self.client.post("/host/cr/auth/test").json()
        self.assertTrue(tested["ok"])
        self.assertEqual(tested["auth"]["state"], "authenticated")

        # Manual cookie that hits Cloudflare
        blocked = self.client.post("/host/cr/auth/manual", json={"etp_rt": "blocked-cookie", "persist": False}).json()
        self.assertFalse(blocked["ok"])
        self.assertEqual(blocked["auth"]["state"], "cloudflare_blocked")

        # Browser capture callback updates api and persists
        asyncio.run(self.source._on_browser_captured(
            CapturedSession(etp_rt="good-cookie", access_token="browser-jwt", expires_in=300, cf_clearance="cf-123"),
            persist=True,
        ))
        after_browser = self.client.get("/host/cr/auth/status").json()
        self.assertEqual(after_browser["state"], "authenticated")
        self.assertTrue(after_browser["has_cf_clearance"])
        self.assertEqual(after_browser["auth_method"], "browser")

        # Clear session
        cleared = self.client.post("/host/cr/auth/clear", json={"persist": True}).json()
        self.assertTrue(cleared["cleared"])
        self.assertEqual(cleared["auth"]["state"], "unconfigured")
        self.assertEqual(self.persisted[-1], ("cr", "etp_rt", ""))


class PersistSourceOptionTests(unittest.TestCase):
    def test_persist_source_option_updates_only_target_source(self):
        import config

        with tempfile.TemporaryDirectory() as tmp:
            save_path = Path(tmp) / "save.json"
            initial = {
                "port": 5467,
                "sources": [
                    {"id": "local", "type": "directory", "label": "Local", "options": {"path": "/videos"}},
                    {"id": "cr", "type": "crunchyroll", "label": "CR", "options": {"etp_rt": "old", "locale": "pt-BR"}},
                ],
            }
            save_path.write_text(json.dumps(initial), encoding="utf-8")
            with patch.object(config, "SAVE_FILE", str(save_path)):
                ok = config.persist_source_option("cr", "etp_rt", "new-cookie")
                self.assertTrue(ok)
                saved = json.loads(save_path.read_text(encoding="utf-8"))
                self.assertEqual(saved["port"], 5467)
                self.assertEqual(saved["sources"][0]["options"]["path"], "/videos")
                self.assertEqual(saved["sources"][1]["options"]["etp_rt"], "new-cookie")
                self.assertEqual(saved["sources"][1]["options"]["locale"], "pt-BR")
                self.assertFalse(config.persist_source_option("missing", "etp_rt", "x"))


if __name__ == "__main__":
    unittest.main()
