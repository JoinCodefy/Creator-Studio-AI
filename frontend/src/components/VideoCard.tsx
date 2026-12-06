import React from 'react';
import { AlertCircle, Download, Film, FolderOpen, Play, RefreshCw, Scissors, Sliders, Trash2, UploadCloud } from 'lucide-react';
import { VideoRecord } from '../types';
import { api, apiUrl, formatBytes, formatDuration } from '../api/client';

interface VideoCardProps {
  video: VideoRecord;
  onPreview: (v: VideoRecord) => void;
  onEdit: (v: VideoRecord) => void;
  onGenerateShorts: (v: VideoRecord) => void;
  onExport: (v: VideoRecord) => void;
  onUpload: (v: VideoRecord) => void;
  onDelete: (v: VideoRecord) => void;
  onRecover?: (v: VideoRecord) => void;
}

export const VideoCard: React.FC<VideoCardProps> = ({
  video,
  onPreview,
  onEdit,
  onGenerateShorts,
  onExport,
  onUpload,
  onDelete,
  onRecover,
}) => {
  const dateStr = new Date(video.created_at).toLocaleDateString();
  const isVert = video.height > video.width;

  return (
    <div className="studio-card group flex flex-col overflow-hidden rounded-2xl transition duration-200 hover:-translate-y-0.5 hover:border-indigo-400/35">
      <div className="relative aspect-video w-full overflow-hidden bg-slate-950">
        {video.thumbnail_path ? (
          isVert ? (
            <>
              <img
                src={apiUrl(`/api/library/videos/${video.id}/thumbnail?t=${encodeURIComponent(video.modified_at)}`)}
                alt=""
                aria-hidden="true"
                className="absolute inset-0 h-full w-full scale-110 object-cover opacity-35 blur-lg"
              />
              <img
                src={apiUrl(`/api/library/videos/${video.id}/thumbnail?t=${encodeURIComponent(video.modified_at)}`)}
                alt={video.title}
                className="relative z-[1] h-full w-full object-contain transition duration-500 group-hover:scale-105"
              />
            </>
          ) : (
            <img
              src={apiUrl(`/api/library/videos/${video.id}/thumbnail?t=${encodeURIComponent(video.modified_at)}`)}
              alt={video.title}
              className="h-full w-full object-cover transition duration-500 group-hover:scale-105"
            />
          )
        ) : (
          <div className="flex h-full w-full items-center justify-center text-slate-700">
            <Film className="h-10 w-10" />
          </div>
        )}
        <div className="pointer-events-none absolute inset-0 bg-gradient-to-t from-slate-950/90 via-transparent to-black/35" />

        {/* Play overlay button */}
        {!video.missing && (
          <button
            onClick={() => onPreview(video)}
            className="absolute inset-0 flex items-center justify-center opacity-0 transition duration-200 group-hover:opacity-100"
            title="Preview video"
          >
            <span className="flex h-11 w-11 items-center justify-center rounded-full border border-white/25 bg-black/60 text-white shadow-xl backdrop-blur-md transition hover:scale-110 hover:bg-indigo-600/80">
              <Play className="ml-0.5 h-5 w-5 fill-current" />
            </span>
          </button>
        )}

        <div className="absolute top-2.5 left-2.5 flex flex-wrap gap-1.5">
          <span className="rounded-full border border-white/15 bg-slate-950/80 px-2.5 py-0.5 text-[10px] font-semibold uppercase tracking-wider text-indigo-200 backdrop-blur-md">
            {video.category.replace('_', ' ')}
          </span>
          {video.missing && (
            <span className="flex items-center gap-1 rounded-full border border-rose-500/40 bg-rose-950/90 px-2 py-0.5 text-[10px] font-semibold text-rose-200">
              <AlertCircle className="h-3 w-3" /> Missing
            </span>
          )}
        </div>

        <div className="absolute top-2.5 right-2.5 rounded-md border border-white/10 bg-black/70 px-1.5 py-0.5 font-mono text-[10px] text-slate-200 backdrop-blur-sm">
          {isVert ? '9:16' : '16:9'} • {(video.codec || 'mp4').toUpperCase()}
        </div>

        <div className="absolute right-2.5 bottom-2 rounded-md border border-white/10 bg-black/80 px-2 py-0.5 font-mono text-[11px] font-semibold text-white tabular-nums">
          {formatDuration(video.duration)}
        </div>
      </div>

      <div className="flex flex-1 flex-col p-4">
        <div className="flex items-start justify-between gap-2">
          <h4 className="truncate text-sm font-bold tracking-tight text-slate-100" title={video.title}>
            {video.title}
          </h4>
          <span
            className={`shrink-0 rounded-full px-2 py-0.5 text-[10px] font-semibold ${
              video.youtube_status.startsWith('uploaded')
                ? 'bg-emerald-500/15 text-emerald-300 border border-emerald-500/30'
                : 'bg-white/5 text-slate-400 border border-white/10'
            }`}
          >
            {video.youtube_status === 'not_uploaded' ? 'Local' : video.youtube_status.replace('_', ' ')}
          </span>
        </div>

        <div className="mt-2 grid grid-cols-2 gap-x-2 gap-y-1 text-[11px] text-slate-400 tabular-nums">
          <span>{video.width}×{video.height} • {Math.round(video.fps)}fps</span>
          <span className="text-right font-medium text-slate-300">{formatBytes(video.file_size)}</span>
          <span className="text-slate-500">{dateStr}</span>
          <span className="text-right capitalize text-slate-500">{video.status.replace('_', ' ')}</span>
        </div>

        <div className="mt-3.5 flex flex-wrap items-center gap-1.5 border-t border-white/[0.06] pt-3">
          {video.missing && onRecover ? (
            <button
              onClick={() => onRecover(video)}
              className="flex flex-1 items-center justify-center gap-1.5 rounded-xl border border-amber-500/30 bg-amber-500/15 px-3 py-1.5 text-xs font-semibold text-amber-200 transition hover:bg-amber-500/25"
            >
              <RefreshCw className="h-3.5 w-3.5" /> Recover Source
            </button>
          ) : (
            <>
              <button
                onClick={() => onPreview(video)}
                className="flex items-center gap-1 rounded-xl border border-white/10 bg-white/5 px-2.5 py-1.5 text-xs font-medium text-slate-200 transition hover:bg-white/10"
              >
                <Play className="h-3 w-3" /> Play
              </button>
              <button
                onClick={() => onEdit(video)}
                className="flex items-center gap-1 rounded-xl border border-indigo-400/30 bg-indigo-500/20 px-2.5 py-1.5 text-xs font-semibold text-indigo-200 transition hover:bg-indigo-500/30"
              >
                <Sliders className="h-3 w-3" /> Edit
              </button>
              <button
                onClick={() => onGenerateShorts(video)}
                className="rounded-xl border border-white/10 bg-white/5 p-1.5 text-pink-300 transition hover:bg-pink-500/20"
                title="Generate 9:16 Shorts"
              >
                <Scissors className="h-3.5 w-3.5" />
              </button>
              <button
                onClick={() => onExport(video)}
                className="rounded-xl border border-white/10 bg-white/5 p-1.5 text-emerald-300 transition hover:bg-emerald-500/20"
                title="Export / Render"
              >
                <Download className="h-3.5 w-3.5" />
              </button>
              <button
                onClick={() => onUpload(video)}
                className="rounded-xl border border-white/10 bg-white/5 p-1.5 text-sky-300 transition hover:bg-sky-500/20"
                title="Upload to YouTube"
              >
                <UploadCloud className="h-3.5 w-3.5" />
              </button>
              <button
                onClick={() => api.openVideoFolder(video.id).catch(() => {})}
                className="rounded-xl border border-white/10 bg-white/5 p-1.5 text-amber-300 transition hover:bg-amber-500/20"
                title="Show in File Explorer"
              >
                <FolderOpen className="h-3.5 w-3.5" />
              </button>
            </>
          )}
          <button
            onClick={() => onDelete(video)}
            className="ml-auto rounded-xl border border-rose-500/20 bg-rose-500/10 p-1.5 text-rose-300 transition hover:bg-rose-500/25"
            title="Delete video"
          >
            <Trash2 className="h-3.5 w-3.5" />
          </button>
        </div>
      </div>
    </div>
  );
};
