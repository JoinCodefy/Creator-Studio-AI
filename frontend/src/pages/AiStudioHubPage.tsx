import React, { useState } from 'react';
import { Activity, FolderPlus, Scissors, Sparkles, Wand2 } from 'lucide-react';
import { JobRecord, PageId, ProjectRecord, VideoRecord } from '../types';
import { api } from '../api/client';
import { AiStudioPage } from './AiStudioPage';
import { MediaDirectorPage } from './MediaDirectorPage';
import { CreativeSuiteV3Page } from './CreativeSuiteV3Page';
import { ShortsPage } from './ShortsPage';

interface AiStudioHubPageProps {
  videos: VideoRecord[];
  projects: ProjectRecord[];
  jobs: JobRecord[];
  activeProjectId: string | null;
  selectedVideo: VideoRecord | null;
  selectedStyleId: string;
  onSelectProject: (projectId: string) => void;
  onRefreshProjects: () => Promise<void>;
  onRefreshLibrary: () => Promise<void>;
  onOpenTimeline: (projectId?: string) => void;
  onOpen916Wizard?: () => void;
  onPreviewVideo: (v: VideoRecord) => void;
  onExportVideo: (v: VideoRecord) => void;
  onUploadVideo: (v: VideoRecord) => void;
  onOpenPage: (page: PageId) => void;
  onNotify: (msg: string, type?: 'ok' | 'err') => void;
}

export const AiStudioHubPage: React.FC<AiStudioHubPageProps> = ({
  videos,
  projects,
  jobs,
  activeProjectId,
  selectedVideo,
  selectedStyleId,
  onSelectProject,
  onRefreshProjects,
  onRefreshLibrary,
  onOpenTimeline,
  onOpen916Wizard,
  onPreviewVideo,
  onExportVideo,
  onUploadVideo,
  onOpenPage,
  onNotify,
}) => {
  const [tab, setTab] = useState<'auto_edit' | 'media_director' | 'pro_v3' | 'shorts'>('auto_edit');

  const tabs = [
    { id: 'auto_edit' as const, label: 'AI Auto Edit', icon: Wand2 },
    { id: 'media_director' as const, label: 'Smart Media Director', icon: FolderPlus },
    { id: 'pro_v3' as const, label: 'Pro Suite V3 (Storyboard / MultiCam / Voice)', icon: Activity },
    { id: 'shorts' as const, label: '9:16 YouTube Shorts Studio', icon: Scissors },
  ];

  return (
    <div className="space-y-4">
      <div className="studio-card flex flex-wrap items-center justify-between gap-3 rounded-2xl px-4 py-3">
        <div className="studio-well flex flex-wrap gap-1 rounded-xl p-1">
          {tabs.map((t) => {
            const Icon = t.icon;
            const active = tab === t.id;
            return (
              <button
                key={t.id}
                onClick={() => setTab(t.id)}
                className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition ${
                  active ? 'bg-gradient-to-r from-blue-600 to-indigo-600 text-white shadow' : 'text-slate-400 hover:bg-white/[0.04] hover:text-white'
                }`}
              >
                <Icon className="h-3.5 w-3.5" /> {t.label}
              </button>
            );
          })}
        </div>
        <button
          onClick={() => onOpenPage('tools_agents')}
          className="inline-flex items-center gap-1.5 rounded-xl border border-indigo-500/30 bg-indigo-500/10 px-3.5 py-1.5 text-xs font-semibold text-indigo-200 transition hover:bg-indigo-500/20"
        >
          <Sparkles className="h-3.5 w-3.5 text-indigo-400" /> Master Agent Orchestrator
        </button>
      </div>

      {tab === 'auto_edit' && (
        <AiStudioPage
          videos={videos}
          initialStyleId={selectedStyleId}
          initialVideo={selectedVideo}
          onOpenTimeline={onOpenTimeline}
          onNotify={onNotify}
        />
      )}

      {tab === 'media_director' && (
        <MediaDirectorPage
          videos={videos}
          projects={projects}
          activeProjectId={activeProjectId}
          jobs={jobs}
          onSelectProject={onSelectProject}
          onRefreshProjects={onRefreshProjects}
          onOpenPage={onOpenPage}
          onNotify={onNotify}
        />
      )}

      {tab === 'pro_v3' && (
        <CreativeSuiteV3Page
          videos={videos}
          projects={projects}
          activeProjectId={activeProjectId}
          jobs={jobs}
          onSelectProject={onSelectProject}
          onRefreshProjects={onRefreshProjects}
          onOpenPage={onOpenPage}
          onNotify={onNotify}
        />
      )}

      {tab === 'shorts' && (
        <ShortsPage
          videos={videos}
          initialVideo={selectedVideo}
          initialStyleId={selectedStyleId}
          onRefresh={onRefreshLibrary}
          onRefreshProjects={onRefreshProjects}
          onPreview={onPreviewVideo}
          onOpenProjectTimeline={(pid) => onOpenTimeline(pid)}
          onOpen916Wizard={onOpen916Wizard}
          onEdit={async (v) => {
            try {
              const proj = await api.createAndLaunch916ShortProject({
                name: `${v.title} (9:16 Edit)`,
                video_id: v.id,
                target_duration_sec: Math.min(60, Math.max(15, Math.round(v.duration || 30))),
                auto_start: false,
              });
              await onRefreshProjects();
              if (proj?.id) onOpenTimeline(proj.id);
              else onOpenTimeline();
            } catch {
              onOpenTimeline();
            }
          }}
          onExport={onExportVideo}
          onUpload={onUploadVideo}
          onNotify={onNotify}
        />
      )}
    </div>
  );
};
