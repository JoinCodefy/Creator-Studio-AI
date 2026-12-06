import React, { useState } from 'react';
import {
  Activity,
  Bot,
  ChevronRight,
  Download,
  Film,
  FolderPlus,
  HardDrive,
  Layers,
  Play,
  Plus,
  Scissors,
  Sparkles,
  UploadCloud,
  Wand2,
  Wrench,
} from 'lucide-react';
import { JobRecord, PageId, ProjectRecord, VideoRecord } from '../types';
import { api, apiUrl, formatBytes, formatDuration } from '../api/client';
import { EmptyState, StatusPill, StudioButton } from '../components/ui/StudioUI';

interface HomeDashboardPageProps {
  videos: VideoRecord[];
  projects: ProjectRecord[];
  jobs: JobRecord[];
  storage: any;
  gemini: any;
  ollama: any;
  toolsSummary: { installed: number; total: number; missingCore: number } | null;
  onNewProject: () => void;
  onOpenProject: (projectId: string) => void;
  onEditVideo?: (v: VideoRecord) => void;
  onRefreshLibrary?: () => Promise<void>;
  onNavigate: (page: PageId) => void;
  onPreviewVideo: (v: VideoRecord) => void;
  onNotify?: (msg: string, type?: 'ok' | 'err') => void;
}

export const HomeDashboardPage: React.FC<HomeDashboardPageProps> = ({
  videos,
  projects,
  jobs,
  storage,
  gemini,
  ollama,
  toolsSummary,
  onNewProject,
  onOpenProject,
  onEditVideo,
  onRefreshLibrary,
  onNavigate,
  onPreviewVideo,
  onNotify,
}) => {
  const [draggingDrop, setDraggingDrop] = useState(false);
  const [uploadingPct, setUploadingPct] = useState<number | null>(null);
  const [uploadingName, setUploadingName] = useState('');

  const usableVideos = videos.filter((v) => !v.missing);
  const videoById = new Map(usableVideos.map((v) => [v.id, v]));
  const recentProjects = projects.slice(0, 6);
  const recentExports = usableVideos
    .filter((v) => ['edited', 'final_1080p', 'final_2k', 'shorts'].includes(v.category))
    .slice(0, 5);
  const activeJobs = jobs.filter((j) => j.status === 'running' || j.status === 'queued');

  const geminiReady = Boolean(gemini?.has_api_key && gemini?.enabled && !gemini?.quota_exhausted);

  const handleQuickDropFiles = async (files: FileList | null) => {
    if (!files || !files.length) return;
    const list = Array.from(files).filter((f) => f.type.startsWith('video/') || /\.(mp4|mov|mkv|webm|avi)$/i.test(f.name));
    if (list.length === 0) {
      onNotify?.('Drop .mp4, .mov, .mkv, or .webm video files.', 'err');
      return;
    }
    try {
      let lastImported: VideoRecord | null = null;
      for (const f of list) {
        setUploadingName(f.name);
        setUploadingPct(0);
        const res = await api.importUpload(f, 'raw', undefined, (pct) => setUploadingPct(pct));
        if (res?.video) lastImported = res.video;
      }
      await onRefreshLibrary?.();
      onNotify?.(`Imported ${list.length} video(s) into Media Library!`);
      if (lastImported && onEditVideo) onEditVideo(lastImported);
    } catch (e: any) {
      onNotify?.(e.message || 'Upload failed', 'err');
    } finally {
      setUploadingPct(null);
      setUploadingName('');
    }
  };

  return (
    <div className="space-y-6">
      {/* Studio Command Hero + Interactive Quick-Drop Import */}
      <div className="studio-hero-mesh studio-card grid gap-5 rounded-2xl p-6 lg:grid-cols-12 lg:items-center">
        <div className="space-y-3 lg:col-span-7">
          <div className="inline-flex items-center gap-2 rounded-full border border-indigo-400/30 bg-indigo-500/10 px-3 py-1 text-[11px] font-semibold text-indigo-200">
            <Sparkles className="h-3.5 w-3.5 text-indigo-400" />
            Creator Studio AI • Local Post-Production Suite
          </div>
          <h1 className="text-2xl font-extrabold tracking-tight text-white sm:text-3xl">
            Edit faster with AI timelines &amp; local precision
          </h1>
          <p className="max-w-xl text-xs leading-relaxed text-slate-400">
            Cut dead air, style word-pop captions, grade with live LUT split-wipe preview, drop Smart B-Roll &amp; SFX, and render locally with GPU FFmpeg.
          </p>
          <div className="flex flex-wrap items-center gap-2.5 pt-1">
            <StudioButton variant="ai" size="md" onClick={onNewProject}>
              <Plus className="h-4 w-4" /> Create New Project
            </StudioButton>
            <StudioButton variant="secondary" size="md" onClick={() => onNavigate('editor')}>
              <Layers className="h-4 w-4 text-blue-400" /> Open Video Editor
            </StudioButton>
            <StudioButton variant="ghost" size="md" onClick={() => onNavigate('projects')}>
              All Projects ({projects.length}) <ChevronRight className="h-3.5 w-3.5" />
            </StudioButton>
          </div>
        </div>

        {/* Interactive Drag & Drop Footage Importer */}
        <label
          onDragOver={(e) => {
            e.preventDefault();
            setDraggingDrop(true);
          }}
          onDragLeave={() => setDraggingDrop(false)}
          onDrop={(e) => {
            e.preventDefault();
            setDraggingDrop(false);
            handleQuickDropFiles(e.dataTransfer.files);
          }}
          className={`flex cursor-pointer flex-col items-center justify-center rounded-2xl border-2 border-dashed p-6 text-center transition lg:col-span-5 ${
            draggingDrop
              ? 'border-indigo-400 bg-indigo-500/15 shadow-inner'
              : 'border-white/15 bg-[#07090D]/70 hover:border-indigo-400/50 hover:bg-[#0B0E15]'
          }`}
        >
          <input
            type="file"
            accept="video/*"
            multiple
            className="hidden"
            onChange={(e) => {
              handleQuickDropFiles(e.target.files);
              e.target.value = '';
            }}
          />
          <div className="mb-2.5 rounded-xl border border-indigo-400/25 bg-indigo-500/15 p-3 text-indigo-300">
            <UploadCloud className="h-6 w-6" />
          </div>
          {uploadingPct !== null ? (
            <div className="w-full max-w-xs space-y-2">
              <div className="truncate text-xs font-semibold text-white">Importing {uploadingName}... {uploadingPct}%</div>
              <div className="h-1.5 w-full overflow-hidden rounded-full bg-white/10">
                <div className="h-full bg-indigo-500 transition-all" style={{ width: `${uploadingPct}%` }} />
              </div>
            </div>
          ) : (
            <>
              <div className="text-xs font-bold text-white">Drop raw footage here to start editing</div>
              <div className="mt-1 text-[11px] text-slate-400">Supports MP4, MOV, MKV, WebM • Zero cloud upload required</div>
            </>
          )}
        </label>
      </div>

      {/* 4 Quick-Launch Creator Workflows */}
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        {[
          {
            title: 'AI Auto Edit & Wizard',
            desc: 'Guided 16:9 / 9:16 timeline + cuts + subtitles',
            icon: Wand2,
            accent: 'text-indigo-400 bg-indigo-500/15 border-indigo-500/25',
            action: onNewProject,
          },
          {
            title: 'Viral Shorts & Reels',
            desc: 'Extract vertical 9:16 hooks with animated captions',
            icon: Scissors,
            accent: 'text-pink-400 bg-pink-500/15 border-pink-500/25',
            action: () => onNavigate('ai_studio'),
          },
          {
            title: 'Smart Media Director',
            desc: 'Auto-place B-Roll, PIP overlays, SFX & BGM',
            icon: FolderPlus,
            accent: 'text-cyan-400 bg-cyan-500/15 border-cyan-500/25',
            action: () => onNavigate('ai_studio'),
          },
          {
            title: 'Agent Control Center',
            desc: '16-agent pipeline with Auto Pilot & tool inspector',
            icon: Bot,
            accent: 'text-emerald-400 bg-emerald-500/15 border-emerald-500/25',
            action: () => onNavigate('tools_agents'),
          },
        ].map((wf) => {
          const Icon = wf.icon;
          return (
            <button
              key={wf.title}
              onClick={wf.action}
              className="studio-card group flex items-start gap-3 rounded-xl p-4 text-left transition hover:-translate-y-0.5 hover:border-indigo-400/40"
            >
              <div className={`rounded-xl border p-2.5 ${wf.accent}`}>
                <Icon className="h-4 w-4" />
              </div>
              <div className="min-w-0">
                <div className="flex items-center gap-1 text-xs font-bold text-white group-hover:text-indigo-200">
                  {wf.title} <ChevronRight className="h-3 w-3 opacity-0 transition group-hover:opacity-100" />
                </div>
                <div className="mt-0.5 text-[11px] leading-snug text-slate-400">{wf.desc}</div>
              </div>
            </button>
          );
        })}
      </div>

      {/* System & AI Connectivity Telemetry Strip */}
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <button
          onClick={() => onNavigate('media')}
          className="studio-well flex items-center justify-between rounded-xl p-3.5 text-left text-xs transition hover:border-white/20"
        >
          <div>
            <div className="text-[10px] font-semibold uppercase tracking-wider text-slate-500">Workspace Storage</div>
            <div className="mt-0.5 text-sm font-bold text-white tabular-nums">
              {(() => {
                const freeGb = storage?.resources?.disk_free_gb ?? storage?.disk_free_gb;
                return freeGb ? `${Number(freeGb).toFixed(1)} GB free` : '--';
              })()}
            </div>
            <div className="mt-0.5 text-[11px] text-slate-400">{usableVideos.length} media files indexed</div>
          </div>
          <HardDrive className="h-5 w-5 text-slate-500" />
        </button>

        <button
          onClick={() => onNavigate('settings')}
          className="studio-well flex items-center justify-between rounded-xl p-3.5 text-left text-xs transition hover:border-white/20"
        >
          <div>
            <div className="text-[10px] font-semibold uppercase tracking-wider text-slate-500">Gemini Cloud AI</div>
            <div className="mt-1">
              <StatusPill tone={geminiReady ? 'ok' : gemini?.quota_exhausted ? 'warn' : 'neutral'}>
                {geminiReady ? 'Free Tier Ready' : gemini?.quota_exhausted ? 'Quota -> Ollama' : 'Offline Mode'}
              </StatusPill>
            </div>
            <div className="mt-1 truncate text-[11px] text-slate-400">{gemini?.selected_model || 'Configure Key'}</div>
          </div>
          <Sparkles className="h-5 w-5 text-indigo-400" />
        </button>

        <button
          onClick={() => onNavigate('settings')}
          className="studio-well flex items-center justify-between rounded-xl p-3.5 text-left text-xs transition hover:border-white/20"
        >
          <div>
            <div className="text-[10px] font-semibold uppercase tracking-wider text-slate-500">Ollama Local LLM</div>
            <div className="mt-1">
              <StatusPill tone={ollama?.running ? 'ok' : ollama?.cli_installed ? 'warn' : 'neutral'}>
                {ollama?.running ? 'Running Locally' : ollama?.cli_installed ? 'Installed (Idle)' : 'Not Installed'}
              </StatusPill>
            </div>
            <div className="mt-1 truncate text-[11px] text-slate-400">{ollama?.selected_model || '127.0.0.1:11434'}</div>
          </div>
          <Bot className="h-5 w-5 text-slate-400" />
        </button>

        <button
          onClick={() => onNavigate('tools_agents')}
          className="studio-well flex items-center justify-between rounded-xl p-3.5 text-left text-xs transition hover:border-white/20"
        >
          <div>
            <div className="text-[10px] font-semibold uppercase tracking-wider text-slate-500">Engine &amp; Queue</div>
            <div className="mt-1">
              <StatusPill tone={toolsSummary?.missingCore ? 'warn' : 'ok'}>
                {toolsSummary ? `${toolsSummary.installed}/${toolsSummary.total} Tools Ready` : 'Checking...'}
              </StatusPill>
            </div>
            <div className="mt-1 text-[11px] text-slate-400">
              {activeJobs.length > 0 ? `${activeJobs.length} job(s) running` : 'Render queue idle'}
            </div>
          </div>
          <Wrench className="h-5 w-5 text-slate-400" />
        </button>
      </div>

      {/* Recent Projects Showcase */}
      <div className="space-y-3">
        <div className="flex items-center justify-between">
          <h2 className="flex items-center gap-2 text-sm font-bold text-white">
            <Layers className="h-4 w-4 text-indigo-400" /> Recent Studio Projects
          </h2>
          {projects.length > 0 && (
            <StudioButton variant="ghost" size="xs" onClick={() => onNavigate('projects')}>
              Manage All Projects
            </StudioButton>
          )}
        </div>

        {recentProjects.length === 0 ? (
          <EmptyState
            icon={Film}
            title="No editing projects yet"
            description="Drop a video above or launch the Project Wizard to create your first 16:9 or 9:16 timeline."
            action={
              <StudioButton variant="ai" onClick={onNewProject}>
                <Plus className="h-3.5 w-3.5" /> Create New Project
              </StudioButton>
            }
          />
        ) : (
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
            {recentProjects.map((p) => {
              const src = p.source_video_id ? videoById.get(p.source_video_id) : undefined;
              const aspect = p.timeline?.aspect_ratio || (p.height > p.width ? '9:16' : '16:9');
              const clipCount = p.timeline?.clips?.length || 0;
              return (
                <div
                  key={p.id}
                  onClick={() => onOpenProject(p.id)}
                  className="studio-card group flex cursor-pointer flex-col overflow-hidden rounded-2xl transition duration-200 hover:-translate-y-0.5 hover:border-indigo-400/45"
                >
                  <div className="relative aspect-video w-full overflow-hidden bg-[#06080C]">
                    {src?.thumbnail_path ? (
                      <img
                        src={apiUrl(`/api/library/videos/${src.id}/thumbnail?t=${encodeURIComponent(src.modified_at)}`)}
                        alt={p.name}
                        className="h-full w-full object-cover transition duration-500 group-hover:scale-105"
                      />
                    ) : (
                      <div className="flex h-full items-center justify-center text-slate-700">
                        <Film className="h-9 w-9" />
                      </div>
                    )}
                    <div className="pointer-events-none absolute inset-0 bg-gradient-to-t from-black/80 via-transparent to-black/25" />
                    <div className="absolute top-2.5 right-2.5 flex gap-1.5">
                      <StatusPill tone="neutral">{aspect}</StatusPill>
                    </div>
                    <div className="absolute bottom-2 left-2.5 font-mono text-[10px] font-semibold text-slate-200">
                      {clipCount} clip{clipCount === 1 ? '' : 's'}
                    </div>
                  </div>
                  <div className="flex flex-1 flex-col justify-between gap-3 p-4 text-xs">
                    <div>
                      <div className="truncate text-sm font-bold text-white group-hover:text-indigo-200">{p.name}</div>
                      <div className="mt-1 flex flex-wrap items-center gap-2 text-[11px] text-slate-400 tabular-nums">
                        <span>{p.width}×{p.height}</span>
                        <span>•</span>
                        <span>{new Date(p.updated_at).toLocaleDateString()}</span>
                      </div>
                    </div>
                    <div className="flex items-center justify-between gap-2 pt-1">
                      <StatusPill tone={p.status === 'exported' ? 'ok' : 'active'}>{p.status}</StatusPill>
                      <StudioButton variant="primary" size="xs">
                        Open Editor
                      </StudioButton>
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>

      {/* Bottom 2 Columns: Recent Exports & Active Processing Queue */}
      <div className="grid gap-4 lg:grid-cols-2">
        <div className="studio-card space-y-3 rounded-2xl p-4 text-xs">
          <div className="flex items-center justify-between">
            <h3 className="flex items-center gap-1.5 text-sm font-bold text-white">
              <Download className="h-4 w-4 text-emerald-400" /> Recent Exports
            </h3>
            <StudioButton variant="ghost" size="xs" onClick={() => onNavigate('media')}>
              Media Library
            </StudioButton>
          </div>
          {recentExports.length === 0 ? (
            <div className="py-6 text-center text-slate-500">No exported renders yet.</div>
          ) : (
            <div className="divide-y divide-white/[0.06]">
              {recentExports.map((v) => (
                <div key={v.id} className="flex items-center justify-between gap-3 py-2.5">
                  <div className="min-w-0">
                    <div className="truncate font-semibold text-white">{v.title}</div>
                    <div className="text-[11px] text-slate-400 tabular-nums">
                      {v.width}×{v.height} • {formatDuration(v.duration)} • {formatBytes(v.file_size)}
                    </div>
                  </div>
                  <StudioButton variant="secondary" size="xs" onClick={() => onPreviewVideo(v)}>
                    <Play className="h-3 w-3" /> Play
                  </StudioButton>
                </div>
              ))}
            </div>
          )}
        </div>

        <div className="studio-card space-y-3 rounded-2xl p-4 text-xs">
          <div className="flex items-center justify-between">
            <h3 className="flex items-center gap-1.5 text-sm font-bold text-white">
              <Activity className="h-4 w-4 text-blue-400" /> Render &amp; AI Queue
            </h3>
            <StudioButton variant="ghost" size="xs" onClick={() => onNavigate('render_queue')}>
              Open Queue
            </StudioButton>
          </div>
          {jobs.length === 0 ? (
            <div className="py-6 text-center text-slate-500">No recent background tasks.</div>
          ) : (
            <div className="divide-y divide-white/[0.06]">
              {jobs.slice(0, 5).map((j) => (
                <div key={j.id} className="space-y-1.5 py-2.5">
                  <div className="flex items-center justify-between gap-2">
                    <div className="min-w-0">
                      <div className="truncate font-semibold text-white">{j.title || j.job_type}</div>
                      <div className="text-[11px] text-slate-400">{j.stage}</div>
                    </div>
                    <StatusPill tone={j.status === 'completed' ? 'ok' : j.status === 'failed' ? 'err' : 'active'}>
                      {Math.round(j.progress)}% • {j.status}
                    </StatusPill>
                  </div>
                  {(j.status === 'running' || j.status === 'queued') && (
                    <div className="h-1 w-full overflow-hidden rounded-full bg-white/10">
                      <div className="h-full rounded-full bg-indigo-500 transition-all" style={{ width: `${j.progress}%` }} />
                    </div>
                  )}
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  );
};
