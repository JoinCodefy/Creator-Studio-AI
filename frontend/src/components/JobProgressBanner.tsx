import React from 'react';
import { Clock, Loader2, Square } from 'lucide-react';
import { JobRecord } from '../types';
import { formatEta } from '../api/client';
import { useSmoothProgress } from '../hooks/useSmoothProgress';

interface JobProgressBannerProps {
  job: JobRecord;
  fallbackEtaSec?: number | null;
  accent?: 'indigo' | 'amber' | 'pink' | 'emerald';
  onCancel?: () => void;
}

const ACCENT_STYLES: Record<string, { border: string; text: string; bar: string; badge: string }> = {
  indigo: {
    border: 'border-indigo-500/35 bg-indigo-950/20',
    text: 'text-indigo-300',
    bar: 'from-indigo-500 via-violet-500 to-cyan-400',
    badge: 'bg-indigo-500/20 text-indigo-200 border-indigo-400/30',
  },
  amber: {
    border: 'border-amber-500/35 bg-amber-950/20',
    text: 'text-amber-300',
    bar: 'from-amber-500 via-orange-400 to-indigo-500',
    badge: 'bg-amber-500/20 text-amber-200 border-amber-400/30',
  },
  pink: {
    border: 'border-pink-500/35 bg-pink-950/20',
    text: 'text-pink-300',
    bar: 'from-pink-500 via-rose-500 to-indigo-500',
    badge: 'bg-pink-500/20 text-pink-200 border-pink-400/30',
  },
  emerald: {
    border: 'border-emerald-500/35 bg-emerald-950/20',
    text: 'text-emerald-300',
    bar: 'from-emerald-500 via-teal-400 to-indigo-500',
    badge: 'bg-emerald-500/20 text-emerald-200 border-emerald-400/30',
  },
};

export const JobProgressBanner: React.FC<JobProgressBannerProps> = ({
  job,
  fallbackEtaSec,
  accent = 'indigo',
  onCancel,
}) => {
  const running = job.status === 'queued' || job.status === 'running';
  const done = job.status === 'completed';
  const style = ACCENT_STYLES[accent] || ACCENT_STYLES.indigo;
  const { displayPct, elapsedSec } = useSmoothProgress(job.progress || 0, running, done, job.id);
  const pct = done ? 100 : Math.min(99, Math.max(running ? 2 : 0, Math.round(displayPct)));
  const shownElapsed = job.result?.elapsed_seconds ?? (running ? elapsedSec : undefined);

  return (
    <div className={`rounded-2xl border p-4 text-xs backdrop-blur-md transition-all ${style.border}`}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2 font-semibold text-slate-100">
          {running && <Loader2 className={`h-4 w-4 animate-spin ${style.text}`} />}
          <span>{job.title}</span>
          <span className={`rounded-full border px-2 py-0.5 text-[10px] font-bold uppercase tracking-wider ${style.badge}`}>
            {job.status}
          </span>
        </div>
        <div className="flex flex-wrap items-center gap-3 text-[11px] text-slate-300 tabular-nums">
          <span className="flex items-center gap-1 text-slate-400">
            <Clock className="h-3.5 w-3.5" />
            Elapsed: <strong className="text-slate-200">{formatEta(shownElapsed)}</strong>
          </span>
          {running && (
            <span className={`font-semibold ${style.text}`}>
              Remaining ETA: ~{formatEta(job.result?.eta_seconds ?? fallbackEtaSec)}
            </span>
          )}
          {running && onCancel && (
            <button
              onClick={onCancel}
              className="flex items-center gap-1 rounded-lg border border-rose-500/40 bg-rose-500/15 px-2.5 py-1 text-[11px] font-medium text-rose-200 transition hover:bg-rose-500/25"
            >
              <Square className="h-2.5 w-2.5 fill-current" /> Cancel
            </button>
          )}
        </div>
      </div>

      <div className="mt-2.5 h-2 w-full overflow-hidden rounded-full bg-slate-900/90 p-0.5">
        <div
          className={`h-full rounded-full bg-gradient-to-r transition-all duration-300 ${running ? 'studio-progress-flow' : ''} ${style.bar}`}
          style={{ width: `${pct}%` }}
        />
      </div>

      <div className="mt-2 flex items-center justify-between text-[11px] text-slate-400">
        <span>{job.stage || 'Initializing workflow...'}</span>
        <span className="font-mono font-semibold text-slate-200">{pct}%</span>
      </div>
    </div>
  );
};
