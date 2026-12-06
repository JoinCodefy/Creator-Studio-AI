import React, { useMemo, useRef, useState } from 'react';
import {
  ChevronDown,
  ChevronUp,
  Copy,
  Eye,
  EyeOff,
  Film,
  Lock,
  Magnet,
  Maximize,
  Merge,
  MousePointer,
  Music,
  Plus,
  RotateCcw,
  Scissors,
  Sparkles,
  Trash2,
  Type,
  Unlock,
  Volume2,
  VolumeX,
  ZoomIn,
  ZoomOut,
} from 'lucide-react';
import { CustomAssetRecord, TimelineClip, TimelineState, TimelineTrack, VideoRecord } from '../../types';
import { formatDuration } from '../../api/client';
import { clipDuration } from '../../utils/previewEffects';

export type ExternalDragPayload =
  | { kind: 'video'; videoId: string }
  | { kind: 'custom'; asset: CustomAssetRecord }
  | { kind: 'sfx'; sfx: { id: string; label: string; path: string; role?: string } }
  | null;

interface TimelineDockProps {
  timeline: TimelineState;
  videos: VideoRecord[];
  playhead: number;
  totalDuration: number;
  selectedClipId: string | null;
  zoomPxPerSec: number;
  snapEnabled: boolean;
  rippleMode: boolean;
  toolMode: 'select' | 'razor';
  timelineHeightPx: number;
  hiddenTracks: Record<string, boolean>;
  draggingExternalAsset: ExternalDragPayload;
  onSetToolMode: (m: 'select' | 'razor') => void;
  onSetZoomPxPerSec: (z: number) => void;
  onToggleSnap: () => void;
  onToggleRipple: () => void;
  onSeekPlayhead: (sec: number) => void;
  onSelectClip: (clipId: string) => void;
  onToggleHiddenTrack: (trackId: string) => void;
  onToggleTrackProp: (trackId: string, prop: 'muted' | 'locked') => void;
  onAddTrack: (track: TimelineTrack) => void;
  onRemoveTrack: (trackId: string) => void;
  onMoveTrack: (trackId: string, dir: -1 | 1) => void;
  onCommitTimeline: (nextTl: TimelineState) => void;
  onPreviewClipMoveOrTrim: (nextTl: TimelineState) => void;
  onSplitClipAtTime: (clipId: string, timelineSec: number) => void;
  onDuplicateClip: (clip: TimelineClip) => void;
  onResetClipEffects: (clipId: string) => void;
  onDeleteClip: (clipId: string) => void;
  onMergeWithNext: () => void;
  onDropExternalAsset: (payload: ExternalDragPayload, trackId: string, dropTime: number) => void;
  onClearExternalDrag: () => void;
  onNotify: (msg: string, type?: 'ok' | 'err') => void;
}

const DYNAMIC_TRACK_TEMPLATES: Array<{
  prefix: string;
  baseName: string;
  kind: TimelineTrack['kind'];
  badge: string;
}> = [
  { prefix: 'v2', baseName: 'B-Roll', kind: 'overlay', badge: 'Overlay' },
  { prefix: 'v3_pip', baseName: 'PIP / Overlay', kind: 'overlay', badge: 'PIP' },
  { prefix: 'v4_gfx', baseName: 'Motion Gfx', kind: 'overlay', badge: 'GFX' },
  { prefix: 's1', baseName: 'Titles / Subs', kind: 'subtitle', badge: 'Text' },
  { prefix: 'a2', baseName: 'Audio / SFX', kind: 'audio', badge: 'SFX' },
  { prefix: 'a3_bgm', baseName: 'BGM Auto-Duck', kind: 'audio', badge: 'Music' },
];

function deterministicWaveBars(seedKey: string, barCount: number): number[] {
  let h = 2166136261;
  for (let i = 0; i < seedKey.length; i++) {
    h ^= seedKey.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  const bars: number[] = [];
  for (let i = 0; i < barCount; i++) {
    h ^= i + 0x9e3779b9;
    h = Math.imul(h, 0x85ebca6b);
    const norm = ((h >>> 0) % 100) / 100;
    bars.push(0.22 + norm * 0.72);
  }
  return bars;
}

const AudioWaveformStrip: React.FC<{ clip: TimelineClip; widthPx: number }> = ({ clip, widthPx }) => {
  const count = Math.max(12, Math.min(80, Math.floor(widthPx / 5)));
  const bars = useMemo(() => deterministicWaveBars(clip.id + clip.label, count), [clip.id, clip.label, count]);
  return (
    <div className="pointer-events-none absolute inset-x-0 bottom-0.5 flex h-5 items-end gap-[2px] px-1.5 opacity-70">
      {bars.map((amp, idx) => (
        <span
          key={idx}
          className="flex-1 rounded-t-xs bg-emerald-400/75"
          style={{ height: `${Math.round(amp * 100)}%` }}
        />
      ))}
    </div>
  );
};

export const TimelineDock: React.FC<TimelineDockProps> = ({
  timeline,
  videos,
  playhead,
  totalDuration,
  selectedClipId,
  zoomPxPerSec,
  snapEnabled,
  rippleMode,
  toolMode,
  timelineHeightPx,
  hiddenTracks,
  draggingExternalAsset,
  onSetToolMode,
  onSetZoomPxPerSec,
  onToggleSnap,
  onToggleRipple,
  onSeekPlayhead,
  onSelectClip,
  onToggleHiddenTrack,
  onToggleTrackProp,
  onAddTrack,
  onRemoveTrack,
  onMoveTrack,
  onCommitTimeline,
  onPreviewClipMoveOrTrim,
  onSplitClipAtTime,
  onDuplicateClip,
  onResetClipEffects,
  onDeleteClip,
  onMergeWithNext,
  onDropExternalAsset,
  onClearExternalDrag,
  onNotify,
}) => {
  const scrollWrapRef = useRef<HTMLDivElement | null>(null);
  const [dragClipId, setDragClipId] = useState<string | null>(null);
  const [snapGuideSec, setSnapGuideSec] = useState<number | null>(null);
  const [razorHover, setRazorHover] = useState<{ clipId: string; sec: number; pxInClip: number } | null>(null);
  const [trimBadge, setTrimBadge] = useState<{ label: string; x: number; y: number } | null>(null);
  const [showAddTrackMenu, setShowAddTrackMenu] = useState(false);
  const [contextMenu, setContextMenu] = useState<{ clip: TimelineClip; x: number; y: number } | null>(null);

  const selectedClip = timeline.clips.find((c) => c.id === selectedClipId) || null;
  const videoById = useMemo(() => new Map(videos.map((v) => [v.id, v])), [videos]);

  const rulerTicks = useMemo(() => {
    const step = zoomPxPerSec >= 50 ? 1 : zoomPxPerSec >= 24 ? 2 : zoomPxPerSec >= 14 ? 5 : 10;
    const arr: number[] = [];
    for (let t = 0; t <= Math.ceil(totalDuration); t += step) arr.push(t);
    return arr;
  }, [totalDuration, zoomPxPerSec]);

  const snapCandidatePoints = useMemo(() => {
    const pts = new Set<number>([0, playhead]);
    timeline.clips.forEach((c) => {
      pts.add(c.timeline_start);
      pts.add(Number((c.timeline_start + clipDuration(c)).toFixed(3)));
    });
    return Array.from(pts);
  }, [timeline.clips, playhead]);

  const applyMagneticSnap = (rawSec: number, excludeClipId?: string): { snapped: number; hit: number | null } => {
    if (!snapEnabled) return { snapped: Math.max(0, rawSec), hit: null };
    const threshold = Math.max(0.15, 10 / zoomPxPerSec);
    let best = rawSec;
    let bestDist = threshold;
    let hit: number | null = null;
    for (const pt of snapCandidatePoints) {
      if (excludeClipId) {
        const self = timeline.clips.find((c) => c.id === excludeClipId);
        if (self && (Math.abs(pt - self.timeline_start) < 0.001 || Math.abs(pt - (self.timeline_start + clipDuration(self))) < 0.001)) {
          continue;
        }
      }
      const d = Math.abs(rawSec - pt);
      if (d < bestDist) {
        bestDist = d;
        best = pt;
        hit = pt;
      }
    }
    return { snapped: Math.max(0, Number(best.toFixed(3))), hit };
  };

  const handleTrimEdge = (e: React.MouseEvent, clip: TimelineClip, edge: 'left' | 'right') => {
    e.preventDefault();
    e.stopPropagation();
    onSelectClip(clip.id);
    const startX = e.clientX;
    const origTlStart = clip.timeline_start;
    const origSrcStart = clip.source_start;
    const origSrcEnd = clip.source_end;
    const speed = Math.max(0.25, clip.speed || 1);

    let latestTimeline = timeline;
    const computeNext = (ev: MouseEvent) => {
      const dxSec = (ev.clientX - startX) / zoomPxPerSec;
      const srcDelta = dxSec * speed;
      let patch: Partial<TimelineClip>;
      if (edge === 'left') {
        const maxDelta = (origSrcEnd - origSrcStart) - 0.25 * speed;
        const clampedSrcDelta = Math.max(-origSrcStart, Math.min(maxDelta, srcDelta));
        const nextSrcStart = Number((origSrcStart + clampedSrcDelta).toFixed(2));
        const nextTlStart = Math.max(0, Number((origTlStart + clampedSrcDelta / speed).toFixed(2)));
        patch = { source_start: nextSrcStart, timeline_start: nextTlStart };
        setTrimBadge({ label: `In ${nextSrcStart.toFixed(1)}s`, x: ev.clientX, y: ev.clientY - 28 });
      } else {
        const minSrcEnd = origSrcStart + 0.25 * speed;
        const nextSrcEnd = Math.max(minSrcEnd, Number((origSrcEnd + srcDelta).toFixed(2)));
        const nextDur = (nextSrcEnd - origSrcStart) / speed;
        patch = { source_end: nextSrcEnd };
        setTrimBadge({ label: `Dur ${nextDur.toFixed(1)}s`, x: ev.clientX, y: ev.clientY - 28 });
      }
      latestTimeline = {
        ...timeline,
        clips: timeline.clips.map((c) => (c.id === clip.id ? { ...c, ...patch } : c)),
      };
      onPreviewClipMoveOrTrim(latestTimeline);
    };

    const onUp = () => {
      window.removeEventListener('mousemove', computeNext);
      window.removeEventListener('mouseup', onUp);
      setTrimBadge(null);
      onCommitTimeline(latestTimeline);
    };
    window.addEventListener('mousemove', computeNext);
    window.addEventListener('mouseup', onUp);
  };

  const handleZoomToFit = () => {
    const w = scrollWrapRef.current?.clientWidth || 900;
    const usableW = Math.max(320, w - 180);
    const targetZoom = Math.max(8, Math.min(95, Math.floor(usableW / Math.max(totalDuration, 6))));
    onSetZoomPxPerSec(targetZoom);
  };

  const createDynamicTrack = (tpl: (typeof DYNAMIC_TRACK_TEMPLATES)[number]) => {
    const existingIds = new Set(timeline.tracks.map((t) => t.id));
    let idx = 1;
    let candidateId = tpl.prefix;
    while (existingIds.has(candidateId)) {
      idx += 1;
      candidateId = `${tpl.prefix}_${idx}`;
    }
    const existingSameGroup = timeline.tracks.filter((t) => t.id.startsWith(tpl.prefix)).length;
    const label = existingSameGroup === 0 ? tpl.baseName : `${tpl.baseName} ${existingSameGroup + 1}`;
    onAddTrack({
      id: candidateId,
      name: label,
      kind: tpl.kind,
      muted: false,
      locked: false,
    });
  };

  const HEADER_W = 182;

  return (
    <div className="studio-card relative flex flex-col rounded-xl bg-[#0B0E15]">
      {/* Timeline Top Action Bar */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-white/[0.07] px-3 py-1.5 text-[11px]">
        <div className="flex flex-wrap items-center gap-1.5">
          {/* Pointer vs Razor Tool */}
          <div className="studio-well flex rounded-lg p-0.5">
            <button
              onClick={() => onSetToolMode('select')}
              className={`inline-flex items-center gap-1 rounded-md px-2 py-0.5 text-[10px] font-semibold transition ${
                toolMode === 'select' ? 'bg-blue-600 text-white shadow' : 'text-slate-400 hover:text-white'
              }`}
              title="Select & Move Tool (Shortcut: V)"
            >
              <MousePointer className="h-3 w-3" /> Select (V)
            </button>
            <button
              onClick={() => onSetToolMode('razor')}
              className={`inline-flex items-center gap-1 rounded-md px-2 py-0.5 text-[10px] font-semibold transition ${
                toolMode === 'razor' ? 'bg-rose-600 text-white shadow' : 'text-slate-400 hover:text-white'
              }`}
              title="Razor Blade Tool — click anywhere on a clip to cut (Shortcut: C)"
            >
              <Scissors className="h-3 w-3" /> Razor (C)
            </button>
          </div>

          <button
            onClick={onToggleSnap}
            className={`inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-[10px] font-medium transition ${
              snapEnabled ? 'border-blue-500/45 bg-blue-500/15 text-blue-200' : 'border-white/[0.08] bg-[#141923] text-slate-400 hover:text-white'
            }`}
            title="Magnetic Snapping to Clip Edges & Playhead"
          >
            <Magnet className="h-3 w-3" /> Snap
          </button>

          <button
            onClick={onToggleRipple}
            className={`inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-[10px] font-medium transition ${
              rippleMode ? 'border-indigo-500/45 bg-indigo-500/15 text-indigo-200' : 'border-white/[0.08] bg-[#141923] text-slate-400 hover:text-white'
            }`}
            title="Auto-close gaps when deleting clips"
          >
            Ripple
          </button>

          <button
            onClick={onMergeWithNext}
            disabled={!selectedClip}
            className="inline-flex items-center gap-1 rounded-md border border-white/[0.08] bg-[#141923] px-2 py-0.5 text-[10px] text-slate-300 hover:text-white disabled:opacity-35"
            title="Merge adjacent clips from same source"
          >
            <Merge className="h-3 w-3" /> Merge
          </button>

          <div className="relative">
            <button
              onClick={() => setShowAddTrackMenu((s) => !s)}
              className="inline-flex items-center gap-1 rounded-md border border-emerald-500/35 bg-emerald-500/10 px-2.5 py-0.5 text-[10px] font-semibold text-emerald-200 hover:bg-emerald-500/20"
              title="Add extra B-Roll, Overlay, Titles or Audio tracks (Main Video V1 stays intact)"
            >
              <Plus className="h-3 w-3 text-emerald-400" /> Add Track
            </button>
            {showAddTrackMenu && (
              <div
                onMouseLeave={() => setShowAddTrackMenu(false)}
                className="animate-studio-in absolute top-full left-0 z-40 mt-1 w-56 rounded-xl border border-white/15 bg-[#141923] p-1 shadow-2xl"
              >
                <div className="px-2 py-1 text-[9px] font-bold uppercase tracking-wider text-slate-400">
                  Add Multi-Layer Track
                </div>
                {DYNAMIC_TRACK_TEMPLATES.map((tpl) => (
                  <button
                    key={tpl.prefix}
                    onClick={() => {
                      createDynamicTrack(tpl);
                      setShowAddTrackMenu(false);
                    }}
                    className="flex w-full items-center justify-between rounded-lg px-2.5 py-1.5 text-left text-[11px] text-slate-200 hover:bg-blue-600 hover:text-white"
                  >
                    <span>+ {tpl.baseName} Track</span>
                    <span className="rounded bg-white/10 px-1.5 py-0.5 text-[9px] uppercase opacity-80">{tpl.badge}</span>
                  </button>
                ))}
              </div>
            )}
          </div>
        </div>

        {/* Zoom Controls */}
        <div className="flex items-center gap-1.5">
          <button
            onClick={handleZoomToFit}
            className="inline-flex items-center gap-1 rounded-md border border-white/[0.08] bg-[#141923] px-2 py-0.5 text-[10px] text-slate-300 hover:text-white"
            title="Zoom Timeline to Fit Entire Project"
          >
            <Maximize className="h-3 w-3" /> Fit
          </button>
          <button
            onClick={() => onSetZoomPxPerSec(Math.max(8, zoomPxPerSec - 6))}
            className="rounded p-1 text-slate-400 hover:bg-white/5 hover:text-white"
            title="Zoom Out"
          >
            <ZoomOut className="h-3.5 w-3.5" />
          </button>
          <input
            type="range"
            min={8}
            max={100}
            value={zoomPxPerSec}
            onChange={(e) => onSetZoomPxPerSec(Number(e.target.value))}
            className="w-24"
            title="Timeline Zoom (Ctrl + Mouse Wheel)"
          />
          <button
            onClick={() => onSetZoomPxPerSec(Math.min(100, zoomPxPerSec + 6))}
            className="rounded p-1 text-slate-400 hover:bg-white/5 hover:text-white"
            title="Zoom In"
          >
            <ZoomIn className="h-3.5 w-3.5" />
          </button>
        </div>
      </div>

      {/* Scrollable Multi-Track Lane Viewport */}
      <div
        ref={scrollWrapRef}
        onWheel={(e) => {
          if (e.ctrlKey || e.metaKey) {
            e.preventDefault();
            const delta = e.deltaY < 0 ? 5 : -5;
            onSetZoomPxPerSec(Math.max(8, Math.min(100, zoomPxPerSec + delta)));
          }
        }}
        className="overflow-auto px-2 pb-2"
        style={{ height: `${timelineHeightPx}px` }}
      >
        <div className="relative min-w-full pt-1" style={{ width: `${Math.max(860, HEADER_W + 40 + totalDuration * zoomPxPerSec)}px` }}>
          {/* Draggable Time Ruler */}
          <div
            onMouseDown={(e) => {
              const ruler = e.currentTarget;
              const scrubTo = (clientX: number) => {
                const rect = ruler.getBoundingClientRect();
                const sec = Math.max(0, (clientX - rect.left - HEADER_W) / zoomPxPerSec);
                onSeekPlayhead(sec);
              };
              scrubTo(e.clientX);
              const onMove = (ev: MouseEvent) => scrubTo(ev.clientX);
              const onUp = () => {
                window.removeEventListener('mousemove', onMove);
                window.removeEventListener('mouseup', onUp);
              };
              window.addEventListener('mousemove', onMove);
              window.addEventListener('mouseup', onUp);
            }}
            className="sticky top-0 z-20 mb-1.5 flex h-6 cursor-ew-resize items-center rounded-md border border-white/[0.07] bg-[#07090D] select-none"
            title="Drag anywhere along timecode ruler to scrub playhead"
          >
            <div style={{ width: `${HEADER_W}px` }} className="shrink-0 border-r border-white/[0.08] px-3 font-mono text-[9px] font-bold tracking-widest text-slate-400">
              TRACKS • {timeline.clips.length} CLIPS
            </div>
            <div className="relative h-full flex-1 overflow-hidden">
              {rulerTicks.map((sec) => (
                <div
                  key={sec}
                  style={{ left: `${sec * zoomPxPerSec}px` }}
                  className="absolute top-0 bottom-0 flex items-center border-l border-white/15 pl-1 font-mono text-[9px] text-slate-400"
                >
                  {formatDuration(sec)}
                </div>
              ))}
            </div>
          </div>

          {/* Playhead Needle across full height */}
          <div
            className="pointer-events-none absolute top-1 bottom-0 z-30 w-[1.5px] bg-rose-500 shadow-[0_0_8px_rgba(244,63,94,0.8)]"
            style={{ left: `${HEADER_W + playhead * zoomPxPerSec}px` }}
          >
            <div className="-ml-[5px] h-2.5 w-2.5 rounded-b-sm bg-rose-500" />
          </div>

          {/* Magnetic Snap Guide Line */}
          {snapGuideSec !== null && (
            <div
              className="pointer-events-none absolute top-7 bottom-0 z-30 w-px border-l border-dashed border-amber-400"
              style={{ left: `${HEADER_W + snapGuideSec * zoomPxPerSec}px` }}
            />
          )}

          {/* Tracks */}
          {timeline.tracks.map((track) => {
            const trackHidden = Boolean(hiddenTracks[track.id]);
            const trackClips = trackHidden ? [] : timeline.clips.filter((c) => c.track_id === track.id);
            const laneHeight = track.kind === 'video' ? 'h-13' : track.kind === 'audio' ? 'h-11' : 'h-10';
            const badgeColor =
              track.kind === 'video'
                ? 'bg-indigo-500'
                : track.kind === 'audio'
                  ? 'bg-emerald-500'
                  : track.kind === 'subtitle'
                    ? 'bg-amber-400'
                    : 'bg-pink-500';

            return (
              <div
                key={track.id}
                onDragOver={(e) => e.preventDefault()}
                onDrop={(e) => {
                  e.preventDefault();
                  setSnapGuideSec(null);
                  if (track.locked) {
                    onNotify(`Track '${track.name}' is locked.`, 'err');
                    setDragClipId(null);
                    onClearExternalDrag();
                    return;
                  }
                  const rect = e.currentTarget.getBoundingClientRect();
                  const rawTime = Math.max(0, (e.clientX - rect.left - HEADER_W) / zoomPxPerSec);
                  const { snapped } = applyMagneticSnap(rawTime, dragClipId || undefined);

                  if (draggingExternalAsset) {
                    onDropExternalAsset(draggingExternalAsset, track.id, snapped);
                    onClearExternalDrag();
                    return;
                  }
                  if (!dragClipId) return;
                  const nextClips = timeline.clips.map((c) =>
                    c.id === dragClipId ? { ...c, track_id: track.id, timeline_start: snapped } : c
                  );
                  onCommitTimeline({ ...timeline, clips: nextClips });
                  setDragClipId(null);
                }}
                className={`mb-1 flex ${laneHeight} items-center rounded-lg border transition-colors ${
                  track.locked ? 'border-amber-500/25 bg-[#080A0E]' : 'border-white/[0.06] bg-[#07090D]'
                }`}
              >
                {/* Sticky Left Track Header */}
                <div
                  style={{ width: `${HEADER_W}px` }}
                  className="group/hdr flex h-full shrink-0 items-center justify-between border-r border-white/[0.08] bg-[#0B0E15] px-2 text-[11px] font-medium text-slate-300"
                >
                  <span className="flex min-w-0 items-center gap-1.5">
                    <span className={`h-4 w-1 shrink-0 rounded-full ${badgeColor}`} />
                    <span className="truncate text-[10px] font-semibold text-slate-200" title={track.name}>
                      {track.name}
                    </span>
                    {track.id === 'v1' && (
                      <span className="shrink-0 rounded bg-indigo-500/20 px-1 py-0.2 text-[8px] font-bold text-indigo-300">
                        MAIN
                      </span>
                    )}
                  </span>
                  <div className="flex shrink-0 items-center gap-0.5">
                    {track.id !== 'v1' && (
                      <>
                        <button
                          onClick={() => onMoveTrack(track.id, -1)}
                          className="hidden rounded p-0.5 text-slate-500 hover:text-white group-hover/hdr:inline-flex"
                          title="Move Track Up"
                        >
                          <ChevronUp className="h-2.5 w-2.5" />
                        </button>
                        <button
                          onClick={() => onMoveTrack(track.id, 1)}
                          className="hidden rounded p-0.5 text-slate-500 hover:text-white group-hover/hdr:inline-flex"
                          title="Move Track Down"
                        >
                          <ChevronDown className="h-2.5 w-2.5" />
                        </button>
                      </>
                    )}
                    <button
                      onClick={() => onToggleHiddenTrack(track.id)}
                      className={`rounded p-0.5 ${trackHidden ? 'text-slate-600' : 'text-slate-400 hover:text-white'}`}
                      title={trackHidden ? 'Show Track' : 'Hide Track'}
                    >
                      {trackHidden ? <EyeOff className="h-3 w-3" /> : <Eye className="h-3 w-3" />}
                    </button>
                    <button
                      onClick={() => onToggleTrackProp(track.id, 'muted')}
                      className={`rounded p-0.5 ${track.muted ? 'text-rose-400' : 'text-slate-400 hover:text-white'}`}
                      title={track.muted ? 'Unmute Track' : 'Mute Track'}
                    >
                      {track.muted ? <VolumeX className="h-3 w-3" /> : <Volume2 className="h-3 w-3" />}
                    </button>
                    <button
                      onClick={() => onToggleTrackProp(track.id, 'locked')}
                      className={`rounded p-0.5 ${track.locked ? 'text-amber-400' : 'text-slate-400 hover:text-white'}`}
                      title={track.locked ? 'Unlock Track' : 'Lock Track'}
                    >
                      {track.locked ? <Lock className="h-3 w-3" /> : <Unlock className="h-3 w-3" />}
                    </button>
                    {track.id !== 'v1' && (
                      <button
                        onClick={() => onRemoveTrack(track.id)}
                        className="hidden rounded p-0.5 text-rose-400/75 hover:text-rose-300 group-hover/hdr:inline-flex"
                        title={`Remove Track "${track.name}"`}
                      >
                        <Trash2 className="h-3 w-3" />
                      </button>
                    )}
                  </div>
                </div>

                {/* Clips Container */}
                <div className="relative h-full flex-1 overflow-hidden">
                  {trackClips.map((c) => {
                    const dur = clipDuration(c);
                    const widthPx = Math.max(40, dur * zoomPxPerSec);
                    const isSel = c.id === selectedClipId;
                    const vidObj = c.video_id ? videoById.get(c.video_id) : undefined;
                    const hasThumb = Boolean(vidObj?.thumbnail_path);
                    const isAudio = track.kind === 'audio' || c.clip_type === 'audio' || c.clip_type === 'voiceover';
                    const isText = track.kind === 'subtitle' || c.clip_type === 'text' || c.clip_type === 'subtitle';
                    const isRazorOnThis = toolMode === 'razor' && razorHover?.clipId === c.id;

                    return (
                      <div
                        key={c.id}
                        draggable={!track.locked && toolMode === 'select'}
                        onDragStart={() => {
                          if (!track.locked && toolMode === 'select') setDragClipId(c.id);
                        }}
                        onDrag={(e) => {
                          if (!snapEnabled || e.clientX === 0) return;
                          const laneRect = e.currentTarget.parentElement?.getBoundingClientRect();
                          if (!laneRect) return;
                          const approxSec = Math.max(0, (e.clientX - laneRect.left) / zoomPxPerSec);
                          const { hit } = applyMagneticSnap(approxSec, c.id);
                          setSnapGuideSec(hit);
                        }}
                        onDragEnd={() => setSnapGuideSec(null)}
                        onMouseMove={(e) => {
                          if (toolMode !== 'razor') return;
                          const r = e.currentTarget.getBoundingClientRect();
                          const px = Math.max(2, Math.min(r.width - 2, e.clientX - r.left));
                          const cutSec = c.timeline_start + px / zoomPxPerSec;
                          setRazorHover({ clipId: c.id, sec: cutSec, pxInClip: px });
                        }}
                        onMouseLeave={() => {
                          if (razorHover?.clipId === c.id) setRazorHover(null);
                        }}
                        onClick={(e) => {
                          e.stopPropagation();
                          setContextMenu(null);
                          if (toolMode === 'razor' && !track.locked) {
                            const r = e.currentTarget.getBoundingClientRect();
                            const px = Math.max(2, e.clientX - r.left);
                            const cutSec = c.timeline_start + px / zoomPxPerSec;
                            onSplitClipAtTime(c.id, cutSec);
                            return;
                          }
                          onSelectClip(c.id);
                          onSeekPlayhead(c.timeline_start);
                        }}
                        onContextMenu={(e) => {
                          e.preventDefault();
                          onSelectClip(c.id);
                          setContextMenu({ clip: c, x: e.clientX, y: e.clientY });
                        }}
                        style={{
                          left: `${c.timeline_start * zoomPxPerSec}px`,
                          width: `${widthPx}px`,
                        }}
                        className={`group absolute top-1 bottom-1 overflow-hidden rounded-md border select-none transition ${
                          toolMode === 'razor' ? 'cursor-crosshair' : 'cursor-grab active:cursor-grabbing'
                        } ${
                          isSel
                            ? 'border-blue-400 bg-blue-600/35 text-white ring-1 ring-blue-400/60 shadow-md shadow-blue-950/60'
                            : isAudio
                              ? 'border-emerald-500/35 bg-emerald-950/55 text-emerald-100 hover:border-emerald-400/60'
                              : isText
                                ? 'border-amber-500/35 bg-amber-950/50 text-amber-100 hover:border-amber-400/60'
                                : track.kind === 'overlay'
                                  ? 'border-pink-500/35 bg-pink-950/45 text-pink-100 hover:border-pink-400/60'
                                  : 'border-indigo-400/25 bg-[#151C2C] text-slate-100 hover:border-indigo-400/55'
                        }`}
                      >
                        {/* Filmstrip Texture on Video Clips */}
                        {hasThumb && !isAudio && (
                          <div
                            className="pointer-events-none absolute inset-0 opacity-30"
                            style={{
                              backgroundImage: `url(/api/library/videos/${c.video_id}/thumbnail?t=${encodeURIComponent(vidObj?.modified_at || '')})`,
                              backgroundRepeat: 'repeat-x',
                              backgroundSize: 'auto 100%',
                            }}
                          />
                        )}

                        {/* Waveform Strip on Audio Clips */}
                        {isAudio && <AudioWaveformStrip clip={c} widthPx={widthPx} />}

                        {/* Dark gradient for legible clip metadata */}
                        <div className="pointer-events-none absolute inset-0 bg-gradient-to-b from-black/55 via-transparent to-black/35" />

                        {/* Clip Content */}
                        <div className="relative z-10 flex items-center justify-between gap-1 px-2 pt-0.5 text-[10px] font-medium">
                          <span className="flex min-w-0 items-center gap-1 truncate">
                            {isAudio ? (
                              <Music className="h-2.5 w-2.5 shrink-0 text-emerald-300" />
                            ) : isText ? (
                              <Type className="h-2.5 w-2.5 shrink-0 text-amber-300" />
                            ) : track.kind === 'overlay' ? (
                              <Sparkles className="h-2.5 w-2.5 shrink-0 text-pink-300" />
                            ) : (
                              <Film className="h-2.5 w-2.5 shrink-0 text-indigo-300" />
                            )}
                            <span className="truncate drop-shadow">{c.label}</span>
                          </span>
                          <div className="flex shrink-0 items-center gap-1">
                            {c.speed !== 1 && (
                              <span className="rounded bg-black/60 px-1 font-mono text-[9px] text-amber-300">{c.speed}x</span>
                            )}
                            {c.lut_preset !== 'none' && (
                              <span className="rounded bg-indigo-500/40 px-1 text-[8px] font-bold uppercase text-indigo-100">LUT</span>
                            )}
                            {c.transition_in && c.transition_in !== 'none' && (
                              <span className="rounded bg-cyan-500/35 px-1 text-[8px] font-semibold uppercase text-cyan-100">
                                FX
                              </span>
                            )}
                          </div>
                        </div>

                        {/* Keyframe Diamonds */}
                        {(c.keyframes || []).map((kf, ki) => (
                          <span
                            key={ki}
                            className="absolute bottom-1 z-10 h-1.5 w-1.5 rotate-45 bg-amber-400 shadow"
                            style={{ left: `${Math.max(5, Math.min(widthPx - 9, kf.time * zoomPxPerSec))}px` }}
                            title={`Keyframe @ ${kf.time}s (${kf.property}=${kf.value})`}
                          />
                        ))}

                        {/* Direct Edge Trim Handles (Left & Right) */}
                        {!track.locked && toolMode === 'select' && (
                          <>
                            <div
                              onMouseDown={(e) => handleTrimEdge(e, c, 'left')}
                              className="absolute top-0 bottom-0 left-0 z-20 w-1.5 cursor-ew-resize bg-white/0 transition group-hover:bg-white/35 hover:!bg-blue-400"
                              title="Drag left edge to trim clip start"
                            />
                            <div
                              onMouseDown={(e) => handleTrimEdge(e, c, 'right')}
                              className="absolute top-0 right-0 bottom-0 z-20 w-1.5 cursor-ew-resize bg-white/0 transition group-hover:bg-white/35 hover:!bg-blue-400"
                              title="Drag right edge to trim clip end"
                            />
                          </>
                        )}

                        {/* Live Razor Blade Line */}
                        {isRazorOnThis && razorHover && (
                          <div
                            className="pointer-events-none absolute top-0 bottom-0 z-30 w-0.5 bg-rose-400 shadow-[0_0_8px_rgba(244,63,94,0.9)]"
                            style={{ left: `${razorHover.pxInClip}px` }}
                          />
                        )}
                      </div>
                    );
                  })}
                </div>
              </div>
            );
          })}
        </div>
      </div>

      {/* Floating Edge Trim Readout */}
      {trimBadge && (
        <div
          style={{ left: trimBadge.x, top: trimBadge.y }}
          className="pointer-events-none fixed z-50 -translate-x-1/2 rounded-md border border-blue-400/50 bg-[#0B0E15]/95 px-2 py-0.5 font-mono text-[10px] font-bold text-blue-200 shadow-xl"
        >
          {trimBadge.label}
        </div>
      )}

      {/* Clip Right-Click Context Menu */}
      {contextMenu && (
        <div
          className="animate-studio-in fixed z-50 w-48 rounded-xl border border-white/15 bg-[#141923] p-1 text-xs shadow-2xl"
          style={{ left: Math.min(contextMenu.x, window.innerWidth - 205), top: Math.min(contextMenu.y, window.innerHeight - 170) }}
          onMouseLeave={() => setContextMenu(null)}
        >
          <button
            onClick={() => {
              onSplitClipAtTime(contextMenu.clip.id, playhead);
              setContextMenu(null);
            }}
            className="flex w-full items-center gap-2 rounded-lg px-2.5 py-1.5 text-left text-slate-200 hover:bg-blue-600 hover:text-white"
          >
            <Scissors className="h-3.5 w-3.5" /> Split at Playhead
          </button>
          <button
            onClick={() => {
              onDuplicateClip(contextMenu.clip);
              setContextMenu(null);
            }}
            className="flex w-full items-center gap-2 rounded-lg px-2.5 py-1.5 text-left text-slate-200 hover:bg-blue-600 hover:text-white"
          >
            <Copy className="h-3.5 w-3.5" /> Duplicate Clip
          </button>
          <button
            onClick={() => {
              onResetClipEffects(contextMenu.clip.id);
              setContextMenu(null);
            }}
            className="flex w-full items-center gap-2 rounded-lg px-2.5 py-1.5 text-left text-slate-200 hover:bg-blue-600 hover:text-white"
          >
            <RotateCcw className="h-3.5 w-3.5" /> Reset Color &amp; FX
          </button>
          <button
            onClick={() => {
              onDeleteClip(contextMenu.clip.id);
              setContextMenu(null);
            }}
            className="flex w-full items-center gap-2 rounded-lg px-2.5 py-1.5 text-left text-rose-300 hover:bg-rose-600 hover:text-white"
          >
            <Trash2 className="h-3.5 w-3.5" /> Delete Clip
          </button>
        </div>
      )}
    </div>
  );
};
