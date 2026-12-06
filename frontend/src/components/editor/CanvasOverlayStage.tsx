import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  ChevronLeft,
  ChevronRight,
  Columns,
  Copy,
  Eye,
  Maximize2,
  Pause,
  Play,
  Repeat,
  Scissors,
  ShieldCheck,
  Subtitles,
  Trash2,
  Volume2,
  VolumeX,
} from 'lucide-react';
import { TimelineClip, TimelineState, VideoRecord } from '../../types';
import { apiUrl } from '../../api/client';
import { clipDuration } from '../../utils/previewEffects';

export interface TranscriptSegment {
  id: number;
  start: number;
  end: number;
  text: string;
  words?: Array<{ word?: string; text?: string; start: number; end: number }>;
}

export interface ActiveCanvasOverlay {
  clip: TimelineClip;
  src: string;
  isImage: boolean;
}

interface CanvasOverlayStageProps {
  timeline: TimelineState;
  playhead: number;
  playing: boolean;
  totalDuration: number;
  selectedClip: TimelineClip | null;
  previewClip: TimelineClip | null;
  previewVideoObj?: VideoRecord;
  previewVideoId?: string;
  monitorMode: 'live' | 'rendered';
  renderedPreviewUrl: string | null;
  monitorSrc: string;
  liveVideoStyle: React.CSSProperties;
  activeOverlays: ActiveCanvasOverlay[];
  activeTitles: TimelineClip[];
  orderedVideoClips: TimelineClip[];
  subtitleSegments: TranscriptSegment[];
  beforeAfterRaw: boolean;
  showSafeZone: boolean;
  loadingProxy: boolean;
  renderingPreview: boolean;
  proxyBucketOffset: number;
  isLongWebmProxy: boolean;
  videoRef: React.RefObject<HTMLVideoElement | null>;
  brollVideoRef: React.RefObject<HTMLVideoElement | null>;
  onSetMonitorMode: (mode: 'live' | 'rendered') => void;
  onToggleBeforeAfter: () => void;
  onToggleSafeZone: () => void;
  onSetAspectRatio: (ar: '16:9' | '9:16' | '1:1' | '4:5') => void;
  onSeekPlayhead: (sec: number) => void;
  onStepFrame: (delta: number) => void;
  onSelectClip: (clipId: string) => void;
  onUpdateClipLocal: (clipId: string, patch: Partial<TimelineClip>, commit?: boolean) => void;
  onSplitAtPlayhead: () => void;
  onDuplicateSelected: () => void;
  onDeleteSelected: () => void;
  onTrimEdgeToPlayhead: (edge: 'in' | 'out') => void;
  onOpenPopout: () => void;
  onVideoLoadedData: (e: React.SyntheticEvent<HTMLVideoElement>) => void;
  onVideoCanPlay: () => void;
  onVideoError: () => void;
  onVideoTimeUpdate: (e: React.SyntheticEvent<HTMLVideoElement>) => void;
  onVideoPlay: () => void;
  onVideoPause: () => void;
}

function fmtTimecode(sec: number, fps = 30): string {
  const s = Math.max(0, sec);
  const mins = Math.floor(s / 60);
  const secs = Math.floor(s % 60);
  const frames = Math.floor((s - Math.floor(s)) * Math.max(1, fps)) % Math.max(1, Math.round(fps));
  return `${String(mins).padStart(2, '0')}:${String(secs).padStart(2, '0')}:${String(frames).padStart(2, '0')}`;
}

export const CanvasOverlayStage: React.FC<CanvasOverlayStageProps> = ({
  timeline,
  playhead,
  playing,
  totalDuration,
  selectedClip,
  previewClip,
  previewVideoObj,
  previewVideoId,
  monitorMode,
  renderedPreviewUrl,
  monitorSrc,
  liveVideoStyle,
  activeOverlays,
  activeTitles,
  orderedVideoClips,
  subtitleSegments,
  beforeAfterRaw,
  showSafeZone,
  loadingProxy,
  renderingPreview,
  videoRef,
  brollVideoRef,
  onSetMonitorMode,
  onToggleBeforeAfter,
  onToggleSafeZone,
  onSetAspectRatio,
  onSeekPlayhead,
  onStepFrame,
  onSelectClip,
  onUpdateClipLocal,
  onSplitAtPlayhead,
  onDuplicateSelected,
  onDeleteSelected,
  onTrimEdgeToPlayhead,
  onOpenPopout,
  onVideoLoadedData,
  onVideoCanPlay,
  onVideoError,
  onVideoTimeUpdate,
  onVideoPlay,
  onVideoPause,
}) => {
  const stageContainerRef = useRef<HTMLDivElement | null>(null);
  const canvasFrameRef = useRef<HTMLDivElement | null>(null);
  const rawCompareVideoRef = useRef<HTMLVideoElement | null>(null);

  const [monitorZoom, setMonitorZoom] = useState<number>(1);
  const [showLiveCaptions, setShowLiveCaptions] = useState<boolean>(true);
  const [wipePercent, setWipePercent] = useState<number>(50);
  const [draggingWipe, setDraggingWipe] = useState<boolean>(false);
  const [loopSelected, setLoopSelected] = useState<boolean>(false);
  const [monitorSpeed, setMonitorSpeed] = useState<number>(1);
  const [mutedPreview, setMutedPreview] = useState<boolean>(false);
  const [previewVolume, setPreviewVolume] = useState<number>(1);
  const [snapGuide, setSnapGuide] = useState<{ x: boolean; y: boolean }>({ x: false, y: false });
  const [hoverScrubTime, setHoverScrubTime] = useState<{ x: number; sec: number } | null>(null);

  // Sync raw comparison video cleanly when wipe mode is enabled
  useEffect(() => {
    const rv = rawCompareVideoRef.current;
    const mv = videoRef.current;
    if (!beforeAfterRaw || !rv || !mv) return;
    if (Math.abs(rv.currentTime - mv.currentTime) > 0.14) {
      rv.currentTime = mv.currentTime;
    }
    rv.playbackRate = mv.playbackRate;
    if (!mv.paused && rv.paused) rv.play().catch(() => {});
    else if (mv.paused && !rv.paused) rv.pause();
  }, [beforeAfterRaw, playhead, playing, monitorSrc]);

  // Apply monitor playback speed & volume multiplier
  useEffect(() => {
    const v = videoRef.current;
    if (!v) return;
    const clipSpeed = monitorMode === 'live' ? previewClip?.speed || 1 : 1;
    v.playbackRate = Math.max(0.25, Math.min(4, clipSpeed * monitorSpeed));
    const v1Muted = Boolean(timeline.tracks.find((t) => t.id === 'v1')?.muted);
    v.muted = mutedPreview || v1Muted;
    const baseVol = previewClip?.volume ?? 1;
    v.volume = Math.max(0, Math.min(1, baseVol * previewVolume));
  }, [monitorSpeed, mutedPreview, previewVolume, previewClip?.id, previewClip?.speed, previewClip?.volume, monitorMode, timeline.tracks]);

  // Loop inside selected clip when Loop is active
  useEffect(() => {
    if (!loopSelected || !playing || !selectedClip) return;
    const endT = selectedClip.timeline_start + clipDuration(selectedClip);
    if (playhead >= endT - 0.08) {
      onSeekPlayhead(selectedClip.timeline_start);
    }
  }, [loopSelected, playing, playhead, selectedClip]);

  // Drag-wipe handling
  useEffect(() => {
    if (!draggingWipe) return;
    const onMove = (e: MouseEvent) => {
      const rect = canvasFrameRef.current?.getBoundingClientRect();
      if (!rect) return;
      const pct = Math.max(5, Math.min(95, ((e.clientX - rect.left) / Math.max(rect.width, 1)) * 100));
      setWipePercent(Math.round(pct));
    };
    const onUp = () => setDraggingWipe(false);
    window.addEventListener('mousemove', onMove);
    window.addEventListener('mouseup', onUp);
    return () => {
      window.removeEventListener('mousemove', onMove);
      window.removeEventListener('mouseup', onUp);
    };
  }, [draggingWipe]);

  // Compute source timestamp for synced Whisper live captions preview
  const liveSubtitleCue = useMemo(() => {
    if (!showLiveCaptions || monitorMode !== 'live' || subtitleSegments.length === 0) return null;
    const srcTime = previewClip
      ? previewClip.source_start + Math.max(0, playhead - previewClip.timeline_start) * Math.max(previewClip.speed || 1, 0.25)
      : playhead;
    const seg = subtitleSegments.find((s) => srcTime >= s.start - 0.05 && srcTime <= s.end + 0.08);
    if (!seg || !seg.text) return null;
    const words = seg.text.trim().split(/\s+/).filter(Boolean);
    if (words.length === 0) return null;

    let activeWordIdx = 0;
    if (seg.words && seg.words.length > 0) {
      const found = seg.words.findIndex((w) => srcTime >= w.start - 0.05 && srcTime <= w.end + 0.08);
      activeWordIdx = found >= 0 ? found : Math.min(words.length - 1, Math.floor(((srcTime - seg.start) / Math.max(0.2, seg.end - seg.start)) * words.length));
    } else {
      const pct = Math.max(0, Math.min(0.999, (srcTime - seg.start) / Math.max(0.2, seg.end - seg.start)));
      activeWordIdx = Math.floor(pct * words.length);
    }
    const chunkSize = timeline.aspect_ratio === '9:16' ? 3 : 7;
    const chunkStart = Math.floor(activeWordIdx / chunkSize) * chunkSize;
    return {
      words: words.slice(chunkStart, chunkStart + chunkSize),
      activeLocalIdx: activeWordIdx - chunkStart,
    };
  }, [showLiveCaptions, monitorMode, subtitleSegments, previewClip, playhead, timeline.aspect_ratio]);

  // Direct Canvas Drag / Resize Handler for Overlays & Titles
  const startOverlayDrag = (e: React.MouseEvent, clip: TimelineClip, mode: 'move' | 'resize') => {
    e.preventDefault();
    e.stopPropagation();
    onSelectClip(clip.id);
    const frameRect = canvasFrameRef.current?.getBoundingClientRect();
    if (!frameRect) return;

    const startX = e.clientX;
    const startY = e.clientY;
    const ov = clip.overlay_style || { x: 0.65, y: 0.08, scale: 0.28, opacity: 1, border_radius: 12, pip_layout: 'pip' };
    const origX = Number(ov.x ?? 0.65);
    const origY = Number(ov.y ?? 0.08);
    const origScale = Number(ov.scale ?? 0.28);

    const onMove = (ev: MouseEvent) => {
      const dx = (ev.clientX - startX) / Math.max(frameRect.width, 1);
      const dy = (ev.clientY - startY) / Math.max(frameRect.height, 1);

      if (mode === 'resize') {
        const nextScale = Number(Math.max(0.1, Math.min(0.95, origScale + dx)).toFixed(3));
        onUpdateClipLocal(clip.id, { overlay_style: { ...ov, scale: nextScale } }, false);
        return;
      }

      if (clip.clip_type === 'text') {
        const curYMatch = String(clip.text_overlay?.y || 'h*0.14').match(/0\.\d+/);
        const origTxtY = curYMatch ? Number(curYMatch[0]) : 0.14;
        let nextTxtY = Math.max(0.06, Math.min(0.86, origTxtY + dy));
        const nearCenterY = Math.abs(nextTxtY - 0.5) < 0.03;
        if (nearCenterY) nextTxtY = 0.5;
        setSnapGuide({ x: false, y: nearCenterY });
        onUpdateClipLocal(
          clip.id,
          { text_overlay: { ...(clip.text_overlay || {}), y: `h*${nextTxtY.toFixed(2)}` } },
          false
        );
        return;
      }

      let nextX = Math.max(0, Math.min(0.92, origX + dx));
      let nextY = Math.max(0, Math.min(0.9, origY + dy));
      const centerTargetX = Math.max(0, 0.5 - origScale / 2);
      const snapX = Math.abs(nextX - centerTargetX) < 0.025;
      const snapY = Math.abs(nextY - 0.42) < 0.025;
      if (snapX) nextX = centerTargetX;
      if (snapY) nextY = 0.42;
      setSnapGuide({ x: snapX, y: snapY });

      onUpdateClipLocal(
        clip.id,
        {
          overlay_style: {
            ...ov,
            pip_layout: ov.pip_layout === 'fullscreen' ? 'pip' : ov.pip_layout || 'pip',
            x: Number(nextX.toFixed(3)),
            y: Number(nextY.toFixed(3)),
          },
        },
        false
      );
    };

    const onUp = (ev: MouseEvent) => {
      window.removeEventListener('mousemove', onMove);
      window.removeEventListener('mouseup', onUp);
      setSnapGuide({ x: false, y: false });
      const dx = (ev.clientX - startX) / Math.max(frameRect.width, 1);
      const dy = (ev.clientY - startY) / Math.max(frameRect.height, 1);
      if (mode === 'resize') {
        const nextScale = Number(Math.max(0.1, Math.min(0.95, origScale + dx)).toFixed(3));
        onUpdateClipLocal(clip.id, { overlay_style: { ...ov, scale: nextScale } }, true);
      } else if (clip.clip_type === 'text') {
        const curYMatch = String(clip.text_overlay?.y || 'h*0.14').match(/0\.\d+/);
        const origTxtY = curYMatch ? Number(curYMatch[0]) : 0.14;
        let nextTxtY = Math.max(0.06, Math.min(0.86, origTxtY + dy));
        if (Math.abs(nextTxtY - 0.5) < 0.03) nextTxtY = 0.5;
        onUpdateClipLocal(clip.id, { text_overlay: { ...(clip.text_overlay || {}), y: `h*${nextTxtY.toFixed(2)}` } }, true);
      } else {
        let nextX = Math.max(0, Math.min(0.92, origX + dx));
        let nextY = Math.max(0, Math.min(0.9, origY + dy));
        const centerTargetX = Math.max(0, 0.5 - origScale / 2);
        if (Math.abs(nextX - centerTargetX) < 0.025) nextX = centerTargetX;
        if (Math.abs(nextY - 0.42) < 0.025) nextY = 0.42;
        onUpdateClipLocal(
          clip.id,
          {
            overlay_style: {
              ...ov,
              pip_layout: ov.pip_layout === 'fullscreen' ? 'pip' : ov.pip_layout || 'pip',
              x: Number(nextX.toFixed(3)),
              y: Number(nextY.toFixed(3)),
            },
          },
          true
        );
      }
    };

    window.addEventListener('mousemove', onMove);
    window.addEventListener('mouseup', onUp);
  };

  // Render live styled subtitles preview class
  const subtitleBadgeStyle = useMemo(() => {
    const s = timeline.subtitle_style || 'highlight';
    if (s === 'fintalks_glow') {
      return { active: 'text-[#C4E22D] drop-shadow-[0_0_12px_rgba(196,226,45,0.6)] scale-105', base: 'text-white', wrap: 'bg-black/65 border border-[#C4E22D]/25' };
    }
    if (s === 'punchy') {
      return { active: 'text-emerald-300 scale-105', base: 'text-amber-300', wrap: 'bg-black/80 border border-amber-400/20' };
    }
    if (s === 'word_pop') {
      return { active: 'bg-sky-500 text-white px-1.5 rounded-md scale-110 shadow', base: 'text-white', wrap: 'bg-black/60' };
    }
    if (s === 'studio') {
      return { active: 'text-indigo-300', base: 'text-slate-100', wrap: 'bg-[#0B0E15]/85 border border-white/10' };
    }
    if (s === 'minimal') {
      return { active: 'text-white font-semibold', base: 'text-slate-200', wrap: 'bg-black/45' };
    }
    return { active: 'text-cyan-300 scale-105', base: 'text-white', wrap: 'bg-black/70 border border-white/10' };
  }, [timeline.subtitle_style]);

  const fps = timeline.fps || 30;
  const playheadPct = totalDuration > 0 ? Math.min(100, Math.max(0, (playhead / totalDuration) * 100)) : 0;

  return (
    <div ref={stageContainerRef} className="studio-card flex min-w-0 flex-1 flex-col overflow-hidden rounded-xl">
      {/* Monitor Top Utility Strip */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-white/[0.07] bg-[#0B0E15] px-3 py-1.5 text-[11px]">
        <div className="flex items-center gap-1">
          <div className="studio-well flex overflow-hidden rounded-lg p-0.5">
            {(['16:9', '9:16', '1:1', '4:5'] as const).map((ar) => (
              <button
                key={ar}
                onClick={() => onSetAspectRatio(ar)}
                className={`rounded-md px-2 py-0.5 text-[10px] font-semibold transition ${
                  timeline.aspect_ratio === ar ? 'bg-blue-600 text-white shadow' : 'text-slate-400 hover:text-white'
                }`}
              >
                {ar}
              </button>
            ))}
          </div>

          <div className="studio-well ml-1 flex overflow-hidden rounded-lg p-0.5">
            <button
              onClick={() => onSetMonitorMode('live')}
              className={`rounded-md px-2 py-0.5 text-[10px] font-medium transition ${
                monitorMode === 'live' ? 'bg-indigo-600 text-white' : 'text-slate-400 hover:text-white'
              }`}
            >
              Live Stage
            </button>
            <button
              onClick={() => renderedPreviewUrl && onSetMonitorMode('rendered')}
              disabled={!renderedPreviewUrl}
              className={`rounded-md px-2 py-0.5 text-[10px] font-medium transition disabled:opacity-40 ${
                monitorMode === 'rendered' ? 'bg-amber-600 text-white' : 'text-slate-400 hover:text-white'
              }`}
              title="Switch to FFmpeg rendered WebM proxy preview"
            >
              FFmpeg Proxy
            </button>
          </div>
        </div>

        <div className="flex items-center gap-1">
          <button
            onClick={onToggleBeforeAfter}
            className={`inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-[10px] font-medium transition ${
              beforeAfterRaw
                ? 'border-amber-500/60 bg-amber-500/20 text-amber-200'
                : 'border-white/[0.08] bg-[#141923] text-slate-300 hover:text-white'
            }`}
            title="Split-Screen Wipe: Before Raw vs Graded (Shortcut: B)"
          >
            <Columns className="h-3 w-3" /> {beforeAfterRaw ? 'Split Wipe ON' : 'Split Wipe'}
          </button>
          <button
            onClick={() => setShowLiveCaptions((s) => !s)}
            className={`inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-[10px] font-medium transition ${
              showLiveCaptions
                ? 'border-cyan-500/45 bg-cyan-500/15 text-cyan-200'
                : 'border-white/[0.08] bg-[#141923] text-slate-400 hover:text-white'
            }`}
            title="Preview Live Synced Captions on Canvas"
          >
            <Subtitles className="h-3 w-3" /> Captions
          </button>
          <button
            onClick={onToggleSafeZone}
            className={`inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-[10px] font-medium transition ${
              showSafeZone
                ? 'border-pink-500/50 bg-pink-500/15 text-pink-200'
                : 'border-white/[0.08] bg-[#141923] text-slate-300 hover:text-white'
            }`}
            title="Social Safe-Area Guides (Shortcut: G)"
          >
            <ShieldCheck className="h-3 w-3" /> Guides
          </button>
          <select
            value={monitorZoom}
            onChange={(e) => setMonitorZoom(Number(e.target.value))}
            className="studio-input rounded-md px-1.5 py-0.5 text-[10px]"
            title="Canvas Zoom"
          >
            <option value={0.75}>75%</option>
            <option value={1}>Fit</option>
            <option value={1.25}>125%</option>
            <option value={1.5}>150%</option>
          </select>
          <button
            onClick={() => stageContainerRef.current?.requestFullscreen?.().catch(() => {})}
            className="rounded-md border border-white/[0.08] bg-[#141923] p-1 text-slate-300 hover:text-white"
            title="Fullscreen Monitor"
          >
            <Maximize2 className="h-3 w-3" />
          </button>
          <button
            onClick={onOpenPopout}
            className="rounded-md border border-white/[0.08] bg-[#141923] px-2 py-0.5 text-[10px] text-slate-300 hover:text-white"
            title="Pop-out Live Cinema Window"
          >
            <Eye className="inline h-3 w-3" />
          </button>
        </div>
      </div>

      {/* Center Frameless Cinema Canvas Viewport */}
      <div className="studio-checkerboard relative flex min-h-0 flex-1 items-center justify-center overflow-hidden p-2">
        {(loadingProxy || renderingPreview) && (
          <div className="pointer-events-none absolute top-3 z-30 flex items-center gap-2 rounded-full border border-indigo-400/35 bg-[#0B0E15]/90 px-3.5 py-1.5 text-[11px] font-medium text-indigo-100 shadow-xl backdrop-blur-md">
            <span className="h-2 w-2 animate-ping rounded-full bg-indigo-400" />
            {renderingPreview ? 'Rendering FFmpeg Quick Preview...' : 'Building WebM Proxy Stream...'}
          </div>
        )}

        <div
          ref={canvasFrameRef}
          style={{ transform: `scale(${monitorZoom})`, transformOrigin: 'center center' }}
          className={`relative flex items-center justify-center overflow-hidden rounded-md bg-black shadow-[0_0_40px_rgba(0,0,0,0.85)] ring-1 ring-white/10 transition-transform ${
            timeline.aspect_ratio === '9:16'
              ? 'h-full max-h-full aspect-[9/16]'
              : timeline.aspect_ratio === '1:1'
                ? 'h-full max-h-full aspect-square'
                : timeline.aspect_ratio === '4:5'
                  ? 'h-full max-h-full aspect-[4/5]'
                  : 'max-h-full w-full max-w-full aspect-video'
          }`}
        >
          {previewVideoId ? (
            <>
              {/* Base Graded Video Layer */}
              <video
                ref={videoRef}
                key={monitorSrc}
                src={monitorSrc}
                poster={
                  previewVideoObj?.thumbnail_path
                    ? apiUrl(`/api/library/videos/${previewVideoId}/thumbnail?t=${encodeURIComponent(previewVideoObj.modified_at || '')}`)
                    : undefined
                }
                preload="auto"
                playsInline
                style={beforeAfterRaw ? liveVideoStyle : liveVideoStyle}
                onLoadedData={onVideoLoadedData}
                onCanPlay={onVideoCanPlay}
                onError={onVideoError}
                onTimeUpdate={onVideoTimeUpdate}
                onPlay={onVideoPlay}
                onPause={onVideoPause}
                onClick={() => {
                  const v = videoRef.current;
                  if (!v) return;
                  if (v.paused) v.play().catch(() => {});
                  else v.pause();
                }}
                className={`h-full w-full cursor-pointer ${
                  timeline.aspect_ratio === '9:16' || timeline.aspect_ratio === '1:1' ? 'object-cover' : 'object-contain'
                }`}
              />

              {/* Split-Screen Raw Before Comparison Layer */}
              {beforeAfterRaw && (
                <>
                  <video
                    ref={rawCompareVideoRef}
                    src={monitorSrc}
                    muted
                    playsInline
                    preload="auto"
                    style={{ clipPath: `inset(0 ${100 - wipePercent}% 0 0)` }}
                    className={`pointer-events-none absolute inset-0 h-full w-full ${
                      timeline.aspect_ratio === '9:16' || timeline.aspect_ratio === '1:1' ? 'object-cover' : 'object-contain'
                    }`}
                  />
                  <div
                    onMouseDown={(e) => {
                      e.preventDefault();
                      e.stopPropagation();
                      setDraggingWipe(true);
                    }}
                    style={{ left: `${wipePercent}%` }}
                    className="absolute top-0 bottom-0 z-30 -ml-0.5 w-0.5 cursor-ew-resize bg-amber-400 shadow-[0_0_12px_rgba(245,158,11,0.9)]"
                    title="Drag to compare Original Raw vs Edited"
                  >
                    <div className="absolute top-1/2 left-1/2 -translate-x-1/2 -translate-y-1/2 rounded-full border border-amber-300 bg-[#0B0E15]/95 px-2 py-1 text-[9px] font-bold tracking-wider whitespace-nowrap text-amber-200 shadow-lg">
                      RAW | EDIT
                    </div>
                  </div>
                </>
              )}
            </>
          ) : (
            <div className="px-6 text-center text-xs text-slate-500">
              Drop or click a clip from the Media Bin on the left to begin editing.
            </div>
          )}

          {/* Vignette Filter */}
          {monitorMode === 'live' && !beforeAfterRaw && (previewClip?.color?.vignette || 0) > 0.05 && (
            <div
              className="pointer-events-none absolute inset-0"
              style={{
                background: `radial-gradient(circle, transparent 48%, rgba(0,0,0,${Math.min(0.75, (previewClip?.color?.vignette || 0) * 0.9).toFixed(2)}) 100%)`,
              }}
            />
          )}

          {/* Center Snap Crosshairs while dragging overlays on canvas */}
          {snapGuide.x && <div className="pointer-events-none absolute top-0 bottom-0 left-1/2 z-30 w-px bg-violet-400/90" />}
          {snapGuide.y && <div className="pointer-events-none absolute top-1/2 right-0 left-0 z-30 h-px bg-violet-400/90" />}

          {/* Interactive Draggable/Resizable Multi-Layer B-Roll / PIP / Sticker / Logo / Motion Gfx Overlays */}
          {monitorMode === 'live' &&
            activeOverlays.map(({ clip: ovClip, src: ovSrc, isImage: isImg }, ovIdx) => {
              if (!ovSrc) return null;
              const isSelOv = selectedClip?.id === ovClip.id;
              const ov = ovClip.overlay_style;
              const isFull = !ov || ov.pip_layout === 'fullscreen';
              const stylePos: React.CSSProperties = !isFull
                ? {
                    left: `${Math.round((ov?.x ?? 0.65) * 100)}%`,
                    top: `${Math.round((ov?.y ?? 0.08) * 100)}%`,
                    width: `${Math.round((ov?.scale ?? 0.28) * 100)}%`,
                    opacity: ov?.opacity ?? 1,
                    borderRadius: `${ov?.border_radius ?? 14}px`,
                    transform: ov?.rotation ? `rotate(${ov.rotation}deg)` : undefined,
                  }
                : ovClip.text_overlay?.broll_kind === 'logo'
                  ? { top: '4%', right: '4%', width: '24%', borderRadius: '12px' }
                  : isImg
                    ? timeline.aspect_ratio === '9:16'
                      ? { top: '6%', left: '22%', width: '56%', borderRadius: '12px' }
                      : { top: '10%', right: '4%', width: '36%', borderRadius: '12px' }
                    : {};

              return (
                <div
                  key={ovClip.id}
                  onMouseDown={(e) => startOverlayDrag(e, ovClip, 'move')}
                  style={{ ...stylePos, zIndex: 15 + ovIdx }}
                  className={`group absolute cursor-move select-none ${
                    isFull && !isImg ? 'inset-0 h-full w-full' : ''
                  } ${isSelOv ? 'ring-2 ring-indigo-400 ring-offset-1 ring-offset-black' : 'hover:ring-1 hover:ring-white/40'}`}
                  title={`${ovClip.label} — Drag to reposition • Drag corner to resize`}
                >
                  {isImg ? (
                    <img
                      key={ovSrc}
                      src={ovSrc}
                      alt={ovClip.label}
                      draggable={false}
                      className="h-auto w-full rounded-[inherit] object-contain shadow-2xl"
                    />
                  ) : (
                    <video
                      ref={ovIdx === 0 ? brollVideoRef : undefined}
                      key={ovSrc}
                      src={ovSrc}
                      muted
                      loop
                      autoPlay={playing}
                      playsInline
                      className="h-full w-full rounded-[inherit] object-cover shadow-2xl"
                    />
                  )}
                  {isSelOv && !isFull && (
                    <div
                      onMouseDown={(e) => startOverlayDrag(e, ovClip, 'resize')}
                      className="absolute -right-1.5 -bottom-1.5 h-3.5 w-3.5 cursor-nwse-resize rounded-sm border-2 border-white bg-indigo-500 shadow"
                      title="Drag corner to resize"
                    />
                  )}
                </div>
              );
            })}

          {/* Interactive Draggable Titles / Headlines */}
          {monitorMode === 'live' &&
            activeTitles.map((t) => {
              const isSelTxt = selectedClip?.id === t.id;
              const yMatch = String(t.text_overlay?.y || 'h*0.14').match(/0\.\d+/);
              const topPct = yMatch ? Math.round(Number(yMatch[0]) * 100) : 14;
              return (
                <div
                  key={t.id}
                  onMouseDown={(e) => startOverlayDrag(e, t, 'move')}
                  className={`absolute right-4 left-4 z-20 cursor-ns-resize text-center font-bold select-none drop-shadow-[0_2px_10px_rgba(0,0,0,0.95)] ${
                    isSelTxt ? 'ring-1 ring-amber-400/70 rounded-lg py-0.5' : ''
                  }`}
                  style={{
                    top: `${topPct}%`,
                    color: t.text_overlay?.color || '#ffffff',
                    fontSize: `${Math.max(13, Math.round((t.text_overlay?.font_size || 56) * 0.34))}px`,
                  }}
                  title="Drag up/down to position headline"
                >
                  <span className="rounded-lg bg-black/70 px-3 py-1 backdrop-blur-sm">
                    {t.text_overlay?.text || t.label}
                  </span>
                </div>
              );
            })}

          {/* Real-Time Synced Word-Pop Captions Preview */}
          {liveSubtitleCue && (
            <div className="pointer-events-none absolute right-3 bottom-[12%] left-3 z-20 flex justify-center">
              <div className={`inline-flex flex-wrap items-center justify-center gap-1.5 rounded-xl px-3.5 py-1.5 text-center backdrop-blur-sm shadow-xl ${subtitleBadgeStyle.wrap}`}>
                {liveSubtitleCue.words.map((w, wi) => (
                  <span
                    key={`${w}-${wi}`}
                    className={`font-extrabold tracking-tight transition-transform duration-75 ${
                      timeline.aspect_ratio === '9:16' ? 'text-base' : 'text-sm'
                    } ${wi === liveSubtitleCue.activeLocalIdx ? subtitleBadgeStyle.active : subtitleBadgeStyle.base}`}
                  >
                    {w}
                  </span>
                ))}
              </div>
            </div>
          )}

          {/* Social Safe-Area Guides Overlay */}
          {showSafeZone && (
            <div className="pointer-events-none absolute inset-0 z-20">
              <div className="flex h-[10%] items-end justify-center border-b border-dashed border-pink-400/60 bg-pink-500/10 pb-0.5 text-[9px] font-bold uppercase tracking-wider text-pink-200">
                Top UI Header Margin
              </div>
              <div className="absolute top-[28%] right-0 bottom-[22%] flex w-[14%] items-center justify-center border-l border-dashed border-pink-400/60 bg-pink-500/10 text-[8px] font-bold uppercase [writing-mode:vertical-rl] text-pink-200">
                Action Rail
              </div>
              <div className="absolute right-0 bottom-0 left-0 flex h-[22%] items-start justify-center border-t border-dashed border-pink-400/60 bg-pink-500/15 pt-1 text-[9px] font-bold uppercase tracking-wider text-pink-200">
                Caption / Title Safe Area
              </div>
            </div>
          )}
        </div>
      </div>

      {/* Sleek Precision Scrubber + Transport Bar */}
      <div className="border-t border-white/[0.07] bg-[#0B0E15] px-3 py-2">
        {/* Interactive Scrubber with Cut Ticks & Hover Timecode */}
        <div
          className="group relative mb-2 flex h-4 cursor-pointer items-center select-none"
          onMouseMove={(e) => {
            const r = e.currentTarget.getBoundingClientRect();
            const frac = Math.max(0, Math.min(1, (e.clientX - r.left) / Math.max(r.width, 1)));
            setHoverScrubTime({ x: frac * 100, sec: frac * totalDuration });
            if (e.buttons === 1) onSeekPlayhead(frac * totalDuration);
          }}
          onMouseLeave={() => setHoverScrubTime(null)}
          onMouseDown={(e) => {
            const r = e.currentTarget.getBoundingClientRect();
            const frac = Math.max(0, Math.min(1, (e.clientX - r.left) / Math.max(r.width, 1)));
            onSeekPlayhead(frac * totalDuration);
          }}
        >
          <div className="relative h-1.5 w-full overflow-hidden rounded-full bg-white/10">
            <div className="h-full rounded-full bg-gradient-to-r from-blue-500 to-indigo-400" style={{ width: `${playheadPct}%` }} />
            {orderedVideoClips.slice(1).map((c) => {
              const p = totalDuration > 0 ? (c.timeline_start / totalDuration) * 100 : 0;
              return <span key={c.id} className="absolute top-0 bottom-0 w-0.5 bg-amber-400/70" style={{ left: `${p}%` }} />;
            })}
          </div>
          <div
            className="absolute top-1/2 h-3 w-3 -translate-x-1/2 -translate-y-1/2 rounded-full border-2 border-white bg-indigo-500 shadow shadow-indigo-900"
            style={{ left: `${playheadPct}%` }}
          />
          {hoverScrubTime && (
            <div
              style={{ left: `${hoverScrubTime.x}%` }}
              className="pointer-events-none absolute -top-6 -translate-x-1/2 rounded bg-[#141923] px-1.5 py-0.5 font-mono text-[10px] text-white ring-1 ring-white/15 shadow-lg"
            >
              {fmtTimecode(hoverScrubTime.sec, fps)}
            </div>
          )}
        </div>

        {/* Transport Controls & Quick Cut Actions */}
        <div className="flex flex-wrap items-center justify-between gap-2 text-[11px]">
          <div className="flex items-center gap-1.5">
            <button
              onClick={() => onStepFrame(-1)}
              className="rounded-md border border-white/[0.08] bg-[#141923] px-1.5 py-1 text-slate-300 hover:bg-[#1E2534] hover:text-white"
              title="Previous Frame (Left Arrow)"
            >
              <ChevronLeft className="h-3.5 w-3.5" />
            </button>
            <button
              onClick={() => {
                const v = videoRef.current;
                if (!v) return;
                if (v.paused) v.play().catch(() => {});
                else v.pause();
              }}
              className="flex h-7 w-9 items-center justify-center rounded-lg bg-gradient-to-r from-blue-600 to-indigo-600 text-white shadow shadow-indigo-950 hover:brightness-110"
              title="Play / Pause (Space)"
            >
              {playing ? <Pause className="h-3.5 w-3.5 fill-current" /> : <Play className="ml-0.5 h-3.5 w-3.5 fill-current" />}
            </button>
            <button
              onClick={() => onStepFrame(1)}
              className="rounded-md border border-white/[0.08] bg-[#141923] px-1.5 py-1 text-slate-300 hover:bg-[#1E2534] hover:text-white"
              title="Next Frame (Right Arrow)"
            >
              <ChevronRight className="h-3.5 w-3.5" />
            </button>

            <span className="ml-1 rounded-md border border-white/[0.06] bg-[#07090D] px-2 py-0.5 font-mono text-[11px] font-semibold text-indigo-200 tabular-nums">
              {fmtTimecode(playhead, fps)} <span className="text-slate-500">/ {fmtTimecode(totalDuration, fps)}</span>
            </span>

            <select
              value={monitorSpeed}
              onChange={(e) => setMonitorSpeed(Number(e.target.value))}
              className="studio-input rounded-md px-1.5 py-0.5 font-mono text-[10px]"
              title="Preview Playback Speed (J / L)"
            >
              <option value={0.5}>0.5x</option>
              <option value={1}>1.0x</option>
              <option value={1.25}>1.25x</option>
              <option value={1.5}>1.5x</option>
              <option value={2}>2.0x</option>
            </select>

            <button
              onClick={() => setLoopSelected((l) => !l)}
              className={`rounded-md border p-1 transition ${
                loopSelected ? 'border-indigo-500/50 bg-indigo-500/20 text-indigo-200' : 'border-white/[0.08] bg-[#141923] text-slate-400 hover:text-white'
              }`}
              title="Loop Selected Clip"
            >
              <Repeat className="h-3 w-3" />
            </button>

            <div className="hidden items-center gap-1 rounded-md border border-white/[0.07] bg-[#141923] px-1.5 py-0.5 sm:flex">
              <button onClick={() => setMutedPreview((m) => !m)} className="text-slate-300 hover:text-white" title="Mute Monitor Preview">
                {mutedPreview ? <VolumeX className="h-3.5 w-3.5 text-rose-400" /> : <Volume2 className="h-3.5 w-3.5 text-emerald-400" />}
              </button>
              <input
                type="range"
                min={0}
                max={1}
                step={0.05}
                value={mutedPreview ? 0 : previewVolume}
                onChange={(e) => {
                  setMutedPreview(false);
                  setPreviewVolume(Number(e.target.value));
                }}
                className="w-14"
                title="Monitor Preview Volume"
              />
            </div>
          </div>

          <div className="flex items-center gap-1">
            <button
              onClick={() => onTrimEdgeToPlayhead('in')}
              disabled={!selectedClip}
              className="rounded-md border border-white/[0.08] bg-[#141923] px-2 py-1 font-mono text-[10px] font-semibold text-slate-300 hover:bg-[#1E2534] hover:text-white disabled:opacity-35"
              title="Trim Selected Start Edge to Playhead (I)"
            >
              [ In
            </button>
            <button
              onClick={onSplitAtPlayhead}
              disabled={!selectedClip}
              className="inline-flex items-center gap-1 rounded-md border border-white/[0.08] bg-[#141923] px-2 py-1 text-[10px] font-medium text-slate-200 hover:bg-[#1E2534] disabled:opacity-35"
              title="Split at Playhead (S)"
            >
              <Scissors className="h-3 w-3 text-blue-400" /> Split
            </button>
            <button
              onClick={() => onTrimEdgeToPlayhead('out')}
              disabled={!selectedClip}
              className="rounded-md border border-white/[0.08] bg-[#141923] px-2 py-1 font-mono text-[10px] font-semibold text-slate-300 hover:bg-[#1E2534] hover:text-white disabled:opacity-35"
              title="Trim Selected End Edge to Playhead (O)"
            >
              Out ]
            </button>
            <button
              onClick={onDuplicateSelected}
              disabled={!selectedClip}
              className="rounded-md border border-white/[0.08] bg-[#141923] p-1 text-slate-300 hover:bg-[#1E2534] hover:text-white disabled:opacity-35"
              title="Duplicate Clip (Ctrl+D)"
            >
              <Copy className="h-3 w-3" />
            </button>
            <button
              onClick={onDeleteSelected}
              disabled={!selectedClip}
              className="rounded-md border border-rose-500/30 bg-rose-500/15 px-2 py-1 text-[10px] font-semibold text-rose-200 hover:bg-rose-500/25 disabled:opacity-35"
              title="Ripple Delete Selected (Delete)"
            >
              <Trash2 className="inline h-3 w-3" />
            </button>
          </div>
        </div>
      </div>
    </div>
  );
};
