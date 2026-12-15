"""Exercise the libass overlay against Shaka's text events, with a fake JASSUB."""
import shutil
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
PRELUDE = r"""
import assert from 'node:assert/strict';
import { StyledSubtitles, HIDDEN_CLASS } from './styled.mjs';
class Engine extends EventTarget {
    // Mirrors Shaka 5.2: no visibility API on the player; Off selects null.
    constructor() { super(); this.text = []; }
    getTextTracks() { return this.text; }
    select(index) {
        this.text.forEach((item, position) => { item.active = position === index; });
        this.dispatchEvent(new Event('textchanged'));
    }
}
const created = [];
class FakeJASSUB {
    constructor(options) {
        this.options = options; this.content = options.subContent; this.destroyed = false; created.push(this);
        this.ready = Promise.resolve();
        this.renderer = { setTrack: async content => { this.content = content; } };
    }
    async manualRender(data, repaint) { this.renders = (this.renders || 0) + 1; this.lastRender = data; }
    async destroy() { this.destroyed = true; }
}
const classes = new Set();
const video = Object.assign(new EventTarget(), { paused: true, videoWidth: 1920, videoHeight: 1080, currentTime: 12,
    parentElement: { classList: { add: name => classes.add(name), remove: name => classes.delete(name) } } });
const responses = new Map();
const fetcher = async url => {
    const body = responses.get(url);
    return body === undefined ? { ok: false, status: 503 } : { ok: true, status: 200, text: async () => body };
};
const engine = new Engine();
const metadata = [
    { id: 'pt', styled_subtitles: { 'pt:vtt': '/asset/pt-ass' } },
    { id: 'en', styled_subtitles: { 'en:vtt': '/asset/en-ass' } },
    { id: 'cc', styled_subtitles: {} },
];
engine.text = metadata.map(item => ({ active: false, originalTextId: item.id + ':vtt' }));
const styled = new StyledSubtitles(engine, video, track => metadata.find(item => item.id + ':vtt' === track.originalTextId),
    { load: async () => ({ default: FakeJASSUB }), fetcher });
const settle = () => styled.queue;
const tick = () => new Promise(resolve => setTimeout(resolve, 0));
const original = console.warn; console.warn = () => {};
"""


def run_case(body):
    with tempfile.TemporaryDirectory() as directory:
        folder = Path(directory)
        (folder / "styled.mjs").write_text(
            (ROOT / "files/modules/styled-subtitles.js").read_text(encoding="utf-8"), encoding="utf-8")
        (folder / "case.mjs").write_text(PRELUDE + textwrap.dedent(body), encoding="utf-8")
        result = subprocess.run([NODE, str(folder / "case.mjs")], capture_output=True, text=True, timeout=20)
        if result.returncode:
            raise AssertionError(result.stderr or result.stdout)


@unittest.skipUnless(NODE, "node is required")
class StyledSubtitleTests(unittest.TestCase):
    def test_styled_track_replaces_plain_text_and_switches_in_place(self):
        run_case("""
            responses.set('/asset/pt-ass', 'PT'); responses.set('/asset/en-ass', 'EN');
            engine.select(0); await settle();
            assert.equal(created.length, 1); assert.equal(created[0].content, 'PT');
            assert.equal(created[0].options.video, video); assert.ok(classes.has(HIDDEN_CLASS));
            // Paused: the subtitle is drawn now, not on the next played frame.
            await tick(); assert.equal(created[0].lastRender.mediaTime, 12);
            const before = created[0].renders;
            video.currentTime = 30; video.dispatchEvent(new Event('seeked')); await tick();
            assert.equal(created[0].renders, before + 2); assert.equal(created[0].lastRender.mediaTime, 30);
            engine.select(1); await settle();
            assert.equal(created.length, 1); assert.equal(created[0].content, 'EN');
            engine.select(null); await settle();
            assert.ok(created[0].destroyed); assert.ok(!classes.has(HIDDEN_CLASS));
        """)

    def test_plain_tracks_and_failures_keep_shaka_text(self):
        run_case("""
            engine.select(2); await settle();
            assert.equal(created.length, 0); assert.ok(!classes.has(HIDDEN_CLASS));
            engine.select(0); await settle();
            assert.equal(created.length, 0); assert.ok(!classes.has(HIDDEN_CLASS));
            // The failing track is not fetched again on unrelated events.
            responses.set('/asset/pt-ass', 'PT');
            engine.dispatchEvent(new Event('trackschanged')); await settle();
            assert.equal(created.length, 0);
        """)

    def test_superseded_fetch_renders_only_the_latest_track(self):
        run_case("""
            responses.set('/asset/pt-ass', 'PT'); responses.set('/asset/en-ass', 'EN');
            engine.select(0); engine.select(1); await settle(); await settle();
            assert.equal(created.length, 1); assert.equal(created[0].content, 'EN');
            await styled.unload();
            assert.ok(created[0].destroyed); assert.ok(!classes.has(HIDDEN_CLASS));
        """)


if __name__ == "__main__": unittest.main()
