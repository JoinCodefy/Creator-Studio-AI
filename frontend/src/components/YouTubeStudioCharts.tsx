import React from 'react';
import { CalendarClock, CheckCircle2, Clapperboard, Film, Loader2, Sparkles, UploadCloud, Youtube } from 'lucide-react';

export interface StudioOverviewSummary {
  ready_created_count: number;
  shorts_ready_count: number;
  landscape_ready_count: number;
  raw_library_count: number;
  in_progress_count: number;
  scheduled_count: number;
  published_count: number;
  failed_count: number;
  completion_rate: number;
  next_scheduled_at?: string | null;
  next_scheduled_title?: string | null;
}

export interface DailyActivityPoint {
  date: string;
  label: string;
  created: number;
  scheduled: number;
  published: number;
}

export function formatCountdownUntil(isoTs?: string | null): string {
  if (!isoTs) return 'None pending';
  const target = Date.parse(isoTs);
  if (Number.isNaN(target)) return 'Scheduled';
  const diffSec = Math.round((target - Date.now()) / 1000);
  if (diffSec <= 0) return 'Due now';
  if (diffSec < 3600) return `in ${Math.max(1, Math.round(diffSec / 60))}m`;
  if (diffSec < 86400) {
    const hrs = Math.floor(diffSec / 3600);
    const mins = Math.round((diffSec % 3600) / 60);
    return `in ${hrs}h ${mins}m`;
  }
  const days = Math.floor(diffSec / 86400);
  const remH = Math.round((diffSec % 86400) / 3600);
  return `in ${days}d ${remH}h`;
}

interface YouTubeStudioChartsProps {
  summary: StudioOverviewSummary;
  dailyActivity: DailyActivityPoint[];
  activeTab: string;
  onSelectTab: (tab: 'publish' | 'ready' | 'scheduled' | 'history') => void;
  onOpenScheduleModal: () => void;
}

export const YouTubeStudioCharts: React.FC<YouTubeStudioChartsProps> = ({
  summary,
  dailyActivity,
  activeTab,
  onSelectTab,
  onOpenScheduleModal,
}) => {
  const readyCount = summary.ready_created_count || 0;
  const buildingCount = summary.in_progress_count || 0;
  const schedCount = summary.scheduled_count || 0;
  const pubCount = summary.published_count || 0;
  const totalFlow = Math.max(1, readyCount + buildingCount + schedCount + pubCount);

  const maxDayVal = Math.max(
    1,
    ...dailyActivity.map((d) => Math.max(d.created || 0, d.scheduled || 0, d.published || 0, (d.created || 0) + (d.scheduled || 0) + (d.published || 0)))
  );

  return (
    <div className="space-y-4">
      {/* 4 Live Studio KPI Cards */}
      <div className="grid gap-3.5 sm:grid-cols-2 xl:grid-cols-4">
        <button
          type="button"
          onClick={() => onSelectTab('ready')}
          className={`studio-card group rounded-2xl border p-4 text-left transition hover:border-emerald-400/50 ${
            activeTab === 'ready' ? 'border-emerald-500/60 bg-emerald-500/10' : 'border-white/10'
          }`}
        >
          <div className="flex items-center justify-between">
            <span className="text-[11px] font-bold uppercase tracking-wider text-emerald-300">Banadi / Ready Videos</span>
            <span className="flex h-8 w-8 items-center justify-center rounded-xl bg-emerald-500/15 text-emerald-300">
              <CheckCircle2 className="h-4 w-4" />
            </span>
          </div>
          <div className="mt-2 flex items-baseline gap-2">
            <span className="text-3xl font-extrabold text-white">{readyCount}</span>
            <span className="text-[11px] text-slate-400">ready to upload</span>
          </div>
          <div className="mt-2 flex flex-wrap gap-1.5 text-[10px] text-slate-300">
            <span className="rounded-md bg-pink-500/15 px-2 py-0.5 text-pink-200">{summary.shorts_ready_count} Shorts (9:16)</span>
            <span className="rounded-md bg-blue-500/15 px-2 py-0.5 text-blue-200">{summary.landscape_ready_count} Full (16:9)</span>
          </div>
        </button>

        <div className="studio-card rounded-2xl border border-white/10 p-4 text-left">
          <div className="flex items-center justify-between">
            <span className="text-[11px] font-bold uppercase tracking-wider text-cyan-300">Ban Rhi Hai / Active Builds</span>
            <span className="flex h-8 w-8 items-center justify-center rounded-xl bg-cyan-500/15 text-cyan-300">
              {buildingCount > 0 ? <Loader2 className="h-4 w-4 animate-spin" /> : <Clapperboard className="h-4 w-4" />}
            </span>
          </div>
          <div className="mt-2 flex items-baseline gap-2">
            <span className="text-3xl font-extrabold text-white">{buildingCount}</span>
            <span className="text-[11px] text-slate-400">{buildingCount > 0 ? 'processing live' : 'queue idle'}</span>
          </div>
          <div className="mt-2 text-[10px] text-slate-400">
            Renders, AI Auto-Edits, Shorts &amp; active uploads tracked live below.
          </div>
        </div>

        <button
          type="button"
          onClick={() => onSelectTab('scheduled')}
          className={`studio-card group rounded-2xl border p-4 text-left transition hover:border-violet-400/50 ${
            activeTab === 'scheduled' ? 'border-violet-500/60 bg-violet-500/10' : 'border-white/10'
          }`}
        >
          <div className="flex items-center justify-between">
            <span className="text-[11px] font-bold uppercase tracking-wider text-violet-300">Scheduled Uploads</span>
            <span className="flex h-8 w-8 items-center justify-center rounded-xl bg-violet-500/15 text-violet-300">
              <CalendarClock className="h-4 w-4" />
            </span>
          </div>
          <div className="mt-2 flex items-baseline gap-2">
            <span className="text-3xl font-extrabold text-white">{schedCount}</span>
            <span className="text-[11px] text-violet-200">
              {summary.next_scheduled_at ? `Next ${formatCountdownUntil(summary.next_scheduled_at)}` : 'queue empty'}
            </span>
          </div>
          <div className="mt-2 flex items-center justify-between gap-2 text-[10px]">
            <span className="truncate text-slate-400">
              {summary.next_scheduled_title ? `Next: ${summary.next_scheduled_title}` : 'Click to schedule videos'}
            </span>
            <span
              onClick={(e) => {
                e.stopPropagation();
                onOpenScheduleModal();
              }}
              className="shrink-0 rounded-md bg-violet-500/25 px-2 py-0.5 font-semibold text-violet-100 hover:bg-violet-500/40"
            >
              + Schedule
            </span>
          </div>
        </button>

        <button
          type="button"
          onClick={() => onSelectTab('history')}
          className={`studio-card group rounded-2xl border p-4 text-left transition hover:border-rose-400/50 ${
            activeTab === 'history' ? 'border-rose-500/60 bg-rose-500/10' : 'border-white/10'
          }`}
        >
          <div className="flex items-center justify-between">
            <span className="text-[11px] font-bold uppercase tracking-wider text-rose-300">Uploaded on YouTube</span>
            <span className="flex h-8 w-8 items-center justify-center rounded-xl bg-rose-500/15 text-rose-400">
              <Youtube className="h-4 w-4" />
            </span>
          </div>
          <div className="mt-2 flex items-baseline gap-2">
            <span className="text-3xl font-extrabold text-white">{pubCount}</span>
            <span className="text-[11px] text-slate-400">published videos</span>
          </div>
          <div className="mt-2 flex items-center justify-between text-[10px] text-slate-400">
            <span>{summary.raw_library_count} raw sources in library</span>
            {summary.failed_count > 0 && <span className="text-amber-300">{summary.failed_count} failed</span>}
          </div>
        </button>
      </div>

      {/* Pipeline Visual Bar + 7-Day Production Chart */}
      <div className="grid gap-4 lg:grid-cols-5">
        {/* Left: Pipeline Stage Visual */}
        <div className="studio-card flex flex-col justify-between rounded-2xl border border-white/10 p-4 text-xs lg:col-span-2">
          <div>
            <div className="flex items-center justify-between">
              <h3 className="flex items-center gap-2 font-bold text-white">
                <Sparkles className="h-4 w-4 text-indigo-400" /> Creator Production Funnel
              </h3>
              <span className="rounded-full bg-emerald-500/15 px-2.5 py-0.5 text-[10px] font-bold text-emerald-300">
                {Math.round(summary.completion_rate)}% Ready
              </span>
            </div>
            <p className="mt-1 text-[11px] text-slate-400">
              Visual split across active builds, exported videos, scheduled drops &amp; published YouTube links.
            </p>
          </div>

          <div className="my-4 space-y-2.5">
            <div className="flex h-3.5 w-full overflow-hidden rounded-full bg-white/5 p-0.5">
              {buildingCount > 0 && (
                <div
                  title={`Building: ${buildingCount}`}
                  className="h-full rounded-l-full bg-cyan-400 transition-all duration-500"
                  style={{ width: `${(buildingCount / totalFlow) * 100}%` }}
                />
              )}
              {readyCount > 0 && (
                <div
                  title={`Ready: ${readyCount}`}
                  className="h-full bg-emerald-400 transition-all duration-500"
                  style={{ width: `${(readyCount / totalFlow) * 100}%` }}
                />
              )}
              {schedCount > 0 && (
                <div
                  title={`Scheduled: ${schedCount}`}
                  className="h-full bg-violet-400 transition-all duration-500"
                  style={{ width: `${(schedCount / totalFlow) * 100}%` }}
                />
              )}
              {pubCount > 0 && (
                <div
                  title={`Published: ${pubCount}`}
                  className="h-full rounded-r-full bg-rose-500 transition-all duration-500"
                  style={{ width: `${(pubCount / totalFlow) * 100}%` }}
                />
              )}
            </div>

            <div className="grid grid-cols-2 gap-2 text-[11px]">
              <div className="studio-well flex items-center justify-between rounded-lg px-2.5 py-1.5">
                <span className="flex items-center gap-1.5 text-slate-300">
                  <span className="h-2 w-2 rounded-full bg-cyan-400" /> Building
                </span>
                <strong className="font-mono text-white">{buildingCount}</strong>
              </div>
              <div className="studio-well flex items-center justify-between rounded-lg px-2.5 py-1.5">
                <span className="flex items-center gap-1.5 text-slate-300">
                  <span className="h-2 w-2 rounded-full bg-emerald-400" /> Banadi / Ready
                </span>
                <strong className="font-mono text-white">{readyCount}</strong>
              </div>
              <div className="studio-well flex items-center justify-between rounded-lg px-2.5 py-1.5">
                <span className="flex items-center gap-1.5 text-slate-300">
                  <span className="h-2 w-2 rounded-full bg-violet-400" /> Scheduled
                </span>
                <strong className="font-mono text-white">{schedCount}</strong>
              </div>
              <div className="studio-well flex items-center justify-between rounded-lg px-2.5 py-1.5">
                <span className="flex items-center gap-1.5 text-slate-300">
                  <span className="h-2 w-2 rounded-full bg-rose-500" /> Uploaded
                </span>
                <strong className="font-mono text-white">{pubCount}</strong>
              </div>
            </div>
          </div>

          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              onClick={() => onSelectTab('ready')}
              className="inline-flex flex-1 items-center justify-center gap-1.5 rounded-xl border border-white/10 bg-white/5 px-3 py-1.5 font-semibold text-slate-200 hover:bg-white/10"
            >
              <Film className="h-3.5 w-3.5 text-emerald-400" /> Browse Ready ({readyCount})
            </button>
            <button
              type="button"
              onClick={onOpenScheduleModal}
              className="inline-flex flex-1 items-center justify-center gap-1.5 rounded-xl bg-violet-600/85 px-3 py-1.5 font-semibold text-white hover:bg-violet-500"
            >
              <UploadCloud className="h-3.5 w-3.5" /> Schedule Video
            </button>
          </div>
        </div>

        {/* Right: 7-Day Activity Bar Visualization */}
        <div className="studio-card flex flex-col justify-between rounded-2xl border border-white/10 p-4 text-xs lg:col-span-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h3 className="font-bold text-white">7-Day Studio Activity (Created • Scheduled • Published)</h3>
              <p className="text-[11px] text-slate-400">Daily video output aur YouTube upload schedule timeline</p>
            </div>
            <div className="flex items-center gap-3 text-[10px] text-slate-300">
              <span className="inline-flex items-center gap-1"><span className="h-2 w-2 rounded-sm bg-emerald-400" /> Created</span>
              <span className="inline-flex items-center gap-1"><span className="h-2 w-2 rounded-sm bg-violet-400" /> Scheduled</span>
              <span className="inline-flex items-center gap-1"><span className="h-2 w-2 rounded-sm bg-rose-500" /> Published</span>
            </div>
          </div>

          <div className="mt-4 grid grid-cols-7 items-end gap-2 pt-2">
            {dailyActivity.map((day) => {
              const cH = day.created > 0 ? Math.max(14, Math.round((day.created / maxDayVal) * 76)) : 4;
              const sH = day.scheduled > 0 ? Math.max(14, Math.round((day.scheduled / maxDayVal) * 76)) : 4;
              const pH = day.published > 0 ? Math.max(14, Math.round((day.published / maxDayVal) * 76)) : 4;
              return (
                <div key={day.date} className="flex flex-col items-center gap-1.5">
                  <div className="flex h-24 w-full items-end justify-center gap-1 rounded-xl border border-white/[0.05] bg-black/25 px-1.5 pb-1.5">
                    <div
                      title={`${day.date} Created: ${day.created}`}
                      className={`w-2.5 rounded-t transition-all duration-300 ${day.created > 0 ? 'bg-emerald-400' : 'bg-white/10'}`}
                      style={{ height: `${cH}px` }}
                    />
                    <div
                      title={`${day.date} Scheduled: ${day.scheduled}`}
                      className={`w-2.5 rounded-t transition-all duration-300 ${day.scheduled > 0 ? 'bg-violet-400' : 'bg-white/10'}`}
                      style={{ height: `${sH}px` }}
                    />
                    <div
                      title={`${day.date} Published: ${day.published}`}
                      className={`w-2.5 rounded-t transition-all duration-300 ${day.published > 0 ? 'bg-rose-500' : 'bg-white/10'}`}
                      style={{ height: `${pH}px` }}
                    />
                  </div>
                  <div className="text-center leading-tight">
                    <div className="text-[10px] font-bold text-slate-200">{day.label}</div>
                    <div className="text-[9px] text-slate-500">{day.created}/{day.scheduled}/{day.published}</div>
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      </div>
    </div>
  );
};
