from __future__ import annotations

import asyncio
import hashlib
import logging
import secrets
from dataclasses import dataclass, replace

from media_sources.models import MediaResource, OpenedResource
from .manifest import build_mpd
from .models import (DemandPriority, InvalidPlaybackResource, MaterializationTimeout, PlaybackDescriptor,
                     PlaybackExpired, PlaybackNotFound, PlaybackOrigin, PlaybackPaused,
                     PlaybackSelection, ResourceRequest, SegmentDemand)
from .scheduler import MaterializationPlanner


@dataclass
class _Active:
    descriptor: PlaybackDescriptor
    selection: PlaybackSelection
    origin: PlaybackOrigin
    presentation: object
    manifest: bytes
    resources: dict[str, SegmentDemand]
    paused: bool = False


class PlaybackModule:
    def __init__(self, origins: dict[str, PlaybackOrigin], max_segment_downloads: int = 4,
                 wait_timeout: float = 30, allow_resolution_selection: bool = True):
        self._origins = origins
        self._planner = MaterializationPlanner(None, max_segment_downloads)
        self._timeout = wait_timeout
        self._allow_resolution_selection = allow_resolution_selection
        self._active: _Active | None = None
        self._expired: set[str] = set()
        self._background: set[asyncio.Task] = set()
        self._lock = asyncio.Lock()
        self._selection_lock = asyncio.Lock()

    async def select(self, selection: PlaybackSelection) -> PlaybackDescriptor:
        async with self._selection_lock:
            if self._active and self._active.selection == selection:
                return self._active.descriptor
            try: origin = self._origins[selection.source_id]
            except KeyError as exc: raise PlaybackNotFound("origem não encontrada") from exc
            presentation = await origin.inspect(selection.media_id)
            if not self._allow_resolution_selection:
                video_tracks = [track for track in presentation.tracks if track.kind == "video"]
                canonical = presentation.canonical_video_representation
                if not canonical and video_tracks:
                    default_track = next((track for track in video_tracks if track.default), video_tracks[0])
                    canonical = default_track.representations[0].id
                tracks = []
                for track in presentation.tracks:
                    if track.kind == "video":
                        representations = tuple(rep for rep in track.representations if rep.id == canonical)
                        if not representations:
                            continue
                        track = replace(track, representations=representations)
                    tracks.append(track)
                if video_tracks and not any(track.kind == "video" for track in tracks):
                    raise InvalidPlaybackResource("resolução padrão não encontrada")
                presentation = replace(presentation, tracks=tuple(tracks))
            revision = hashlib.sha256((selection.source_id + "\0" + presentation.revision_seed
                                       + "\0" + presentation.catalog_revision).encode()).hexdigest()[:24]
            if self._active:
                release = getattr(self._active.origin, 'release', None)
                if release:
                    await release(self._active.selection.media_id)
            async with self._lock:
                if self._active and self._active.selection == selection and self._active.descriptor.revision == revision:
                    return self._active.descriptor
                if self._active: self._expired.add(self._active.descriptor.playback_id)
                playback_id = secrets.token_urlsafe(18)
                resources, urls = {}, {}
                for track in presentation.tracks:
                    for rep in track.representations:
                        styled = (rep.styled_subtitle,) if track.kind == "text" and rep.styled_subtitle else ()
                        for identity in (rep.initialization, *(segment.identity for segment in rep.segments), *styled):
                            opaque = secrets.token_urlsafe(18)
                            resources[opaque] = SegmentDemand(track.id, rep.id, identity)
                            urls[(track.id, rep.id, identity)] = f'/playback/{playback_id}/asset/{opaque}'
                manifest = build_mpd(presentation, urls)
                descriptor = PlaybackDescriptor(playback_id, revision,
                    MediaResource("manifest.mpd", "application/dash+xml", len(manifest)), presentation.title, presentation.image,
                    selection.source_id, selection.media_id, presentation.preference_scope,
                    tuple(dict(id=track.id, kind=track.kind, language=track.language,
                               label=track.label, audio_language=track.audio_language,
                               selection_key=track.selection_key,
                               representation_ids=[rep.id for rep in track.representations],
                               styled_subtitles={rep.id: urls[(track.id, rep.id, rep.styled_subtitle)]
                                                 for rep in track.representations
                                                 if track.kind == "text" and rep.styled_subtitle})
                          for track in presentation.tracks))
                self._active = _Active(descriptor, selection, origin, presentation, manifest, resources)
                return descriptor

    async def set_download_paused(self, playback_id: str, paused: bool) -> None:
        active = self._require(playback_id); active.paused = paused

    def _require(self, playback_id: str) -> _Active:
        if playback_id in self._expired: raise PlaybackExpired("apresentação substituída")
        if not self._active or self._active.descriptor.playback_id != playback_id: raise PlaybackNotFound("apresentação não encontrada")
        return self._active

    async def open(self, playback_id: str, resource_id: str, request: ResourceRequest) -> OpenedResource:
        active = self._require(playback_id)
        if resource_id == "manifest.mpd": return _opened(active.manifest, "application/dash+xml")
        try: demand = active.resources[resource_id]
        except KeyError as exc: raise InvalidPlaybackResource("recurso não declarado") from exc
        ready = self._locate(active, demand)
        if active.paused and not ready: raise PlaybackPaused("materialização pausada")
        try:
            artifact = ready or await asyncio.wait_for(self._planner.materialize(
                active.selection.media_id, demand,
                lambda: active.origin.materialize(active.selection.media_id, demand),
                publish=False, namespace=active.descriptor.revision), self._timeout)
        except TimeoutError as exc: raise MaterializationTimeout("tempo de materialização esgotado") from exc
        data = await artifact.read_bytes()
        mirror = self._canonical_demand(active, demand)
        if mirror and not self._locate(active, mirror):
            task = asyncio.create_task(self._planner.materialize(active.selection.media_id, mirror,
                lambda: active.origin.materialize(active.selection.media_id, mirror),
                publish=False, namespace=active.descriptor.revision))
            self._background.add(task); task.add_done_callback(self._background_finished)
        return _opened(data, artifact.content_type)

    async def aclose(self):
        await self._planner.aclose()
        await asyncio.gather(*self._background, return_exceptions=True)
        for origin in self._origins.values():
            close = getattr(origin, 'aclose', None)
            if close:
                await close()

    def _background_finished(self, task):
        self._background.discard(task)
        if not task.cancelled() and (error := task.exception()) is not None:
            logging.getLogger(__name__).warning("Materialização em segundo plano indisponível: %s", type(error).__name__)

    def _locate(self, active: _Active, demand: SegmentDemand):
        locate = getattr(active.origin, "locate", None)
        return locate(active.selection.media_id, demand) if locate else None

    @staticmethod
    def _canonical_demand(active: _Active, demand: SegmentDemand) -> SegmentDemand | None:
        canonical = active.presentation.canonical_video_representation
        if not canonical or demand.representation_id == canonical: return None
        source_segment = None
        for track in active.presentation.tracks:
            for rep in track.representations:
                if track.id == demand.track_id and rep.id == demand.representation_id:
                    source_segment = next((s for s in rep.segments if s.identity == demand.segment_identity), None)
        if not source_segment: return None
        for track in active.presentation.tracks:
            if track.kind != "video": continue
            for rep in track.representations:
                if rep.id != canonical: continue
                target = next((s for s in rep.segments if s.start < source_segment.start + source_segment.duration and
                               source_segment.start < s.start + s.duration), None)
                if target: return SegmentDemand(track.id, rep.id, target.identity, DemandPriority.CANONICAL)
        return None


def _opened(data: bytes, content_type: str) -> OpenedResource:
    async def chunks():
        if data: yield data
    return OpenedResource(chunks(), len(data), content_type, 0, max(0, len(data) - 1))
