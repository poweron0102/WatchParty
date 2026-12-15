import asyncio
import logging
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SRC_DIR = os.path.join(ROOT, "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from media_sources.errors import UpstreamUnavailable  # noqa: E402
from media_sources.plugins.crunchyroll.jobs import QUEUED_MESSAGE, TransientJobs  # noqa: E402
from media_sources.plugins.crunchyroll.source import ManagedCrunchyrollSource  # noqa: E402
from media_sources.plugins.crunchyroll.worker_client import _stderr_level  # noqa: E402
from playback.models import (DemandPriority, OriginPresentation, OriginRepresentation,  # noqa: E402
                             OriginSegment, OriginTrack, SegmentArtifact)


async def settle(rounds=10):
    for _ in range(rounds):
        await asyncio.sleep(0)


class TransientJobsQueueTests(unittest.IsolatedAsyncioTestCase):
    async def test_jobs_beyond_limit_wait_in_arrival_order(self):
        jobs = TransientJobs(max_concurrent=1)
        gates = [asyncio.Event() for _ in range(3)]
        order = []

        def runner(index):
            async def run(job):
                order.append(index)
                await gates[index].wait()
            return run

        started = [jobs.start("download", runner(index), f"ep {index}") for index in range(3)]
        await settle()
        self.assertEqual(order, [0])
        self.assertEqual([job.state for job in started], ["running", "queued", "queued"])
        self.assertEqual(started[1].message, QUEUED_MESSAGE)

        gates[0].set(); await settle()
        self.assertEqual(order, [0, 1])
        self.assertEqual(started[0].state, "completed")
        self.assertEqual(started[1].message, None)
        gates[1].set(); gates[2].set(); await settle()
        self.assertEqual(order, [0, 1, 2])
        self.assertTrue(all(job.state == "completed" for job in started))

    async def test_paused_queued_job_does_not_block_and_cancel_frees_queue(self):
        jobs = TransientJobs(max_concurrent=1)
        first_gate = asyncio.Event(); order = []

        async def first(job):
            order.append("first"); await first_gate.wait()

        async def record(name):
            async def run(job): order.append(name)
            return run

        a = jobs.start("download", first)
        b = jobs.start("download", await record("b"))
        c = jobs.start("download", await record("c"))
        d = jobs.start("download", await record("d"))
        await settle()
        jobs.pause(b.id); jobs.cancel(c.id); await settle()
        self.assertEqual(b.state, "paused")
        first_gate.set(); await settle()
        self.assertEqual(order, ["first", "d"])
        self.assertEqual(c.state, "cancelled")
        jobs.resume(b.id); await settle()
        self.assertEqual(order, ["first", "d", "b"])
        self.assertEqual(b.state, "completed")
        self.assertEqual(a.state, "completed")

    async def test_failed_job_reports_upstream_detail(self):
        jobs = TransientJobs()

        async def fail(job):
            raise UpstreamUnavailable(status=420, operation="playback", retry_after=40, stage="open_playback")

        job = jobs.start("download", fail)
        await settle()
        self.assertEqual(job.state, "failed")
        self.assertIn("HTTP 420", job.error)
        self.assertIn("abrir a sessão de playback", job.error)
        self.assertIn("~40s", job.error)


class WorkerLogLevelTests(unittest.TestCase):
    def test_success_lines_are_debug_and_failures_warn(self):
        self.assertEqual(_stderr_level("[cr-worker] operation=segment status=206 attempt=1"), logging.DEBUG)
        self.assertEqual(_stderr_level("[cr-worker] operation=playback status=420 attempt=2 retry_after=8"),
                         logging.WARNING)
        self.assertEqual(_stderr_level("[cr-worker] command=materialize media=x stage=decrypt status=0 code=x"),
                         logging.DEBUG)
        self.assertEqual(_stderr_level("[cr-worker] panic: boom"), logging.ERROR)


def _presentation(media_id):
    segments = tuple(OriginSegment(f"s{index}", index * 2.0, 2.0) for index in range(3))
    video = OriginRepresentation("v1", 1, "avc1", "video/mp4", "init", segments, 1920, 1080)
    audio = OriginRepresentation("a1", 1, "mp4a", "audio/mp4", "init", segments)
    return OriginPresentation(media_id, "Episódio", 6.0,
                              (OriginTrack("video", "video", (video,)),
                               OriginTrack("audio", "audio", (audio,), "ja-JP", default=True)),
                              "rev", canonical_video_representation="v1")


class FakeWorker:
    def __init__(self):
        self.released = []

    async def release(self, media_key):
        self.released.append(media_key)
        return True


class CompleteJobTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.source = ManagedCrunchyrollSource(
            "cr", Path(self.temp.name), "", "pt-BR", 24, worker_path=None,
            worker_options={"audio_languages": ["ja-JP"], "subtitle_languages": ["pt-BR"],
                            "video_quality": "1080p", "audio_quality": "192k",
                            "max_segment_downloads": 4, "worker_idle_seconds": 120})
        self.worker = FakeWorker()
        self.source._worker = self.worker
        self.sleeps = []

        async def no_sleep(seconds):
            self.sleeps.append(seconds)
        self.source._retry_sleep = no_sleep
        self.source.cache.remember_selection = lambda *args: None
        self.source.locate = lambda media_id, demand: None
        self.inspect_calls = 0

        async def inspect(media_id):
            self.inspect_calls += 1
            if self.inspect_calls == 1:
                raise UpstreamUnavailable(status=420, operation="playback", retry_after=12, stage="open_playback")
            return _presentation(media_id)
        self.source.inspect = inspect
        self.materialized = []

        async def materialize(media_id, demand):
            self.materialized.append(demand)
            return SegmentArtifact(Path(self.temp.name), "video/mp4", 0, "")
        self.source.materialize = materialize

    def tearDown(self):
        self.temp.cleanup()

    async def run_job(self, media_id="episode:GABC"):
        job = self.source._start_download(media_id, {})
        await asyncio.wait_for(self.source.jobs.tasks[job.id], 5)
        return job

    async def test_rate_limited_inspect_is_retried_and_sessions_released(self):
        job = await self.run_job()
        self.assertEqual(job.state, "completed", job.error)
        self.assertEqual(self.inspect_calls, 2)
        self.assertEqual(self.sleeps, [12])
        self.assertEqual(job.completed, job.total)
        self.assertEqual(len(self.materialized), 8)
        self.assertTrue(all(demand.priority == DemandPriority.BUFFER for demand in self.materialized))
        self.assertEqual(self.worker.released, ["GABC"])

    async def test_sessions_kept_while_someone_is_watching(self):
        self.source._interactive_at["episode:GABC"] = time.monotonic()
        job = await self.run_job()
        self.assertEqual(job.state, "completed", job.error)
        self.assertEqual(self.worker.released, [])

    async def test_non_retryable_failure_fails_job_and_still_releases(self):
        async def forbidden(media_id):
            raise UpstreamUnavailable(status=403, operation="playback", stage="open_playback")
        self.source.inspect = forbidden
        job = await self.run_job()
        self.assertEqual(job.state, "failed")
        self.assertIn("HTTP 403", job.error)
        self.assertEqual(self.sleeps, [])
        self.assertEqual(self.worker.released, ["GABC"])

    async def test_job_demands_are_not_marked_interactive(self):
        del self.source.materialize  # exercise the real ManagedCrunchyrollSource.materialize
        artifact = SegmentArtifact(Path(self.temp.name), "video/mp4", 0, "")

        async def worker_materialize(media_key, demand):
            return artifact
        self.worker.materialize = worker_materialize
        self.source.cache.publish = lambda media_id, demand, value: value
        job = await self.run_job()
        self.assertEqual(job.state, "completed", job.error)
        self.assertNotIn("episode:GABC", self.source._interactive_at)


if __name__ == "__main__":
    unittest.main()
