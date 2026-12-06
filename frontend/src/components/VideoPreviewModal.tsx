import React, { useEffect, useRef, useState } from 'react';
import { ChevronLeft, ChevronRight, Film, Loader2, Pause, Play, X } from 'lucide-react';
import { VideoRecord } from '../types';
import { apiUrl, browserSupportsMp4Codec, formatBytes, formatDuration } from '../api/client';

interface VideoPreviewModalProps {
  video: VideoRecord | null;
  onClose: () => void;
}

export const VideoPreviewModal: React.FC<VideoPreviewModalProps> = ({ video, onClose }) => {
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const [playing, setPlaying] = useState(false);
  const [curTime, setCurTime] = useState(0);
  const [useWebmProxy, setUseWebmProxy] = useState(false);
  const [bucketOffset, setBucketOffset] = useState(0);
  const [loadingProxy, setLoadingProxy] = useState(false);

  useEffect(() => {
    if (!video) return;
    const supported = browserSupportsMp4Codec(video.codec || '');
    setUseWebmProxy(!supported);
    setLoadingProxy(!supported);
    setBucketOffset(0);
    setPlaying(false);
    setCurTime(0);
  }, [video?.id]);

  if (!video) return null;

  const isLongProxy = useWebmProxy && (video.duration || 0) > 80;
  const totalChunks = isLongProxy ? Math.ceil((video.duration || 0) / 60) : 1;

  const srcUrl = apiUrl(
    useWebmProxy
      ? bucketOffset > 0
        ? `/api/library/videos/${video.id}/preview-webm?start=${bucketOffset}`
        : `/api/library/videos/${video.id}/preview-webm`
      : `/api/library/videos/${video.id}/stream`
  );

  const stepFrame = (delta: number) => {
    const v = videoRef.current;
    if (!v) return;
    v.pause();
    setPlaying(false);
    const frameDur = 1 / Math.max(video.fps || 30, 1);
    v.currentTime = Math.max(0, Math.min(video.duration || 100, v.currentTime + delta * frameDur));
  };

  const togglePlay = () => {
    const v = videoRef.current;
    if (!v) return;
    if (v.paused) {
      v.play();
      setPlaying(true);
    } else {
      v.pause();
      setPlaying(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/85 p-4 backdrop-blur-md">
      <div className="studio-card flex w-full max-w-4xl flex-col overflow-hidden rounded-2xl shadow-2xl">
        <div className="flex items-center justify-between border-b border-white/[0.08] px-5 py-4">
          <div className="flex items-center gap-3 min-w-0">
            <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-indigo-500/20 text-indigo-300">
              <Film className="h-4 w-4" />
            </div>
            <div className="min-w-0">
              <h3 className="truncate text-base font-bold tracking-tight text-slate-100">{video.title}</h3>
              <div className="mt-0.5 flex flex-wrap items-center gap-2 text-[11px] text-slate-400">
                <span>{video.width}×{video.height}</span>
                <span>•</span>
                <span>{Math.round(video.fps)} FPS</span>
                <span>•</span>
                <span className="uppercase">{video.codec || 'MP4'}</span>
                <span>•</span>
                <span>{formatDuration(video.duration)}</span>
                <span>•</span>
                <span>{formatBytes(video.file_size)}</span>
              </div>
            </div>
          </div>
          <button onClick={onClose} className="rounded-xl p-2 text-slate-400 transition hover:bg-white/10 hover:text-white">
            <X className="h-5 w-5" />
          </button>
        </div>

        <div className="relative flex max-h-[65vh] min-h-[280px] items-center justify-center bg-[#04060a] p-3">
          {loadingProxy && (
            <div className="pointer-events-none absolute z-10 flex items-center gap-2.5 rounded-xl border border-white/10 bg-slate-900/90 px-4 py-2.5 text-xs text-slate-100 shadow-2xl backdrop-blur-md">
              <Loader2 className="h-4 w-4 animate-spin text-indigo-400" />
              Preparing universal WebM preview proxy for {video.codec.toUpperCase() || 'video'}...
            </div>
          )}
          <video
            ref={videoRef}
            key={srcUrl}
            src={srcUrl}
            controls
            onLoadedData={() => setLoadingProxy(false)}
            onCanPlay={() => setLoadingProxy(false)}
            onError={() => {
              if (!useWebmProxy) {
                setUseWebmProxy(true);
                setLoadingProxy(true);
              } else {
                setLoadingProxy(false);
              }
            }}
            onTimeUpdate={(e) => {
              const v = e.currentTarget;
              setCurTime(v.currentTime + (isLongProxy ? bucketOffset : 0));
              if (isLongProxy && !v.paused && v.currentTime >= 59.0 && bucketOffset + 60 < (video.duration || 0)) {
                setLoadingProxy(true);
                setBucketOffset((prev) => prev + 60);
              }
            }}
            onPlay={() => setPlaying(true)}
            onPause={() => setPlaying(false)}
            className="max-h-[60vh] w-auto rounded-xl shadow-2xl"
          />
        </div>

        {isLongProxy && totalChunks > 1 && (
          <div className="flex items-center gap-1.5 overflow-x-auto border-t border-white/[0.06] bg-slate-950/60 px-5 py-2 text-[11px]">
            <span className="shrink-0 font-semibold text-slate-400">Fast Jump (60s proxy segments):</span>
            {Array.from({ length: totalChunks }).map((_, idx) => {
              const startSec = idx * 60;
              const active = bucketOffset === startSec;
              return (
                <button
                  key={startSec}
                  onClick={() => {
                    if (bucketOffset === startSec) return;
                    setLoadingProxy(true);
                    setBucketOffset(startSec);
                  }}
                  className={`shrink-0 rounded-lg px-2 py-0.5 font-mono transition ${
                    active ? 'bg-indigo-600 text-white shadow' : 'border border-white/10 bg-white/5 text-slate-300 hover:bg-white/10'
                  }`}
                >
                  {formatDuration(startSec)}
                </button>
              );
            })}
          </div>
        )}

        <div className="flex flex-wrap items-center justify-between gap-3 border-t border-white/[0.08] bg-slate-950/80 px-5 py-3.5">
          <div className="flex items-center gap-2">
            <button
              onClick={() => stepFrame(-1)}
              className="flex items-center gap-1 rounded-xl border border-white/10 bg-white/5 px-3 py-1.5 text-xs font-medium text-slate-200 transition hover:bg-white/10"
              title="Previous frame"
            >
              <ChevronLeft className="h-3.5 w-3.5" /> -1 Frame
            </button>
            <button
              onClick={togglePlay}
              className="flex items-center gap-1.5 rounded-xl bg-gradient-to-r from-indigo-600 to-violet-600 px-4 py-1.5 text-xs font-semibold text-white shadow-lg transition hover:brightness-110"
            >
              {playing ? <Pause className="h-3.5 w-3.5" /> : <Play className="h-3.5 w-3.5" />}
              {playing ? 'Pause' : 'Play'}
            </button>
            <button
              onClick={() => stepFrame(1)}
              className="flex items-center gap-1 rounded-xl border border-white/10 bg-white/5 px-3 py-1.5 text-xs font-medium text-slate-200 transition hover:bg-white/10"
              title="Next frame"
            >
              +1 Frame <ChevronRight className="h-3.5 w-3.5" />
            </button>
          </div>
          <span className="font-mono text-xs text-slate-400 tabular-nums">
            Playhead: <strong className="text-slate-100">{curTime.toFixed(3)}s</strong> / {video.duration.toFixed(2)}s{' '}
            {useWebmProxy ? (
              <span className="ml-1.5 rounded-full border border-indigo-400/30 bg-indigo-500/15 px-2 py-0.5 text-[10px] text-indigo-200">
                WebM Proxy {isLongProxy ? `(Segment ${formatDuration(bucketOffset)})` : ''}
              </span>
            ) : null}
          </span>
        </div>
      </div>
    </div>
  );
};
