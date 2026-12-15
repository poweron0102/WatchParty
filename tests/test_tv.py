"""/tv: a display that follows the room without ever being a room user."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
os.chdir(ROOT)

from fastapi.testclient import TestClient  # noqa: E402
import http_routes  # noqa: E402,F401
import socket_events  # noqa: E402
from server_setup import app  # noqa: E402
from state import create_server_state, server_state  # noqa: E402

NODE = shutil.which("node")
VIDEO = {"source_id": "local", "media_id": "a.mp4"}


class TvPageTests(unittest.TestCase):
    def test_page_is_served_without_login(self):
        with TestClient(app) as client:
            response = client.get("/tv")
        self.assertEqual(response.status_code, 200)
        self.assertIn('src="tv.js"', response.text)


class JoinDisplayTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        server_state.clear()
        server_state.update(create_server_state())
        patcher = patch.object(socket_events.sio, "emit", new=AsyncMock())
        self.emit = patcher.start()
        self.addCleanup(patcher.stop)

    async def test_display_gets_the_room_state_but_is_not_a_user_or_host(self):
        server_state.update(current_video=VIDEO, current_time=42, is_paused=False)
        await socket_events.join_display("tv")
        self.emit.assert_awaited_once_with("sync_state", {
            "video": VIDEO, "time": 42, "paused": False, "session_id": None}, to="tv")
        self.assertEqual(server_state["users"], {})
        self.assertIsNone(server_state["host_sid"])

        await socket_events.join_room("person", {"name": "Ana"})
        self.assertEqual(server_state["host_sid"], "person")
        await socket_events.disconnect("person")
        self.assertIsNone(server_state["host_sid"], "the TV must not inherit the room")

    async def test_display_is_told_about_a_screen_share(self):
        server_state.update(is_screen_sharing=True, screen_share_session_id="s1")
        await socket_events.join_display("tv")
        self.emit.assert_awaited_once_with("sync_event", {
            "type": "set_video", "video": "screen-share", "session_id": "s1"}, to="tv")


@unittest.skipUnless(NODE, "Node unavailable")
class TvMenuTests(unittest.TestCase):
    def test_groups_reflect_tracks_and_apply_choices(self):
        case = """
            import assert from 'node:assert/strict';
            import { buildGroups } from './tv-menu.mjs';
            const calls = [];
            const pt = {language: 'pt-BR', active: true}, ja = {language: 'ja', label: 'Original'};
            const sub = {language: 'pt-BR', originalTextId: 's1'};
            const player = {
                subtitles: {metadata: track => track.originalTextId === 's1' ? {label: 'Completa'} : null},
                engine: {
                    getAudioTracks: () => [pt, ja], getTextTracks: () => [sub],
                    getVariantTracks: () => [{height: 720}, {height: 1080}, {height: 1080}],
                    selectAudioTrack: track => calls.push(track), selectTextTrack: track => calls.push(track),
                    configure: value => calls.push(value.preferredAudio[0].language),
                },
            };
            const groups = buildGroups(player, 720, height => calls.push(height));
            assert.deepEqual(groups.map(g => g.title), ['Áudio', 'Legendas', 'Qualidade']);
            assert.deepEqual(groups[1].options.map(o => [o.label, o.active]), [['Desligada', true], ['Completa', undefined]]);
            assert.deepEqual(groups[2].options.map(o => [o.label, o.active]), [['Automática', false], ['Até 720p', true]]);
            groups[0].options[1].select(); groups[1].options[0].select(); groups[2].options[0].select();
            assert.deepEqual(calls, [ja, 'ja', null, null]);
            player.engine.getAudioTracks = () => [pt];
            player.engine.getTextTracks = () => [];
            player.engine.getVariantTracks = () => [{height: 720}];
            assert.deepEqual(buildGroups(player, null, () => {}), [], 'nothing to choose, nothing listed');
        """
        with tempfile.TemporaryDirectory() as directory:
            shutil.copy(ROOT / "files/modules/tv-menu.js", Path(directory) / "tv-menu.mjs")
            (Path(directory) / "case.mjs").write_text(case, encoding="utf-8")
            result = subprocess.run([NODE, str(Path(directory) / "case.mjs")], capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
