import React from 'react';
import {
  Activity,
  ArrowUpRight,
  Bot,
  Cpu,
  Film,
  FolderOpen,
  HardDrive,
  Layers,
  Scissors,
  Sparkles,
  UploadCloud,
  Wand2,
} from 'lucide-react';
import { JobRecord, PageId, VideoRecord } from '../types';
import { formatBytes } from '../api/client';

interface DashboardPageProps {
  videos: VideoRecord[];
  jobs: JobRecord[];
  hardware: any;
  storage: any;
  gemini: any;
  ollama: any;
  onNavigate: (page: PageId) => void;
}

export const DashboardPage: React.FC<DashboardPageProps> = ({
  videos,
  jobs,
  hardware,
  storage,
  gemini,
  ollama,
  onNavigate,
}) => {
  const rawCount = videos.filter((v) => v.category === 'raw').length;
  const editedCount = videos.filter((v) => ['edited', 'final_1080p', 'final_2k'].includes(v.category)).length;
  const shortsCount = videos.filter((v) => v.category === 'shorts').length;
  const refCount = videos.filter((v) => v.category === 'reference').length;
  const activeJobs = jobs.filter((j) => j.status === 'running' || j.status === 'queued');

  const kpis: Array<{
    page: PageId;
    label: string;
    value: number;
    icon: React.FC<{ className?: string }>;
    accent: string;
    bg: string;
  }> = [
    { page: 'media', label: 'Raw Footage', value: rawCount, icon: Film, accent: 'text-sky-400', bg: 'from-sky-500/15 to-transparent' },
    { page: 'media', label: 'Edited & Final', value: editedCount, icon: Layers, accent: 'text-indigo-400', bg: 'from-indigo-500/15 to-transparent' },
    { page: 'ai_studio', label: 'Vertical Shorts', value: shortsCount, icon: Scissors, accent: 'text-pink-400', bg: 'from-pink-500/15 to-transparent' },
    { page: 'media', label: 'Reference Clips', value: refCount, icon: Sparkles, accent: 'text-amber-400', bg: 'from-amber-500/15 to-transparent' },
    { page: 'render_queue', label: 'Active Agent Jobs', value: activeJobs.length, icon: Activity, accent: 'text-emerald-400', bg: 'from-emerald-500/15 to-transparent' },
  ];

  return (
    <div className="space-y-6">
      {/* Hero Banner */}
      <div className="studio-card relative overflow-hidden rounded-3xl p-7">
        <div className="pointer-events-none absolute -top-24 -right-20 h-64 w-64 rounded-full bg-indigo-500/20 blur-3xl" />
        <div className="pointer-events-none absolute -bottom-24 left-1/3 h-56 w-56 rounded-full bg-fuchsia-500/10 blur-3xl" />
        <div className="relative flex flex-wrap items-center justify-between gap-5">
          <div className="max-w-2xl">
            <div className="inline-flex items-center gap-2 rounded-full border border-indigo-400/30 bg-indigo-500/15 px-3 py-1 text-[11px] font-semibold uppercase tracking-[0.14em] text-indigo-200">
              <Sparkles className="h-3.5 w-3.5" /> Local-First AI Video Production Studio
            </div>
            <h1 className="mt-3 text-3xl font-extrabold tracking-tight text-white">Creator Studio AI</h1>
            <p className="mt-1.5 text-sm leading-relaxed text-slate-300">
              Clone creator styles from links or local clips, auto-edit with Gemini Free Tier or offline Ollama, cut 9:16 face-tracked Shorts, refine on a multi-track NLE timeline, and publish privately to YouTube.
            </p>
          </div>
          <div className="flex flex-wrap gap-2.5">
            <button
              onClick={() => onNavigate('ai_studio')}
              className="flex items-center gap-2 rounded-xl bg-gradient-to-r from-indigo-600 via-violet-600 to-fuchsia-600 px-4 py-2.5 text-xs font-bold text-white shadow-[0_6px_24px_rgba(99,102,241,0.4)] transition hover:brightness-110"
            >
              <Wand2 className="h-4 w-4" /> AI Auto-Edit
            </button>
            <button
              onClick={() => onNavigate('ai_studio')}
              className="flex items-center gap-2 rounded-xl border border-pink-400/30 bg-pink-500/15 px-4 py-2.5 text-xs font-semibold text-pink-200 transition hover:bg-pink-500/25"
            >
              <Scissors className="h-4 w-4" /> YouTube to Shorts
            </button>
            <button
              onClick={() => onNavigate('editor')}
              className="flex items-center gap-2 rounded-xl border border-white/10 bg-white/5 px-4 py-2.5 text-xs font-semibold text-slate-100 transition hover:bg-white/10"
            >
              <Layers className="h-4 w-4" /> Timeline Editor
            </button>
          </div>
        </div>
      </div>

      {/* First-Run Local PC Readiness & Workspace Summary */}
      <div className="studio-card flex flex-wrap items-center justify-between gap-3 rounded-2xl border-emerald-500/25 bg-emerald-950/15 px-5 py-3.5 text-xs">
        <div className="flex flex-wrap items-center gap-3">
          <span className="rounded-full bg-emerald-500/20 px-2.5 py-0.5 font-bold text-emerald-300">100% Local PC Workspace</span>
          <span className="text-slate-300">
            Folder: <strong className="font-mono text-white">{storage?.storage_root || 'AI Video Editor'}</strong>
          </span>
          <span className="text-slate-400">
            Encoders: <strong className="text-emerald-300">{(hardware?.ffmpeg?.working_hardware_encoders || []).join(', ') || 'CPU x264'}</strong>
          </span>
        </div>
        <button
          onClick={() => onNavigate('settings')}
          className="rounded-xl border border-white/10 bg-white/5 px-3 py-1.5 font-semibold text-slate-200 transition hover:bg-white/10"
        >
          Workspace, Brand Kit &amp; Speech Setup →
        </button>
      </div>

      {/* KPI Metrics Grid */}
      <div className="grid grid-cols-2 gap-4 lg:grid-cols-5">
        {kpis.map((k) => {
          const Icon = k.icon;
          return (
            <button
              key={k.page}
              onClick={() => onNavigate(k.page)}
              className={`studio-card group relative overflow-hidden rounded-2xl bg-gradient-to-br ${k.bg} p-4 text-left transition hover:-translate-y-0.5 hover:border-white/20`}
            >
              <div className="flex items-center justify-between text-xs text-slate-400">
                <span className="font-medium">{k.label}</span>
                <Icon className={`h-4 w-4 ${k.accent}`} />
              </div>
              <div className="mt-3 flex items-baseline justify-between">
                <span className="text-3xl font-extrabold tracking-tight text-white tabular-nums">{k.value}</span>
                <ArrowUpRight className="h-3.5 w-3.5 text-slate-600 transition group-hover:text-slate-300" />
              </div>
            </button>
          );
        })}
      </div>

      {/* Workflows + AI Engines Status */}
      <div className="grid gap-5 lg:grid-cols-3">
        <div className="studio-card rounded-2xl p-5 lg:col-span-2">
          <div className="flex items-center justify-between">
            <h2 className="text-xs font-bold uppercase tracking-[0.14em] text-slate-400">Core Production Workflows</h2>
            <button onClick={() => onNavigate('media')} className="text-xs font-medium text-indigo-300 hover:underline">
              Open Media Library →
            </button>
          </div>
          <div className="mt-4 grid gap-3.5 sm:grid-cols-3">
            <div className="studio-well flex flex-col justify-between rounded-2xl p-4 transition hover:border-indigo-400/30">
              <div>
                <div className="text-[10px] font-bold uppercase tracking-widest text-indigo-400">Workflow A</div>
                <h3 className="mt-1.5 text-sm font-bold text-white">Creator Style Cloner</h3>
                <p className="mt-1.5 text-xs leading-relaxed text-slate-400">
                  Paste creator YouTube/Shorts links or upload 2–3 clips → extract color, cuts &amp; captions → edit 16:9 or 9:16 videos.
                </p>
              </div>
              <button onClick={() => onNavigate('templates')} className="mt-4 text-left text-xs font-semibold text-indigo-300 hover:text-indigo-200">
                Open Style Analyzer →
              </button>
            </div>

            <div className="studio-well flex flex-col justify-between rounded-2xl p-4 transition hover:border-pink-400/30">
              <div>
                <div className="text-[10px] font-bold uppercase tracking-widest text-pink-400">Workflow B</div>
                <h3 className="mt-1.5 text-sm font-bold text-white">YouTube Link &rarr; 9:16 Short Project</h3>
                <p className="mt-1.5 text-xs leading-relaxed text-slate-400">
                  Paste 16:9 YouTube URL or local video &rarr; auto-create 9:16 project (15s–60s) &rarr; AI Auto-Pilot &amp; Timeline Editor.
                </p>
              </div>
              <button onClick={() => onNavigate('ai_studio')} className="mt-4 text-left text-xs font-semibold text-pink-300 hover:text-pink-200">
                Open Shorts Studio →
              </button>
            </div>

            <div className="studio-well flex flex-col justify-between rounded-2xl p-4 transition hover:border-emerald-400/30">
              <div>
                <div className="text-[10px] font-bold uppercase tracking-widest text-emerald-400">Workflow C</div>
                <h3 className="mt-1.5 text-sm font-bold text-white">NLE &amp; Private Publish</h3>
                <p className="mt-1.5 text-xs leading-relaxed text-slate-400">
                  Live LUT preview, FFmpeg quick render, 1080p/2K export with ETA, 10-point QC &amp; OAuth YouTube private publish.
                </p>
              </div>
              <button onClick={() => onNavigate('publish')} className="mt-4 text-left text-xs font-semibold text-emerald-300 hover:text-emerald-200">
                Open YouTube Studio →
              </button>
            </div>
          </div>

          <h3 className="mt-6 text-[11px] font-bold uppercase tracking-[0.14em] text-slate-400">Local Creator-Studio-AI Folders</h3>
          <div className="mt-2.5 grid gap-2 sm:grid-cols-3">
            {(storage?.folders || []).map((f: any) => (
              <div key={f.folder} className="studio-well flex items-center justify-between rounded-xl px-3 py-2.5 text-xs">
                <div className="flex items-center gap-2 text-slate-200 min-w-0">
                  <FolderOpen className="h-3.5 w-3.5 shrink-0 text-amber-400" />
                  <span className="truncate">{f.folder}</span>
                </div>
                <span className="shrink-0 font-mono text-[11px] text-slate-400 tabular-nums">
                  {f.file_count} ({formatBytes(f.size_bytes)})
                </span>
              </div>
            ))}
          </div>
        </div>

        {/* AI & Hardware Status Card */}
        <div className="studio-card flex flex-col justify-between space-y-4 rounded-2xl p-5">
          <div>
            <h2 className="text-xs font-bold uppercase tracking-[0.14em] text-slate-400">AI &amp; Hardware Health</h2>
            <div className="mt-3.5 space-y-2.5 text-xs">
              <div className="studio-well flex items-center justify-between rounded-xl p-3">
                <div className="flex items-center gap-2.5 min-w-0">
                  <Sparkles className="h-4 w-4 shrink-0 text-indigo-400" />
                  <div className="min-w-0">
                    <div className="font-semibold text-slate-100">Gemini Free-Tier API</div>
                    <div className="truncate text-[11px] text-slate-500">{gemini?.settings?.selected_model || 'Not configured'}</div>
                  </div>
                </div>
                <span
                  className={`shrink-0 rounded-full px-2.5 py-0.5 text-[10px] font-bold ${
                    gemini?.settings?.quota_exhausted
                      ? 'bg-amber-500/20 text-amber-300'
                      : gemini?.settings?.enabled && gemini?.settings?.has_api_key
                        ? 'bg-emerald-500/20 text-emerald-300'
                        : 'bg-white/5 text-slate-400'
                  }`}
                >
                  {gemini?.settings?.quota_exhausted ? 'Quota Halted' : gemini?.settings?.enabled ? 'Ready' : 'Off'}
                </span>
              </div>

              <div className="studio-well flex items-center justify-between rounded-xl p-3">
                <div className="flex items-center gap-2.5 min-w-0">
                  <Bot className="h-4 w-4 shrink-0 text-emerald-400" />
                  <div className="min-w-0">
                    <div className="font-semibold text-slate-100">Ollama Offline Runtime</div>
                    <div className="truncate text-[11px] text-slate-500">
                      {ollama?.selected_model || (ollama?.running ? 'Running (no model pulled)' : 'Not running')}
                    </div>
                  </div>
                </div>
                <span
                  className={`shrink-0 rounded-full px-2.5 py-0.5 text-[10px] font-bold ${
                    ollama?.running ? 'bg-emerald-500/20 text-emerald-300' : 'bg-white/5 text-slate-400'
                  }`}
                >
                  {ollama?.running ? 'Online' : ollama?.cli_installed ? 'Stopped' : 'Not Installed'}
                </span>
              </div>

              <div className="studio-well rounded-xl p-3 space-y-1.5">
                <div className="flex items-center gap-2 font-semibold text-slate-100">
                  <Cpu className="h-4 w-4 shrink-0 text-sky-400" />
                  <span className="truncate">{hardware?.cpu?.name || 'Detecting CPU...'}</span>
                </div>
                <div className="flex items-center justify-between text-[11px] text-slate-400 tabular-nums">
                  <span>RAM: {hardware?.ram?.total_gb || 0} GB</span>
                  <span>Encoder: {hardware?.ffmpeg?.recommended_h264_encoder || 'libx264'}</span>
                </div>
                <div className="flex items-center gap-1.5 text-[11px] text-slate-400 tabular-nums">
                  <HardDrive className="h-3.5 w-3.5 text-slate-500" />
                  <span>Disk Free: {hardware?.disk?.free_gb || 0} GB</span>
                </div>
              </div>
            </div>
          </div>

          <button
            onClick={() => onNavigate('settings')}
            className="flex w-full items-center justify-center gap-2 rounded-xl border border-white/10 bg-white/[0.05] py-2.5 text-xs font-semibold text-slate-200 transition hover:bg-white/10"
          >
            <UploadCloud className="h-3.5 w-3.5" /> Configure Hardware &amp; Models
          </button>
        </div>
      </div>
    </div>
  );
};
