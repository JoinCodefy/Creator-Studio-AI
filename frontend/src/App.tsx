import React, { useEffect, useState } from 'react';
import {
  Activity,
  AlertTriangle,
  Bot,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Cpu,
  Film,
  FolderOpen,
  Home,
  Keyboard,
  Laptop,
  Layers,
  Palette,
  Plus,
  Radio,
  RefreshCw,
  Search,
  Settings,
  Sparkles,
  Wand2,
  XCircle,
  Youtube,
} from 'lucide-react';
import { JobRecord, PageId, ProjectRecord, VideoRecord } from './types';
import { api, getApiBase, probeEngineHealth } from './api/client';
import {
  DEFAULT_LOCAL_ENGINE_URL,
  getClientGeminiKey,
  isRemoteWebOrigin,
  loadClientGeminiPrefs,
  saveClientGeminiPrefs,
  setEngineBaseUrl,
} from './utils/clientStorage';
import { VideoPreviewModal } from './components/VideoPreviewModal';
import { NewProjectWizardModal } from './components/NewProjectWizardModal';
import { CommandPaletteModal } from './components/CommandPaletteModal';
import { ConnectWorkspaceModal } from './components/ConnectWorkspaceModal';
import { consumePendingGoogleRelayToken } from './components/GoogleSignInButton';
import { KbdBadge, ShortcutsModal, StudioButton } from './components/ui/StudioUI';
import { HomeDashboardPage } from './pages/HomeDashboardPage';
import { ProjectsPage } from './pages/ProjectsPage';
import { TimelineEditorPage } from './pages/TimelineEditorPage';
import { AiStudioHubPage } from './pages/AiStudioHubPage';
import { LibraryPage } from './pages/LibraryPage';
import { StyleProfilesPage } from './pages/StyleProfilesPage';
import { BrandKitStudioPage } from './pages/BrandKitStudioPage';
import { RenderQueuePage } from './pages/RenderQueuePage';
import { PublishStudioPage } from './pages/PublishStudioPage';
import { ToolsAgentsHubPage } from './pages/ToolsAgentsHubPage';
import { SettingsHubPage } from './pages/SettingsHubPage';
import { ExportCenterPage } from './pages/ExportCenterPage';
import { ObsLivePage } from './pages/ObsLivePage';

const NAV_GROUPS: Array<{
  title: string;
  items: Array<{ id: PageId; label: string; icon: React.FC<{ className?: string }> }>;
}> = [
  {
    title: 'Create',
    items: [
      { id: 'home', label: 'Home Studio', icon: Home },
      { id: 'projects', label: 'Projects', icon: FolderOpen },
      { id: 'editor', label: 'AI Video Editor', icon: Layers },
      { id: 'ai_studio', label: 'AI Studio Hub', icon: Wand2 },
      { id: 'obs_live', label: 'OBS Live Shorts', icon: Radio },
    ],
  },
  {
    title: 'Assets',
    items: [
      { id: 'media', label: 'Media Library', icon: Film },
      { id: 'templates', label: 'Templates', icon: Sparkles },
      { id: 'brand_kit', label: 'Brand Kit', icon: Palette },
    ],
  },
  {
    title: 'Studio',
    items: [
      { id: 'render_queue', label: 'Render Queue', icon: Activity },
      { id: 'publish', label: 'YouTube Connect', icon: Youtube },
      { id: 'tools_agents', label: 'Tools & Agents', icon: Bot },
      { id: 'settings', label: 'Settings', icon: Settings },
    ],
  },
];

const NAV_ITEMS = NAV_GROUPS.flatMap((g) => g.items);

export function App() {
  const [page, setPage] = useState<PageId>('home');
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);

  const [videos, setVideos] = useState<VideoRecord[]>([]);
  const [projects, setProjects] = useState<ProjectRecord[]>([]);
  const [jobs, setJobs] = useState<JobRecord[]>([]);
  const [hardware, setHardware] = useState<any>(null);
  const [storage, setStorage] = useState<any>(null);
  const [gemini, setGemini] = useState<any>(null);
  const [ollama, setOllama] = useState<any>(null);
  const [toolsSummary, setToolsSummary] = useState<{ installed: number; total: number; missingCore: number } | null>(null);
  const [ytConnected, setYtConnected] = useState(false);
  const [healthInfo, setHealthInfo] = useState<any>(null);
  const [showConnectModal, setShowConnectModal] = useState(false);

  const [previewVideo, setPreviewVideo] = useState<VideoRecord | null>(null);
  const [selectedVideo, setSelectedVideo] = useState<VideoRecord | null>(null);
  const [selectedStyleId, setSelectedStyleId] = useState<string>('');
  const [selectedTimelineProjId, setSelectedTimelineProjId] = useState<string>('');
  const [selectedExportProjId, setSelectedExportProjId] = useState<string>('');
  const [showNewWizard, setShowNewWizard] = useState(false);
  const [wizardInitialFormat, setWizardInitialFormat] = useState<'landscape' | 'portrait' | null>(null);
  const [showShortcuts, setShowShortcuts] = useState(false);
  const [showPalette, setShowPalette] = useState(false);
  const [toast, setToast] = useState<{ msg: string; type: 'ok' | 'err' } | null>(null);

  const notify = (msg: string, type: 'ok' | 'err' = 'ok') => {
    setToast({ msg, type });
    setTimeout(() => setToast(null), 5000);
  };

  const refreshProjects = async () => {
    try {
      const pRes = await api.listProjects();
      setProjects(pRes.projects || []);
    } catch {
      // ignore if still starting up
    }
  };

  const refreshLibrary = async () => {
    const [vRes, stRes, pRes] = await Promise.all([
      api.listVideos(),
      api.storage(),
      api.listProjects().catch(() => ({ projects: [] })),
    ]);
    setVideos(vRes.videos || []);
    setStorage(stRes);
    setProjects(pRes.projects || []);
  };

  const refreshAll = async () => {
    try {
      let curBase = getApiBase();
      let h = await probeEngineHealth(curBase, 1600);
      if (!h && isRemoteWebOrigin() && !curBase) {
        const localProbe = await probeEngineHealth(DEFAULT_LOCAL_ENGINE_URL, 1500);
        if (localProbe) {
          setEngineBaseUrl(DEFAULT_LOCAL_ENGINE_URL);
          h = localProbe;
        }
      }
      setHealthInfo(h);
      if (!h) {
        if (isRemoteWebOrigin()) {
          setShowConnectModal(true);
        }
        return;
      }

      // 1. Hydrate instant database-backed workspace state first so Home & Projects render immediately
      const [vRes, pRes, jRes, stRes] = await Promise.all([
        api.listVideos(),
        api.listProjects().catch(() => ({ projects: [] })),
        api.jobs().catch(() => ({ jobs: [] })),
        api.storage().catch(() => null),
      ]);
      setVideos(vRes.videos || []);
      setProjects(pRes.projects || []);
      setJobs(jRes.jobs || []);
      if (stRes) setStorage(stRes);
      await consumePendingGoogleRelayToken().catch(() => null);
      api.youtubeStatus().then((ys) => setYtConnected(Boolean(ys?.connected))).catch(() => {});

      // 2. Hydrate AI & Hardware probes asynchronously without blocking UI
      api
        .hardware()
        .then((hwRes) => setHardware(hwRes))
        .catch(() => {});
      api
        .getOllama()
        .then((olRes) => setOllama(olRes))
        .catch(() => {});
      api
        .controlTools(false)
        .then((toolsRes) => {
          if (!toolsRes) return;
          const missingCore = (toolsRes.tools || []).filter((t: any) => t.core_protected && !t.installed).length;
          setToolsSummary({
            installed: toolsRes.installed_count,
            total: toolsRes.total,
            missingCore,
          });
        })
        .catch(() => {});

      let gemRes = await api.getGemini().catch(() => null);
      const localKey = getClientGeminiKey();
      const localPrefs = loadClientGeminiPrefs();
      if (gemRes?.settings && !gemRes.settings.has_api_key && localKey) {
        const canSyncLocalVault =
          (window.location.hostname === '127.0.0.1' || window.location.hostname === 'localhost') &&
          !gemRes.settings.shared_multiuser_isolated;
        if (canSyncLocalVault) {
          await api
            .updateGemini({
              api_key: localKey,
              enabled: localPrefs?.enabled ?? true,
              selected_model: localPrefs?.selected_model || undefined,
            })
            .catch(() => {});
          gemRes = await api.getGemini().catch(() => gemRes);
        }
      }
      if (gemRes?.settings?.has_api_key) {
        saveClientGeminiPrefs({
          enabled: gemRes.settings.enabled,
          selected_model: gemRes.settings.selected_model,
          local_fallback_enabled: gemRes.settings.local_fallback_enabled,
          allow_cloud_media_upload: gemRes.settings.allow_cloud_media_upload,
        });
      }
      if (gemRes) setGemini(gemRes?.settings || gemRes);
    } catch (e: any) {
      if (!isRemoteWebOrigin()) {
        notify(`Backend connection check: ${e.message}`, 'err');
      }
    }
  };

  useEffect(() => {
    refreshAll();
    const id = setInterval(() => {
      api.jobs().then((r) => setJobs(r.jobs || [])).catch(() => {});
    }, 3500);
    return () => clearInterval(id);
  }, []);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        setShowPalette((p) => !p);
        return;
      }
      const tag = (e.target as HTMLElement | null)?.tagName;
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return;
      if (e.key === '?') {
        e.preventDefault();
        setShowShortcuts((s) => !s);
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  const isEditorView = page === 'editor';
  const slimRail = sidebarCollapsed || isEditorView;
  const activeJobCount = jobs.filter((j) => j.status === 'running' || j.status === 'queued').length;
  const activeNav = NAV_ITEMS.find((n) => n.id === page);
  const headerTitle = page === 'export' ? 'Export Studio' : activeNav?.label || 'Creator Studio AI';
  const gpuEncoderLabel = hardware?.preferred_video_encoder === 'h264_nvenc'
    ? 'NVENC GPU'
    : hardware?.preferred_video_encoder && hardware.preferred_video_encoder !== 'libx264'
      ? hardware.preferred_video_encoder.toUpperCase()
      : 'CPU Ready';

  const openProjectInEditor = (projectId: string) => {
    setSelectedTimelineProjId(projectId);
    setPage('editor');
  };

  const openEditForVideo = (v: VideoRecord) => {
    setSelectedVideo(v);
    setPage('editor');
  };

  const openExportForVideo = async (v: VideoRecord) => {
    try {
      const isVert = v.height > v.width;
      const created = await api.createProject({
        name: `${v.title} Export`,
        mode: 'manual',
        source_video_id: v.id,
        aspect_ratio: isVert ? '9:16' : '16:9',
      });
      const proj = created?.project || created;
      setSelectedExportProjId(proj.id);
      setPage('export');
    } catch (e: any) {
      notify(e.message, 'err');
    }
  };

  const handleRescanMedia = async () => {
    try {
      const res = await api.scanLibrary(true);
      await refreshLibrary();
      notify(`Synced ${res.scanned_count} video(s); pruned ${res.pruned_count || 0} deleted.`);
    } catch (e: any) {
      notify(e.message, 'err');
    }
  };

  return (
    <div className={`flex bg-[#07090D] text-slate-100 ${isEditorView ? 'h-screen overflow-hidden' : 'min-h-screen'}`}>
      {/* Adaptive Grouped Studio Left Navigation Rail */}
      <aside
        className={`sticky top-0 flex h-screen shrink-0 flex-col border-r border-white/[0.075] bg-[#0B0E15] transition-all duration-200 ${
          slimRail ? 'w-[58px]' : 'w-56'
        }`}
      >
        <div className="flex h-12 items-center justify-between border-b border-white/[0.075] px-3">
          {!slimRail && (
            <button onClick={() => setPage('home')} className="flex items-center gap-2 text-left">
              <div className="flex h-7 w-7 items-center justify-center rounded-lg bg-gradient-to-br from-blue-600 to-indigo-600 text-white shadow-sm shadow-indigo-950">
                <Film className="h-4 w-4" />
              </div>
              <div className="leading-none">
                <div className="text-xs font-bold tracking-tight text-white">Creator Studio</div>
                <div className="text-[9px] font-semibold uppercase tracking-widest text-indigo-400">AI Studio</div>
              </div>
            </button>
          )}
          <button
            onClick={() => setSidebarCollapsed((c) => !c)}
            className="mx-auto rounded-lg p-1.5 text-slate-400 hover:bg-white/[0.06] hover:text-white"
            title={slimRail ? 'Expand Sidebar' : 'Collapse Sidebar'}
          >
            {slimRail ? <ChevronRight className="h-4 w-4" /> : <ChevronLeft className="h-4 w-4" />}
          </button>
        </div>

        <nav className="flex-1 space-y-3 overflow-y-auto px-2 py-3">
          {NAV_GROUPS.map((grp) => (
            <div key={grp.title} className="space-y-0.5">
              {!slimRail && (
                <div className="px-2.5 pb-1 text-[9px] font-bold uppercase tracking-widest text-slate-500">
                  {grp.title}
                </div>
              )}
              {grp.items.map((item) => {
                const Icon = item.icon;
                const active = page === item.id;
                const showQueueDot = item.id === 'render_queue' && activeJobCount > 0;
                const showToolWarn = item.id === 'tools_agents' && Boolean(toolsSummary && toolsSummary.missingCore > 0);
                return (
                  <button
                    key={item.id}
                    onClick={() => setPage(item.id)}
                    title={slimRail ? item.label : undefined}
                    className={`group relative flex w-full items-center ${slimRail ? 'justify-center px-0' : 'justify-between px-2.5'} rounded-xl py-2 text-xs font-medium transition-all ${
                      active
                        ? 'bg-gradient-to-r from-blue-600/90 to-indigo-600/85 text-white shadow-md shadow-indigo-950/60'
                        : 'text-slate-400 hover:bg-[#141923] hover:text-white'
                    }`}
                  >
                    <span className={`flex items-center gap-2.5 ${slimRail ? '' : 'truncate'}`}>
                      <Icon className={`h-4 w-4 shrink-0 ${active ? 'text-white' : 'text-slate-400 group-hover:text-indigo-300'}`} />
                      {!slimRail && <span className="truncate">{item.label}</span>}
                    </span>
                    {!slimRail && showQueueDot && (
                      <span className="rounded-full bg-white/20 px-1.5 py-0.5 text-[10px] font-bold tabular-nums">{activeJobCount}</span>
                    )}
                    {!slimRail && showToolWarn && <AlertTriangle className="h-3.5 w-3.5 text-amber-400" />}
                    {slimRail && showQueueDot && (
                      <span className="absolute right-1.5 top-1.5 h-2 w-2 rounded-full bg-blue-400 ring-2 ring-[#0B0E15]" />
                    )}
                  </button>
                );
              })}
            </div>
          ))}
        </nav>

        {!slimRail ? (
          <div className="border-t border-white/[0.075] bg-[#080A0F] p-3 text-[11px] text-slate-400">
            <div className="flex items-center justify-between">
              <span className="text-slate-500">AI Engine</span>
              <span className="inline-flex items-center gap-1 font-medium text-emerald-400">
                <span className="h-1.5 w-1.5 rounded-full bg-emerald-400" />
                {gemini?.has_api_key && gemini?.enabled && !gemini?.quota_exhausted ? 'Gemini Free' : 'Local Ollama'}
              </span>
            </div>
            <div className="mt-1 flex items-center justify-between text-[10px] text-slate-500">
              <span>Accelerator</span>
              <span className="font-mono text-slate-300">{gpuEncoderLabel}</span>
            </div>
          </div>
        ) : (
          <div className="flex flex-col items-center gap-2 border-t border-white/[0.075] py-3">
            <span
              className="h-2.5 w-2.5 rounded-full bg-emerald-400 shadow-sm shadow-emerald-500/50"
              title={gemini?.has_api_key && gemini?.enabled && !gemini?.quota_exhausted ? 'Gemini Free Ready' : 'Local AI Ready'}
            />
          </div>
        )}
      </aside>

      {/* Main Content Shell */}
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="studio-glass sticky top-0 z-20 flex h-12 shrink-0 items-center justify-between gap-3 border-b border-white/[0.075] px-4">
          <div className="flex items-center gap-3">
            <div className="flex items-center gap-2">
              <span className="text-sm font-semibold tracking-tight text-white">{headerTitle}</span>
              <span className="hidden rounded-md border border-white/[0.07] bg-[#141923] px-1.5 py-0.5 font-mono text-[10px] text-slate-400 sm:inline-flex items-center gap-1">
                <Cpu className="h-3 w-3 text-indigo-400" /> {gpuEncoderLabel}
              </span>
            </div>
            {activeJobCount > 0 && (
              <button
                onClick={() => setPage('render_queue')}
                className="inline-flex items-center gap-1.5 rounded-full border border-blue-500/35 bg-blue-500/15 px-2.5 py-0.5 text-[11px] font-medium text-blue-300 hover:bg-blue-500/25"
              >
                <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-blue-400" />
                {activeJobCount} Active Job{activeJobCount > 1 ? 's' : ''}
              </button>
            )}
          </div>

          {/* Center Global Command Search */}
          <button
            onClick={() => setShowPalette(true)}
            className="hidden max-w-xs flex-1 items-center justify-between rounded-xl border border-white/[0.08] bg-[#07090D]/90 px-3 py-1.5 text-xs text-slate-400 transition hover:border-indigo-500/40 hover:text-slate-200 md:flex"
          >
            <span className="flex items-center gap-2 truncate">
              <Search className="h-3.5 w-3.5 text-slate-500" /> Search projects, clips, actions...
            </span>
            <KbdBadge>Ctrl K</KbdBadge>
          </button>

          <div className="flex items-center gap-2">
            <button
              onClick={() => setShowConnectModal(true)}
              className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1 text-[11px] font-semibold transition ${
                healthInfo?.status === 'ok'
                  ? 'border-indigo-500/35 bg-indigo-500/15 text-indigo-200 hover:bg-indigo-500/25'
                  : 'border-amber-500/45 bg-amber-500/15 text-amber-200 hover:bg-amber-500/25'
              }`}
              title="Connect your Local PC Engine (127.0.0.1:3000), Gemini Key, YouTube & OBS"
            >
              <Laptop className="h-3.5 w-3.5 text-indigo-300" />
              <span className="hidden lg:inline">
                {healthInfo?.status === 'ok'
                  ? healthInfo.local_engine !== false
                    ? 'PC & Keys'
                    : 'Cloud BYOK'
                  : 'Setup PC & Keys'}
              </span>
            </button>
            <button
              onClick={() => setPage('publish')}
              className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1 text-[11px] font-semibold transition ${
                ytConnected
                  ? 'border-emerald-500/35 bg-emerald-500/15 text-emerald-200 hover:bg-emerald-500/25'
                  : 'border-rose-500/35 bg-rose-500/15 text-rose-200 hover:bg-rose-500/25'
              }`}
              title="Connect your YouTube channel or upload videos"
            >
              <Youtube className="h-3.5 w-3.5 text-rose-400" />
              <span className="hidden lg:inline">{ytConnected ? 'YouTube Connected' : 'Connect YouTube'}</span>
            </button>
            <StudioButton variant="secondary" size="xs" onClick={handleRescanMedia} title="Rescan workspace folders">
              <RefreshCw className="h-3 w-3" /> <span className="hidden sm:inline">Rescan</span>
            </StudioButton>
            <StudioButton variant="primary" size="xs" onClick={() => setShowNewWizard(true)}>
              <Plus className="h-3.5 w-3.5" /> New Project
            </StudioButton>
            <button
              onClick={() => setShowShortcuts(true)}
              className="rounded-lg border border-white/[0.09] bg-[#141923] p-1.5 text-slate-300 hover:bg-[#1B2230] hover:text-white"
              title="Keyboard Shortcuts (?)"
            >
              <Keyboard className="h-3.5 w-3.5" />
            </button>
          </div>
        </header>

        <main className={`flex-1 ${isEditorView ? 'overflow-hidden p-0' : 'overflow-y-auto p-5 lg:p-6'}`}>
          {toast && (
            <div
              className={`fixed right-5 bottom-5 z-50 flex max-w-md items-center gap-2.5 rounded-xl border px-4 py-3 text-xs font-medium shadow-2xl ${
                toast.type === 'err'
                  ? 'border-rose-500/40 bg-rose-950/95 text-rose-100'
                  : 'border-emerald-500/40 bg-emerald-950/95 text-emerald-100'
              }`}
            >
              {toast.type === 'err' ? <XCircle className="h-4 w-4 shrink-0 text-rose-400" /> : <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-400" />}
              <span>{toast.msg}</span>
            </div>
          )}

          {page === 'home' && (
            <HomeDashboardPage
              videos={videos}
              projects={projects}
              jobs={jobs}
              storage={storage}
              gemini={gemini}
              ollama={ollama}
              toolsSummary={toolsSummary}
              onNewProject={() => setShowNewWizard(true)}
              onOpenProject={openProjectInEditor}
              onEditVideo={openEditForVideo}
              onRefreshLibrary={refreshLibrary}
              onNavigate={setPage}
              onPreviewVideo={setPreviewVideo}
              onNotify={notify}
            />
          )}

          {page === 'projects' && (
            <ProjectsPage
              projects={projects}
              videos={videos}
              onNewProject={() => setShowNewWizard(true)}
              onOpenProject={openProjectInEditor}
              onExportProject={(pid) => {
                setSelectedExportProjId(pid);
                setPage('export');
              }}
              onRefreshProjects={refreshProjects}
              onNotify={notify}
            />
          )}

          {page === 'editor' && (
            <TimelineEditorPage
              videos={videos}
              initialVideo={selectedVideo}
              initialProjectId={selectedTimelineProjId}
              onOpenNewWizard={() => setShowNewWizard(true)}
              onGoExport={(pid) => {
                setSelectedExportProjId(pid);
                setPage('export');
              }}
              onProjectsChanged={refreshProjects}
              onNotify={notify}
            />
          )}

          {page === 'ai_studio' && (
            <AiStudioHubPage
              videos={videos}
              projects={projects}
              jobs={jobs}
              activeProjectId={selectedTimelineProjId || projects[0]?.id || null}
              selectedVideo={selectedVideo}
              selectedStyleId={selectedStyleId}
              onSelectProject={(pid) => setSelectedTimelineProjId(pid)}
              onRefreshProjects={refreshProjects}
              onRefreshLibrary={refreshLibrary}
              onOpenTimeline={(pid) => {
                if (pid) setSelectedTimelineProjId(pid);
                setPage('editor');
              }}
              onOpen916Wizard={() => {
                setWizardInitialFormat('portrait');
                setShowNewWizard(true);
              }}
              onPreviewVideo={setPreviewVideo}
              onExportVideo={openExportForVideo}
              onUploadVideo={(v) => {
                setSelectedVideo(v);
                setPage('publish');
              }}
              onOpenPage={setPage}
              onNotify={notify}
            />
          )}

          {page === 'obs_live' && (
            <ObsLivePage
              videos={videos}
              onRefreshLibrary={refreshLibrary}
              onEditVideo={openEditForVideo}
              onPreviewVideo={setPreviewVideo}
              onUploadVideo={(v) => {
                setSelectedVideo(v);
                setPage('publish');
              }}
              onOpenWorkspaceSetup={() => setShowConnectModal(true)}
              onNotify={notify}
            />
          )}

          {page === 'media' && (
            <LibraryPage
              title="Media Library"
              videos={videos}
              onRefresh={refreshLibrary}
              onPreview={setPreviewVideo}
              onEdit={openEditForVideo}
              onGenerateShorts={(v) => {
                setSelectedVideo(v);
                setPage('ai_studio');
              }}
              onExport={openExportForVideo}
              onUpload={(v) => {
                setSelectedVideo(v);
                setPage('publish');
              }}
              onNotify={notify}
            />
          )}

          {page === 'templates' && (
            <StyleProfilesPage
              videos={videos}
              onRefresh={refreshLibrary}
              onApplyToAiStudio={(sid) => {
                setSelectedStyleId(sid);
                setPage('ai_studio');
              }}
              onApplyToShorts={(sid) => {
                setSelectedStyleId(sid);
                setPage('ai_studio');
              }}
              onNotify={notify}
            />
          )}

          {page === 'brand_kit' && (
            <BrandKitStudioPage
              projects={projects}
              onRefreshProjects={refreshProjects}
              onNotify={notify}
            />
          )}

          {page === 'render_queue' && (
            <RenderQueuePage
              jobs={jobs}
              videos={videos}
              onRefreshJobs={refreshAll}
              onPreviewVideo={setPreviewVideo}
              onNavigate={setPage}
              onNotify={notify}
            />
          )}

          {page === 'publish' && (
            <PublishStudioPage
              videos={videos}
              initialVideo={selectedVideo}
              onRefreshLibrary={refreshLibrary}
              onNotify={notify}
            />
          )}

          {page === 'tools_agents' && (
            <ToolsAgentsHubPage
              videos={videos}
              hardware={hardware}
              onOpenTimeline={openProjectInEditor}
              onOpenPage={setPage}
              onRefreshLibrary={refreshLibrary}
              onNotify={notify}
            />
          )}

          {page === 'settings' && (
            <SettingsHubPage
              hardware={hardware}
              ollama={ollama}
              storage={storage}
              onRefreshAll={refreshAll}
              onOpenShortcuts={() => setShowShortcuts(true)}
              onOpenPublish={() => setPage('publish')}
              onNotify={notify}
            />
          )}

          {page === 'export' && (
            <ExportCenterPage
              initialProjectId={selectedExportProjId}
              videos={videos}
              onRefreshLibrary={refreshLibrary}
              onPreviewVideo={setPreviewVideo}
              onUploadVideo={(v) => {
                setSelectedVideo(v);
                setPage('publish');
              }}
              onNotify={notify}
            />
          )}
        </main>
      </div>

      <NewProjectWizardModal
        open={showNewWizard}
        videos={videos}
        initialFormat={wizardInitialFormat}
        onClose={() => {
          setShowNewWizard(false);
          setWizardInitialFormat(null);
        }}
        onCreated={async (proj, startAutoPilot, selectedProfileOrStyle) => {
          await refreshProjects();
          setSelectedTimelineProjId(proj.id);
          setPage('editor');
          if (startAutoPilot && proj.source_video_id) {
            const isVertical = proj.timeline?.aspect_ratio === '9:16';
            api
              .controlPlanWorkflow({
                project_id: proj.id,
                video_id: proj.source_video_id,
                mode: 'auto_pilot',
                profile_id: selectedProfileOrStyle?.startsWith('prof_') ? selectedProfileOrStyle : 'prof_yt_pro',
                editing_prefs: {
                  aspect: proj.timeline?.aspect_ratio || '16:9',
                  ...(isVertical ? { target_duration_sec: proj.timeline?.target_duration_sec || 30 } : {}),
                },
                render_prefs: { resolution: isVertical ? 'shorts_1080p' : '1080p' },
                auto_start: true,
              })
              .then(() => notify('Started Auto Pilot AI Edit on new project!'))
              .catch((e: any) => notify(e.message, 'err'));
          }
        }}
        onRefreshLibrary={refreshLibrary}
        onNotify={notify}
      />

      <ShortcutsModal open={showShortcuts} onClose={() => setShowShortcuts(false)} />
      <ConnectWorkspaceModal
        open={showConnectModal}
        healthInfo={healthInfo}
        ytConnected={ytConnected}
        geminiSettings={gemini}
        onClose={() => setShowConnectModal(false)}
        onEngineConnected={refreshAll}
        onNavigate={setPage}
        onNotify={notify}
      />
      <VideoPreviewModal video={previewVideo} onClose={() => setPreviewVideo(null)} />
      <CommandPaletteModal
        open={showPalette}
        onClose={() => setShowPalette(false)}
        projects={projects}
        videos={videos}
        onNavigate={setPage}
        onOpenProject={openProjectInEditor}
        onEditVideo={openEditForVideo}
        onPreviewVideo={setPreviewVideo}
        onNewProject={() => setShowNewWizard(true)}
        onRescanMedia={handleRescanMedia}
        onOpenShortcuts={() => setShowShortcuts(true)}
      />
    </div>
  );
}

export default App;
