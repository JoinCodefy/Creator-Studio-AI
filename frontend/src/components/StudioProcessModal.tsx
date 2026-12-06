import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Clock,
  Film,
  FolderOpen,
  Loader2,
  Minimize2,
  Pause,
  Play,
  Sparkles,
  Square,
  Volume2,
  VolumeX,
  X,
  XCircle,
} from 'lucide-react';
import { JobRecord, TimelineClip, VideoRecord } from '../types';
import { api, apiUrl, browserSupportsMp4Codec, formatBytes, formatEta } from '../api/client';
import { clipDuration as clipDur, computeClipLiveStyle } from '../utils/previewEffects';

export interface ProcessSpecItem {
  label: string;
  value: string;
  highlight?: boolean;
}

interface StudioProcessModalProps {
  open: boolean;
  title: string;
  subtitle?: string;
  job: JobRecord | null;
  isSyncBusy?: boolean;
  syncStage?: string;
  sourceVideo?: VideoRecord | null;
  previewVideoUrl?: string | null;
  liveCssFilter?: string;
  liveZoomScale?: number;
  liveTitleText?: string;
  aspectRatio?: '16:9' | '9:16' | '1:1' | '4:5';
  timelineClips?: TimelineClip[];
  brollClips?: TimelineClip[];
  textClips?: TimelineClip[];
  videosList?: VideoRecord[];
  initialPlayhead?: number;
  fallbackEtaSec?: number | null;
  specs: ProcessSpecItem[];
  stages?: string[];
  accent?: 'indigo' | 'emerald' | 'pink' | 'amber';
  primaryDoneLabel?: string;
  onPrimaryDone?: (job: JobRecord) => void;
  onCancel?: () => void;
  onClose: () => void;
}

const ACCENT_HEX: Record<string, { stroke: string; grad: string; pill: string; text: string }> = {
  indigo: {
    stroke: '#818cf8',
    grad: 'from-indigo-500 via-violet-500 to-cyan-400',
    pill: 'border-indigo-400/35 bg-indigo-500/20 text-indigo-200',
    text: 'text-indigo-300',
  },
  emerald: {
    stroke: '#34d399',
    grad: 'from-emerald-500 via-teal-400 to-cyan-400',
    pill: 'border-emerald-400/35 bg-emerald-500/20 text-emerald-200',
    text: 'text-emerald-300',
  },
  pink: {
    stroke: '#f472b6',
    grad: 'from-pink-500 via-rose-500 to-indigo-500',
    pill: 'border-pink-400/35 bg-pink-500/20 text-pink-200',
    text: 'text-pink-300',
  },
  amber: {
    stroke: '#fbbf24',
    grad: 'from-amber-500 via-orange-400 to-rose-500',
    pill: 'border-amber-400/35 bg-amber-500/20 text-amber-200',
    text: 'text-amber-300',
  },
};

export const StudioProcessModal: React.FC<StudioProcessModalProps> = ({
  open,
  title,
  subtitle,
  job,
  isSyncBusy = false,
  syncStage,
  sourceVideo,
  previewVideoUrl,
  liveCssFilter,
  liveZoomScale = 1,
  liveTitleText,
  aspectRatio = '16:9',
  timelineClips,
  brollClips,
  textClips,
  videosList,
  initialPlayhead = 0,
  fallbackEtaSec,
  specs,
  stages = ['Analyze & Probe Media', 'Process AI / Effects', 'Encode & Optimize', 'Quality Check & Index'],
  accent = 'indigo',
  primaryDoneLabel,
  onPrimaryDone,
  onCancel,
  onClose,
}) => {
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const brollVideoRef = useRef<HTMLVideoElement | null>(null);
  const pendingSeekRef = useRef<number | null>(null);
  const resumePlayRef = useRef(false);
  const liveObjUrlRef = useRef<string | null>(null);

  const [playing, setPlaying] = useState(false);
  const [curTime, setCurTime] = useState(0);
  const [timelinePlayhead, setTimelinePlayhead] = useState(initialPlayhead);
  const [forceProxy, setForceProxy] = useState(false);
  const [bucketOffset, setBucketOffset] = useState(0);
  const [liveFrameSrc, setLiveFrameSrc] = useState<string | null>(null);
  const [liveFrameCount, setLiveFrameCount] = useState(0);
  const [previewFeedMode, setPreviewFeedMode] = useState<'video' | 'encoder'>('video');
  const [streamFailed, setStreamFailed] = useState(false);
  const [muted, setMuted] = useState(false);
  const [displayPct, setDisplayPct] = useState(0);
  const [liveElapsedSec, setLiveElapsedSec] = useState(0);
  const syncStartRef = useRef<number | null>(null);
  const lastBackendPctRef = useRef<{ pct: number; ts: number }>({ pct: 0, ts: Date.now() });

  const completedVideo: VideoRecord | null = useMemo(() => {
    if (job?.status !== 'completed') return null;
    if (job.result?.video?.id) return job.result.video as VideoRecord;
    if (Array.isArray(job.result?.rendered_shorts) && job.result.rendered_shorts[0]?.id) {
      return job.result.rendered_shorts[0] as VideoRecord;
    }
    return null;
  }, [job]);

  const effectiveTimelineClips = useMemo(() => {
    if (timelineClips && timelineClips.length > 0) {
      return timelineClips.slice().sort((a, b) => a.timeline_start - b.timeline_start);
    }
    if (Array.isArray(job?.result?.preview_clips) && job.result.preview_clips.length > 0) {
      return (job.result.preview_clips as TimelineClip[])
        .filter((c) => c.track_id === 'v1' || c.clip_type === 'video')
        .slice()
        .sort((a, b) => a.timeline_start - b.timeline_start);
    }
    if (job?.status === 'completed' && Array.isArray(job.result?.project?.timeline?.clips)) {
      return (job.result.project.timeline.clips as TimelineClip[])
        .filter((c) => c.track_id === 'v1' || c.clip_type === 'video')
        .slice()
        .sort((a, b) => a.timeline_start - b.timeline_start);
    }
    return [];
  }, [timelineClips, job?.status, job?.result]);

  const effectiveBrollClips = useMemo(() => {
    if (brollClips && brollClips.length > 0) return brollClips;
    if (Array.isArray(job?.result?.preview_clips)) {
      return (job.result.preview_clips as TimelineClip[]).filter((c) => c.clip_type === 'broll' || c.track_id === 'v2');
    }
    return [];
  }, [brollClips, job?.result]);

  const effectiveTextClips = useMemo(() => {
    if (textClips && textClips.length > 0) return textClips;
    if (Array.isArray(job?.result?.preview_clips)) {
      return (job.result.preview_clips as TimelineClip[]).filter((c) => c.clip_type === 'text' || c.track_id === 's1');
    }
    return [];
  }, [textClips, job?.result]);

  const effectiveAspect = (job?.result?.preview_aspect as '16:9' | '9:16' | '1:1' | '4:5' | undefined) || aspectRatio;

  const isTimelinePlayback = Boolean(!completedVideo && !previewVideoUrl && effectiveTimelineClips.length > 0);

  const activeTlClip = useMemo(() => {
    if (!isTimelinePlayback) return null;
    return (
      effectiveTimelineClips.find(
        (c) => timelinePlayhead >= c.timeline_start && timelinePlayhead < c.timeline_start + clipDur(c) - 0.001
      ) ||
      effectiveTimelineClips.find((c) => timelinePlayhead <= c.timeline_start + clipDur(c)) ||
      effectiveTimelineClips[0] ||
      null
    );
  }, [isTimelinePlayback, effectiveTimelineClips, timelinePlayhead]);

  const totalEditedDuration = useMemo(() => {
    if (!isTimelinePlayback) return 0;
    return effectiveTimelineClips.reduce((acc, c) => Math.max(acc, c.timeline_start + clipDur(c)), 0);
  }, [isTimelinePlayback, effectiveTimelineClips]);

  const activeModalBroll = useMemo(() => {
    if (!isTimelinePlayback || !effectiveBrollClips.length) return null;
    return (
      effectiveBrollClips.find(
        (c) => timelinePlayhead >= c.timeline_start && timelinePlayhead <= c.timeline_start + clipDur(c)
      ) || null
    );
  }, [isTimelinePlayback, effectiveBrollClips, timelinePlayhead]);

  const activeModalTitles = useMemo(() => {
    if (!isTimelinePlayback) return [];
    const fromTextTrack = effectiveTextClips.filter(
      (c) => timelinePlayhead >= c.timeline_start && timelinePlayhead <= c.timeline_start + clipDur(c)
    );
    if (fromTextTrack.length > 0) return fromTextTrack;
    if (activeTlClip?.text_overlay?.text) return [activeTlClip];
    return [];
  }, [isTimelinePlayback, effectiveTextClips, timelinePlayhead, activeTlClip]);

  const activeMediaVideo: VideoRecord | null = useMemo(() => {
    if (completedVideo) return completedVideo;
    if (job?.result?.preview_video?.id) return job.result.preview_video as VideoRecord;
    if (activeTlClip?.video_id && videosList?.length) {
      const match = videosList.find((v) => v.id === activeTlClip.video_id);
      if (match) return match;
    }
    return sourceVideo || null;
  }, [completedVideo, job?.result?.preview_video, activeTlClip?.video_id, videosList, sourceVideo]);

  useEffect(() => {
    if (!open) return;
    setPreviewFeedMode('video');
    setStreamFailed(false);
    if (completedVideo?.id || previewVideoUrl) {
      setMuted(false);
      if (videoRef.current) {
        videoRef.current.muted = false;
        videoRef.current.volume = 1.0;
      }
    }
    const initPh = initialPlayhead || 0;
    setTimelinePlayhead(initPh);
    setPlaying(false);
    if (effectiveTimelineClips.length > 0 && !completedVideo && !previewVideoUrl) {
      const c0 =
        effectiveTimelineClips.find((c) => initPh >= c.timeline_start && initPh <= c.timeline_start + clipDur(c)) ||
        effectiveTimelineClips[0];
      const srcT = c0.source_start + Math.max(0, initPh - c0.timeline_start) * Math.max(c0.speed || 1, 0.25);
      pendingSeekRef.current = srcT;
      setCurTime(initPh);
    } else {
      pendingSeekRef.current = null;
      setCurTime(0);
    }
  }, [open, job?.id, initialPlayhead, activeMediaVideo?.id, completedVideo?.id]);

  useEffect(() => {
    if (!open) {
      setDisplayPct(0);
      setLiveElapsedSec(0);
      syncStartRef.current = null;
      return;
    }
    setDisplayPct((prev) => (job?.id ? Math.min(prev, Math.round(job.progress || 0)) : 0));
    lastBackendPctRef.current = { pct: job?.progress || 0, ts: Date.now() };
  }, [open, job?.id]);

  useEffect(() => {
    if (job?.progress !== undefined && job.progress > lastBackendPctRef.current.pct + 0.1) {
      lastBackendPctRef.current = { pct: job.progress, ts: Date.now() };
    }
  }, [job?.progress]);

  // Smooth 1, 2, 3, 4 ... 100% monotonic counter & live elapsed ticker
  const modalIsRunning = isSyncBusy || Boolean(job && (job.status === 'queued' || job.status === 'running'));
  const modalIsDone = !isSyncBusy && (job?.status === 'completed' || (!job && Boolean(previewVideoUrl)));

  useEffect(() => {
    if (!open) return;
    if (isSyncBusy && syncStartRef.current === null) {
      syncStartRef.current = Date.now();
    } else if (!isSyncBusy) {
      syncStartRef.current = null;
    }

    const startWall = Date.now();
    const timer = setInterval(() => {
      if (modalIsDone) {
        setDisplayPct((prev) => (prev >= 100 ? 100 : Math.min(100, prev + Math.max(2, Math.ceil((100 - prev) * 0.45)))));
        return;
      }
      if (!modalIsRunning) return;

      const syncElapsed = syncStartRef.current ? (Date.now() - syncStartRef.current) / 1000 : (Date.now() - startWall) / 1000;
      const targetPct = isSyncBusy
        ? Math.min(95, Math.max(2, Math.round(1 + (syncElapsed / Math.max(4, fallbackEtaSec || 10)) * 93)))
        : Math.min(99, Math.max(1, job?.progress || 1));

      setDisplayPct((prev) => {
        if (prev < targetPct) {
          const gap = targetPct - prev;
          const step = gap > 14 ? 2 : 1;
          return Math.min(targetPct, prev + step);
        }
        const staleMs = Date.now() - lastBackendPctRef.current.ts;
        const driftCeiling = Math.min(94, Math.floor(targetPct + 4));
        if (!isSyncBusy && staleMs > 1200 && prev < driftCeiling && Math.round(staleMs / 750) % 2 === 0) {
          return Math.min(driftCeiling, prev + 1);
        }
        return prev;
      });
    }, 45);

    const secTimer = setInterval(() => {
      if (modalIsRunning) {
        setLiveElapsedSec((s) => s + 1);
      }
    }, 1000);

    return () => {
      clearInterval(timer);
      clearInterval(secTimer);
    };
  }, [open, modalIsRunning, modalIsDone, isSyncBusy, job?.progress, fallbackEtaSec]);

  useEffect(() => {
    if (!activeMediaVideo) return;
    const needsProxy = !browserSupportsMp4Codec(activeMediaVideo.codec || 'h264');
    setForceProxy(needsProxy);
    const isLong = needsProxy && (activeMediaVideo.duration || 0) > 80;
    const initSrc = pendingSeekRef.current ?? (activeTlClip?.source_start || 0);
    setBucketOffset(isLong ? Math.floor(Math.max(0, initSrc) / 60) * 60 : 0);
  }, [activeMediaVideo?.id, activeMediaVideo?.codec]);

  // Fallback single-frame poller only if MJPEG live-stream fails
  const jobIsActive = Boolean(job && (job.status === 'queued' || job.status === 'running'));
  useEffect(() => {
    if (!open || !job?.id || !jobIsActive || !streamFailed) {
      if (!jobIsActive && (completedVideo || previewVideoUrl || isTimelinePlayback)) {
        if (liveObjUrlRef.current) {
          URL.revokeObjectURL(liveObjUrlRef.current);
          liveObjUrlRef.current = null;
        }
        setLiveFrameSrc(null);
      }
      return;
    }

    let cancelled = false;
    setLiveFrameCount(0);

    const pullFrame = async () => {
      try {
        const resp = await fetch(apiUrl(`/api/system/jobs/${job.id}/live-frame?t=${Date.now()}`), { cache: 'no-store' });
        if (cancelled) return;
        if (resp.status === 200) {
          const blob = await resp.blob();
          if (cancelled || blob.size < 100) return;
          const nextUrl = URL.createObjectURL(blob);
          const prevUrl = liveObjUrlRef.current;
          liveObjUrlRef.current = nextUrl;
          setLiveFrameSrc(nextUrl);
          setLiveFrameCount((n) => n + 1);
          if (prevUrl) {
            setTimeout(() => URL.revokeObjectURL(prevUrl), 400);
          }
        }
      } catch {
        // Retry cleanly on next tick
      }
    };

    pullFrame();
    const timer = setInterval(pullFrame, 250);
    return () => {
      cancelled = true;
      clearInterval(timer);
    };
  }, [open, job?.id, jobIsActive, streamFailed, completedVideo?.id, previewVideoUrl, isTimelinePlayback]);

  useEffect(() => {
    return () => {
      if (liveObjUrlRef.current) {
        URL.revokeObjectURL(liveObjUrlRef.current);
        liveObjUrlRef.current = null;
      }
    };
  }, []);

  useEffect(() => {
    const bv = brollVideoRef.current;
    if (!bv || !activeModalBroll || !isTimelinePlayback) return;
    const t =
      activeModalBroll.source_start +
      Math.max(0, timelinePlayhead - activeModalBroll.timeline_start) * Math.max(activeModalBroll.speed || 1, 0.25);
    if (bv.readyState >= 1 && Math.abs(bv.currentTime - t) > 0.35) {
      bv.currentTime = Math.max(0, t);
    }
    if (playing && bv.paused) bv.play().catch(() => {});
    else if (!playing && !bv.paused) bv.pause();
  }, [activeModalBroll?.id, timelinePlayhead, playing, isTimelinePlayback]);

  const videoSrc = useMemo(() => {
    if (previewVideoUrl && !completedVideo) return previewVideoUrl;
    if (!activeMediaVideo?.id) return '';
    return apiUrl(
      forceProxy
        ? bucketOffset > 0
          ? `/api/library/videos/${activeMediaVideo.id}/preview-webm?start=${bucketOffset}`
          : `/api/library/videos/${activeMediaVideo.id}/preview-webm`
        : `/api/library/videos/${activeMediaVideo.id}/stream`
    );
  }, [previewVideoUrl, completedVideo, activeMediaVideo?.id, forceProxy, bucketOffset]);

  const modalBrollVideoObj = activeModalBroll && videosList?.find((v) => v.id === activeModalBroll.video_id);
  const brollModalProxy = modalBrollVideoObj ? !browserSupportsMp4Codec(modalBrollVideoObj.codec || 'h264') : false;
  const modalBrollIsImage = Boolean(
    activeModalBroll?.source_path && /\.(png|jpe?g|webp)$/i.test(activeModalBroll.source_path)
  );
  const modalBrollSrc = activeModalBroll
    ? apiUrl(
        modalBrollIsImage
          ? `/api/projects/broll-asset?path=${encodeURIComponent(activeModalBroll.source_path)}`
          : activeModalBroll.video_id
            ? `/api/library/videos/${activeModalBroll.video_id}/${brollModalProxy ? 'preview-webm' : 'stream'}`
            : ''
      )
    : '';

  const computedLiveStyle = useMemo<React.CSSProperties>(() => {
    if (completedVideo || previewVideoUrl) return {};
    if (activeTlClip) {
      return computeClipLiveStyle(activeTlClip, timelinePlayhead);
    }
    return {
      filter: liveCssFilter || undefined,
      transform: `scale(${liveZoomScale})`,
      transition: 'filter 120ms linear, transform 150ms linear',
    };
  }, [completedVideo, previewVideoUrl, activeTlClip, timelinePlayhead, liveCssFilter, liveZoomScale]);

  if (!open) return null;

  const isRunning = isSyncBusy || Boolean(job && (job.status === 'queued' || job.status === 'running'));
  const isDone = !isSyncBusy && (job?.status === 'completed' || (!job && Boolean(previewVideoUrl)));
  const isFailed = job?.status === 'failed' || job?.status === 'cancelled';

  const pct = Math.min(100, Math.max(isDone ? 100 : 1, Math.round(displayPct)));
  const statusLabel = isSyncBusy ? 'RENDERING PREVIEW' : job ? job.status.toUpperCase() : previewVideoUrl ? 'READY' : 'IDLE';
  const stageText = syncStage || job?.stage || (previewVideoUrl ? 'FFmpeg preview rendered' : 'Ready');
  const shownElapsedSec = Math.max(job?.result?.elapsed_seconds ?? 0, isRunning ? liveElapsedSec : 0);

  const theme = ACCENT_HEX[accent] || ACCENT_HEX.indigo;

  const posterUrl = activeMediaVideo?.thumbnail_path
    ? apiUrl(`/api/library/videos/${activeMediaVideo.id}/thumbnail?t=${encodeURIComponent(activeMediaVideo.modified_at || '')}`)
    : undefined;

  const showLiveFxOverlay = !completedVideo && !previewVideoUrl;
  const finalSpecs: ProcessSpecItem[] = [...specs];
  if (completedVideo) {
    finalSpecs.push(
      { label: 'Output Resolution', value: `${completedVideo.width}×${completedVideo.height}`, highlight: true },
      { label: 'Export File Size', value: formatBytes(completedVideo.file_size), highlight: true }
    );
  }

  const stepFrame = (delta: number) => {
    const v = videoRef.current;
    if (!v) return;
    v.pause();
    setPlaying(false);
    const fps = activeMediaVideo?.fps || 30;
    v.currentTime = Math.max(0, v.currentTime + delta / Math.max(fps, 1));
  };

  const encoderStreamUrl =
    isRunning && job?.id && !streamFailed ? apiUrl(`/api/system/jobs/${job.id}/live-stream?v=${job.id}`) : liveFrameSrc;
  const hasPlayableVideo = Boolean(completedVideo || previewVideoUrl || videoSrc);
  const showingLiveRenderFeed = Boolean(
    encoderStreamUrl && ((previewFeedMode === 'encoder' && isRunning) || !hasPlayableVideo)
  );
  const isLongProxyModal = forceProxy && (activeMediaVideo?.duration || 0) > 80;
  const displayedTitleText =
    activeModalTitles[0]?.text_overlay?.text || activeModalTitles[0]?.label || liveTitleText;
  const shownTime = isTimelinePlayback ? timelinePlayhead : curTime;
  const shownTotal = isTimelinePlayback ? totalEditedDuration : activeMediaVideo?.duration || 0;

  const ringRadius = 26;
  const ringCircumference = 2 * Math.PI * ringRadius;
  const ringOffset = ringCircumference * (1 - pct / 100);

  const stageStepIdx = Math.min(
    stages.length - 1,
    isDone ? stages.length : Math.floor((pct / 100) * stages.length)
  );

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/85 p-4 backdrop-blur-md">
      <div className="studio-card relative grid w-full max-w-5xl overflow-hidden rounded-3xl border border-white/[0.12] shadow-[0_24px_90px_rgba(0,0,0,0.85)] lg:grid-cols-12">
        {/* LEFT COLUMN: Live Editing / Export Preview Stage */}
        <div className="flex flex-col justify-between border-b border-white/[0.08] bg-[#05070c] p-5 lg:col-span-6 lg:border-r lg:border-b-0">
          <div className="mb-3 flex items-center justify-between gap-2 text-xs">
            <div className="flex items-center gap-2">
              <span
                className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[10px] font-bold uppercase tracking-wider ${
                  isDone ? 'border-emerald-400/40 bg-emerald-500/20 text-emerald-200' : theme.pill
                }`}
              >
                <span className={`h-1.5 w-1.5 rounded-full ${isRunning ? 'animate-ping bg-current' : 'bg-current'}`} />
                {completedVideo
                  ? 'Exported Output Ready'
                  : showingLiveRenderFeed
                    ? `Live Render Feed${liveFrameCount > 0 ? ` • #${liveFrameCount}` : ''}`
                    : previewVideoUrl
                      ? 'FFmpeg Preview'
                      : 'Live Edited Preview'}
              </span>
              {activeMediaVideo && (
                <span className="font-mono text-[11px] text-slate-400">
                  {effectiveAspect} • {activeMediaVideo.width}×{activeMediaVideo.height}
                </span>
              )}
            </div>
            <div className="flex items-center gap-1.5">
              {isRunning && hasPlayableVideo && encoderStreamUrl && (
                <button
                  onClick={() => setPreviewFeedMode((m) => (m === 'video' ? 'encoder' : 'video'))}
                  className="rounded-lg border border-white/15 bg-white/5 px-2 py-0.5 text-[10px] font-semibold text-slate-200 hover:bg-white/10"
                  title="Switch between smooth 30fps edited video and live FFmpeg encoder tap"
                >
                  {previewFeedMode === 'encoder' ? 'Watch Smooth Video' : 'Live Render Feed'}
                </button>
              )}
              {forceProxy && videoSrc && !showingLiveRenderFeed && (
                <span className="rounded-md border border-white/10 bg-white/5 px-2 py-0.5 text-[10px] text-slate-400">
                  WebM Proxy
                </span>
              )}
            </div>
          </div>

          <div className="relative flex h-[340px] items-center justify-center overflow-hidden rounded-2xl border border-white/[0.08] bg-black">
            <div
              className={`relative flex items-center justify-center overflow-hidden bg-black ${
                effectiveAspect === '9:16'
                  ? 'h-full aspect-[9/16] border-x border-white/15'
                  : effectiveAspect === '1:1'
                    ? 'h-full aspect-square border-x border-white/15'
                    : 'h-full w-full'
              }`}
            >
              {showingLiveRenderFeed && encoderStreamUrl ? (
                <img
                  src={encoderStreamUrl}
                  alt="Live edited output frame"
                  onError={() => setStreamFailed(true)}
                  className={`h-full w-full ${effectiveAspect === '9:16' || effectiveAspect === '1:1' ? 'object-cover' : 'object-contain'}`}
                />
              ) : videoSrc ? (
                <video
                  ref={videoRef}
                  key={videoSrc}
                  src={videoSrc}
                  poster={posterUrl}
                  preload="auto"
                  muted={muted}
                  controls
                  style={showLiveFxOverlay ? computedLiveStyle : undefined}
                  onLoadedData={(e) => {
                    const v = e.currentTarget;
                    if (completedVideo || previewVideoUrl) {
                      v.muted = false;
                      v.volume = 1.0;
                      setMuted(false);
                      return;
                    }
                    if (isTimelinePlayback && activeTlClip) {
                      const targetSrc =
                        pendingSeekRef.current !== null
                          ? pendingSeekRef.current
                          : activeTlClip.source_start +
                            Math.max(0, timelinePlayhead - activeTlClip.timeline_start) * Math.max(activeTlClip.speed || 1, 0.25);
                      pendingSeekRef.current = null;
                      const localTarget = Math.max(0, targetSrc - bucketOffset);
                      if (Math.abs(v.currentTime - localTarget) > 0.18) {
                        v.currentTime = localTarget;
                      }
                      v.playbackRate = Math.max(0.25, Math.min(4.0, activeTlClip.speed || 1));
                    }
                    // Smoothly auto-play edited preview while background rendering runs
                    if (isRunning || isTimelinePlayback || resumePlayRef.current) {
                      resumePlayRef.current = false;
                      const p = v.play();
                      if (p && typeof p.catch === 'function') {
                        p.catch(() => {
                          v.muted = true;
                          setMuted(true);
                          v.play().catch(() => {});
                        });
                      }
                    }
                  }}
                  onError={() => {
                    if (!forceProxy && activeMediaVideo?.id) {
                      setForceProxy(true);
                    }
                  }}
                  onTimeUpdate={(e) => {
                    const v = e.currentTarget;
                    const vidT = v.currentTime + (completedVideo || previewVideoUrl ? 0 : bucketOffset);
                    if (!isTimelinePlayback || !activeTlClip || completedVideo || previewVideoUrl) {
                      setCurTime(v.currentTime);
                      if (isRunning && !v.paused && v.duration && v.currentTime >= v.duration - 0.12) {
                        v.currentTime = 0;
                      }
                      return;
                    }
                    if (!v.paused && vidT < activeTlClip.source_start - 0.18) {
                      v.currentTime = Math.max(0, activeTlClip.source_start - bucketOffset);
                      return;
                    }
                    if (!v.paused && vidT >= activeTlClip.source_end - 0.05) {
                      const idx = effectiveTimelineClips.findIndex((c) => c.id === activeTlClip.id);
                      const nextClip = idx >= 0 ? effectiveTimelineClips[idx + 1] : undefined;
                      if (nextClip) {
                        setTimelinePlayhead(nextClip.timeline_start);
                        const nextSrc = nextClip.source_start;
                        const nextBucket = isLongProxyModal ? Math.floor(Math.max(0, nextSrc) / 60) * 60 : 0;
                        if (nextClip.video_id === activeTlClip.video_id && nextBucket === bucketOffset) {
                          v.playbackRate = Math.max(0.25, Math.min(4.0, nextClip.speed || 1));
                          v.currentTime = Math.max(0, nextSrc - bucketOffset);
                        } else {
                          pendingSeekRef.current = nextSrc;
                          resumePlayRef.current = true;
                          if (nextClip.video_id === activeTlClip.video_id) {
                            setBucketOffset(nextBucket);
                          }
                        }
                      } else if (isRunning) {
                        const c0 = effectiveTimelineClips[0];
                        if (c0) {
                          setTimelinePlayhead(0);
                          const c0Bucket = isLongProxyModal ? Math.floor(Math.max(0, c0.source_start) / 60) * 60 : 0;
                          if (c0.video_id === activeTlClip.video_id && c0Bucket === bucketOffset) {
                            v.playbackRate = Math.max(0.25, Math.min(4.0, c0.speed || 1));
                            v.currentTime = Math.max(0, c0.source_start - bucketOffset);
                          } else {
                            pendingSeekRef.current = c0.source_start;
                            resumePlayRef.current = true;
                            if (c0.video_id === activeTlClip.video_id) {
                              setBucketOffset(c0Bucket);
                            }
                          }
                        }
                      } else {
                        v.pause();
                        setTimelinePlayhead(activeTlClip.timeline_start + clipDur(activeTlClip));
                      }
                      return;
                    }
                    if (!v.paused && isLongProxyModal && v.currentTime >= 59.0) {
                      const nextStart = bucketOffset + 60;
                      pendingSeekRef.current = nextStart;
                      resumePlayRef.current = true;
                      setBucketOffset(nextStart);
                      return;
                    }
                    const rel = Math.max(0, (vidT - activeTlClip.source_start) / Math.max(activeTlClip.speed || 1, 0.25));
                    setTimelinePlayhead(Math.min(activeTlClip.timeline_start + clipDur(activeTlClip), activeTlClip.timeline_start + rel));
                  }}
                  onPlay={() => {
                    const v = videoRef.current;
                    if (v && isTimelinePlayback && activeTlClip) {
                      const curSrc = v.currentTime + bucketOffset;
                      if (curSrc < activeTlClip.source_start - 0.15 || curSrc >= activeTlClip.source_end - 0.05) {
                        v.currentTime = Math.max(0, activeTlClip.source_start - bucketOffset);
                      }
                    }
                    setPlaying(true);
                  }}
                  onPause={() => setPlaying(false)}
                  className={`h-full w-full ${
                    effectiveAspect === '9:16' || effectiveAspect === '1:1' ? 'object-cover' : 'object-contain'
                  }`}
                />
              ) : posterUrl ? (
                <img
                  src={posterUrl}
                  alt="Preview frame"
                  className={`h-full w-full ${effectiveAspect === '9:16' || effectiveAspect === '1:1' ? 'object-cover' : 'object-contain'}`}
                />
              ) : (
                <div className="flex flex-col items-center gap-2 text-slate-500 text-xs">
                  <Film className="h-10 w-10 text-slate-700" />
                  <span>{isRunning ? 'Preparing live edited video stream...' : 'Preview stage ready'}</span>
                </div>
              )}

              {!showingLiveRenderFeed && isTimelinePlayback && activeModalBroll && modalBrollSrc && (
                modalBrollIsImage ? (
                  <img
                    key={modalBrollSrc}
                    src={modalBrollSrc}
                    alt={activeModalBroll.label}
                    className={`pointer-events-none absolute rounded-xl object-contain shadow-2xl transition-all duration-200 ${
                      activeModalBroll.text_overlay?.broll_kind === 'logo'
                        ? 'top-4 right-3 w-[25%]'
                        : effectiveAspect === '9:16'
                          ? 'top-[5%] left-1/2 w-[56%] -translate-x-1/2'
                          : 'top-[10%] right-4 w-[36%]'
                    }`}
                  />
                ) : (
                  <video
                    ref={brollVideoRef}
                    key={modalBrollSrc}
                    src={modalBrollSrc}
                    muted
                    loop
                    playsInline
                    className="pointer-events-none absolute inset-0 h-full w-full object-cover opacity-95"
                  />
                )
              )}

              {!showingLiveRenderFeed && effectiveAspect === '9:16' && showLiveFxOverlay && (
                <div className="pointer-events-none absolute top-0 right-0 left-0 h-1 bg-white/15">
                  <div
                    className="h-full bg-rose-500 transition-all duration-100"
                    style={{ width: `${Math.min(100, shownTotal > 0 ? (shownTime / shownTotal) * 100 : pct)}%` }}
                  />
                </div>
              )}

              {!showingLiveRenderFeed && showLiveFxOverlay && displayedTitleText && (
                <div className="pointer-events-none absolute top-6 right-4 left-4 text-center">
                  <span className="rounded-lg bg-black/70 px-3 py-1 text-sm font-bold text-amber-300 shadow-xl backdrop-blur-sm">
                    {displayedTitleText}
                  </span>
                </div>
              )}

              {isRunning && (
                <div className="pointer-events-none absolute right-3 bottom-12 left-3 flex items-center justify-between rounded-xl border border-white/10 bg-black/75 px-3 py-1.5 text-[11px] text-slate-200 backdrop-blur-md">
                  <span className="flex items-center gap-1.5 truncate">
                    <Loader2 className={`h-3.5 w-3.5 shrink-0 animate-spin ${theme.text}`} />
                    <span className="truncate">{stageText}</span>
                  </span>
                  <span className="ml-2 font-mono font-bold text-white tabular-nums">{pct}%</span>
                </div>
              )}
            </div>
          </div>

          {/* Left Transport Footer */}
          <div className="mt-3 flex flex-wrap items-center justify-between gap-2 text-xs">
            <div className="flex items-center gap-1.5">
              <button
                onClick={() => stepFrame(-1)}
                disabled={!videoSrc || showingLiveRenderFeed}
                className="rounded-xl border border-white/10 bg-white/5 px-2.5 py-1.5 text-slate-200 hover:bg-white/10 disabled:opacity-40"
              >
                <ChevronLeft className="inline h-3.5 w-3.5" /> -1f
              </button>
              <button
                onClick={() => {
                  const v = videoRef.current;
                  if (!v) return;
                  if (v.paused) v.play();
                  else v.pause();
                }}
                disabled={!videoSrc || showingLiveRenderFeed}
                className="flex items-center gap-1 rounded-xl bg-gradient-to-r from-indigo-600 to-violet-600 px-3.5 py-1.5 font-semibold text-white shadow disabled:opacity-40"
              >
                {playing ? <Pause className="h-3.5 w-3.5" /> : <Play className="h-3.5 w-3.5" />}
                {playing ? 'Pause' : 'Play'}
              </button>
              <button
                onClick={() => stepFrame(1)}
                disabled={!videoSrc || showingLiveRenderFeed}
                className="rounded-xl border border-white/10 bg-white/5 px-2.5 py-1.5 text-slate-200 hover:bg-white/10 disabled:opacity-40"
              >
                +1f <ChevronRight className="inline h-3.5 w-3.5" />
              </button>
              <button
                onClick={() => setMuted((m) => !m)}
                disabled={!videoSrc || showingLiveRenderFeed}
                className="rounded-xl border border-white/10 bg-white/5 px-2 py-1.5 text-slate-200 hover:bg-white/10 disabled:opacity-40"
                title={muted ? 'Unmute preview audio' : 'Mute preview audio'}
              >
                {muted ? <VolumeX className="h-3.5 w-3.5" /> : <Volume2 className="h-3.5 w-3.5" />}
              </button>
            </div>
            <span className="font-mono text-[11px] text-slate-400 tabular-nums">
              {shownTime.toFixed(2)}s / {shownTotal.toFixed(1)}s
            </span>
          </div>
        </div>

        {/* RIGHT COLUMN: Progress Ring, ETA, Pipeline Steps, Metadata & Controls */}
        <div className="flex flex-col justify-between p-6 lg:col-span-6">
          <div className="space-y-4">
            {/* Header */}
            <div className="flex items-start justify-between gap-3">
              <div>
                <div className="flex items-center gap-2">
                  <Sparkles className={`h-4 w-4 ${theme.text}`} />
                  <h2 className="text-lg font-extrabold tracking-tight text-white">{title}</h2>
                </div>
                {subtitle && <p className="mt-0.5 text-xs text-slate-400">{subtitle}</p>}
              </div>
              <button
                onClick={onClose}
                className="rounded-xl border border-white/10 bg-white/5 p-1.5 text-slate-400 transition hover:bg-white/10 hover:text-white"
                title={isRunning ? 'Run in background' : 'Close'}
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            {/* Progress Ring + Clocks + Linear Bar */}
            <div className="studio-well rounded-2xl p-4 space-y-3">
              <div className="flex items-center justify-between gap-4">
                <div className="flex items-center gap-3.5">
                  <div className="relative flex h-16 w-16 shrink-0 items-center justify-center">
                    <svg className="h-16 w-16 -rotate-90" viewBox="0 0 64 64">
                      <circle cx="32" cy="32" r={ringRadius} fill="none" stroke="rgba(255,255,255,0.08)" strokeWidth="5" />
                      <circle
                        cx="32"
                        cy="32"
                        r={ringRadius}
                        fill="none"
                        stroke={isDone ? '#34d399' : isFailed ? '#fb7185' : theme.stroke}
                        strokeWidth="5"
                        strokeLinecap="round"
                        strokeDasharray={ringCircumference}
                        strokeDashoffset={ringOffset}
                        style={{ transition: 'stroke-dashoffset 75ms linear' }}
                      />
                    </svg>
                    <span className="absolute font-mono text-sm font-extrabold text-white tabular-nums">{pct}%</span>
                  </div>
                  <div className="min-w-0">
                    <div className="flex items-center gap-2">
                      <span className={`rounded-full border px-2 py-0.5 text-[10px] font-bold uppercase ${isDone ? 'border-emerald-400/40 bg-emerald-500/20 text-emerald-200' : isFailed ? 'border-rose-400/40 bg-rose-500/20 text-rose-200' : theme.pill}`}>
                        {statusLabel}
                      </span>
                    </div>
                    <div className="mt-1 truncate text-xs font-semibold text-slate-100">{stageText}</div>
                  </div>
                </div>

                <div className="text-right text-[11px] text-slate-400 tabular-nums space-y-1 shrink-0">
                  <div className="flex items-center justify-end gap-1">
                    <Clock className="h-3 w-3" /> Elapsed:{' '}
                    <strong className="text-slate-100">{formatEta(shownElapsedSec)}</strong>
                  </div>
                  {isRunning && (
                    <div className={`font-semibold ${theme.text}`}>
                      ETA: ~{formatEta(job?.result?.eta_seconds ?? fallbackEtaSec)}
                    </div>
                  )}
                </div>
              </div>

              <div className="h-2 w-full overflow-hidden rounded-full bg-slate-950 p-0.5">
                <div
                  className={`h-full rounded-full bg-gradient-to-r transition-all duration-75 ease-linear ${
                    isDone ? 'from-emerald-500 to-teal-400' : isFailed ? 'from-rose-500 to-red-500' : theme.grad
                  }`}
                  style={{ width: `${pct}%` }}
                />
              </div>
            </div>

            {/* Pipeline Stage Checklist */}
            <div className="grid grid-cols-2 gap-2 text-[11px]">
              {stages.map((st, idx) => {
                const doneStep = isDone || idx < stageStepIdx;
                const activeStep = isRunning && idx === stageStepIdx;
                return (
                  <div
                    key={st}
                    className={`flex items-center gap-2 rounded-xl border px-3 py-2 ${
                      doneStep
                        ? 'border-emerald-500/30 bg-emerald-500/10 text-emerald-200'
                        : activeStep
                          ? `${theme.pill}`
                          : 'border-white/[0.06] bg-white/[0.02] text-slate-500'
                    }`}
                  >
                    {doneStep ? (
                      <CheckCircle2 className="h-3.5 w-3.5 shrink-0 text-emerald-400" />
                    ) : activeStep ? (
                      <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin" />
                    ) : (
                      <span className="h-3 w-3 shrink-0 rounded-full border border-current opacity-40" />
                    )}
                    <span className="truncate font-medium">{st}</span>
                  </div>
                );
              })}
            </div>

            {/* Specs & Export Metadata */}
            <div className="studio-well grid grid-cols-2 gap-x-4 gap-y-2 rounded-2xl p-4 text-xs sm:grid-cols-3">
              {finalSpecs.map((sp) => (
                <div key={sp.label} className="min-w-0">
                  <div className="text-[10px] uppercase tracking-wider text-slate-500">{sp.label}</div>
                  <div className={`truncate font-semibold ${sp.highlight ? theme.text : 'text-slate-200'}`} title={sp.value}>
                    {sp.value}
                  </div>
                </div>
              ))}
            </div>

            {job?.error_text && (
              <div className="flex items-start gap-2 rounded-xl border border-rose-500/35 bg-rose-950/40 p-3 text-xs text-rose-200">
                <XCircle className="mt-0.5 h-4 w-4 shrink-0 text-rose-400" />
                <span>{job.error_text}</span>
              </div>
            )}
          </div>

          {/* Modal Footer Controls */}
          <div className="mt-5 flex flex-wrap items-center justify-end gap-2.5 border-t border-white/[0.08] pt-4 text-xs">
            {isRunning && onCancel && (
              <button
                onClick={onCancel}
                className="flex items-center gap-1.5 rounded-xl border border-rose-500/35 bg-rose-500/15 px-4 py-2 font-semibold text-rose-200 transition hover:bg-rose-500/25"
              >
                <Square className="h-3 w-3 fill-current" /> Cancel Process
              </button>
            )}
            {isRunning && (
              <button
                onClick={onClose}
                className="flex items-center gap-1.5 rounded-xl border border-white/10 bg-white/5 px-4 py-2 font-semibold text-slate-200 transition hover:bg-white/10"
              >
                <Minimize2 className="h-3.5 w-3.5" /> Run in Background
              </button>
            )}
            {!isRunning && completedVideo?.id && (
              <button
                onClick={() => api.openVideoFolder(completedVideo.id).catch(() => {})}
                className="flex items-center gap-1.5 rounded-xl border border-amber-400/35 bg-amber-500/15 px-4 py-2 font-semibold text-amber-200 transition hover:bg-amber-500/25"
                title="Show rendered MP4 inside Windows Explorer"
              >
                <FolderOpen className="h-3.5 w-3.5" /> Open in Folder
              </button>
            )}
            {!isRunning && onPrimaryDone && primaryDoneLabel && job?.status === 'completed' && (
              <button
                onClick={() => onPrimaryDone(job)}
                className="rounded-xl bg-gradient-to-r from-indigo-600 via-violet-600 to-fuchsia-600 px-5 py-2 font-bold text-white shadow-lg transition hover:brightness-110"
              >
                {primaryDoneLabel}
              </button>
            )}
            {!isRunning && (
              <button
                onClick={onClose}
                className="rounded-xl bg-gradient-to-r from-emerald-500 to-teal-500 px-5 py-2 font-bold text-white shadow transition hover:brightness-110"
              >
                Done
              </button>
            )}
          </div>
        </div>
      </div>
    </div>
  );
};
