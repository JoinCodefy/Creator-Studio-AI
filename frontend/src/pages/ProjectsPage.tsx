import React, { useMemo, useState } from 'react';
import { Check, Download, Edit3, Film, FolderOpen, Layers, Plus, Search, Trash2, X } from 'lucide-react';
import { ProjectRecord, VideoRecord } from '../types';
import { api, apiUrl } from '../api/client';
import { EmptyState, StatusPill, StudioButton } from '../components/ui/StudioUI';
import { ConfirmDialog } from '../components/ConfirmDialog';

interface ProjectsPageProps {
  projects: ProjectRecord[];
  videos: VideoRecord[];
  onNewProject: () => void;
  onOpenProject: (projectId: string) => void;
  onExportProject: (projectId: string) => void;
  onRefreshProjects?: () => Promise<void>;
  onNotify?: (msg: string, type?: 'ok' | 'err') => void;
}

export const ProjectsPage: React.FC<ProjectsPageProps> = ({
  projects,
  videos,
  onNewProject,
  onOpenProject,
  onExportProject,
  onRefreshProjects,
  onNotify,
}) => {
  const [search, setSearch] = useState('');
  const [aspectFilter, setAspectFilter] = useState<'all' | '16:9' | '9:16' | '1:1' | '4:5'>('all');
  const [sortBy, setSortBy] = useState<'recent' | 'name' | 'clips'>('recent');
  const [editingId, setEditingId] = useState<string | null>(null);
  const [renameVal, setRenameVal] = useState('');
  const [deleteTarget, setDeleteTarget] = useState<ProjectRecord | null>(null);

  const videoById = useMemo(() => new Map(videos.map((v) => [v.id, v])), [videos]);

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    const list = projects.filter((p) => {
      const ar = p.timeline?.aspect_ratio || (p.height > p.width ? '9:16' : '16:9');
      if (aspectFilter !== 'all' && ar !== aspectFilter) return false;
      if (!q) return true;
      return p.name.toLowerCase().includes(q) || p.mode.toLowerCase().includes(q);
    });
    return list.slice().sort((a, b) => {
      if (sortBy === 'name') return a.name.localeCompare(b.name);
      if (sortBy === 'clips') return (b.timeline?.clips?.length || 0) - (a.timeline?.clips?.length || 0);
      return new Date(b.updated_at).getTime() - new Date(a.updated_at).getTime();
    });
  }, [projects, search, aspectFilter, sortBy]);

  const handleRename = async (id: string) => {
    if (!renameVal.trim()) {
      setEditingId(null);
      return;
    }
    try {
      await api.renameProject(id, renameVal.trim());
      setEditingId(null);
      await onRefreshProjects?.();
      onNotify?.('Project renamed.');
    } catch (e: any) {
      onNotify?.(e.message, 'err');
    }
  };

  const confirmDelete = async () => {
    if (!deleteTarget) return;
    try {
      await api.deleteProject(deleteTarget.id);
      setDeleteTarget(null);
      await onRefreshProjects?.();
      onNotify?.(`Deleted project "${deleteTarget.name}".`);
    } catch (e: any) {
      onNotify?.(e.message, 'err');
    }
  };

  return (
    <div className="space-y-5">
      <div className="studio-card flex flex-wrap items-center justify-between gap-4 rounded-2xl p-5">
        <div>
          <h1 className="text-xl font-bold tracking-tight text-white">Studio Projects</h1>
          <p className="mt-0.5 text-xs text-slate-400">
            Open saved timelines, switch format ratios, rename checkpoints, or jump straight to FFmpeg export.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <div className="studio-well flex rounded-xl p-1 text-[11px]">
            {(['all', '16:9', '9:16', '1:1', '4:5'] as const).map((ar) => (
              <button
                key={ar}
                onClick={() => setAspectFilter(ar)}
                className={`rounded-lg px-2.5 py-1 font-semibold capitalize transition ${
                  aspectFilter === ar ? 'bg-blue-600 text-white' : 'text-slate-400 hover:text-white'
                }`}
              >
                {ar}
              </button>
            ))}
          </div>

          <div className="relative">
            <Search className="pointer-events-none absolute top-2 left-2.5 h-3.5 w-3.5 text-slate-500" />
            <input
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Search projects..."
              className="studio-input rounded-xl py-1.5 pr-3 pl-8 text-xs"
            />
          </div>

          <select
            value={sortBy}
            onChange={(e) => setSortBy(e.target.value as any)}
            className="studio-input rounded-xl px-2.5 py-1.5 text-xs"
          >
            <option value="recent">Most Recent</option>
            <option value="name">Name (A–Z)</option>
            <option value="clips">Most Clips</option>
          </select>

          <StudioButton variant="ai" onClick={onNewProject}>
            <Plus className="h-3.5 w-3.5" /> New Project
          </StudioButton>
        </div>
      </div>

      {filtered.length === 0 ? (
        <EmptyState
          icon={FolderOpen}
          title={projects.length === 0 ? 'No projects created yet' : 'No matching projects'}
          description="Use the New Project Wizard to pick 16:9, 9:16, 1:1 or 4:5 canvas framing and start editing."
          action={
            <StudioButton variant="ai" onClick={onNewProject}>
              <Plus className="h-3.5 w-3.5" /> Create New Project
            </StudioButton>
          }
        />
      ) : (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {filtered.map((p) => {
            const src = p.source_video_id ? videoById.get(p.source_video_id) : undefined;
            const aspect = p.timeline?.aspect_ratio || (p.height > p.width ? '9:16' : '16:9');
            const clipCount = p.timeline?.clips?.length || 0;
            const isRenaming = editingId === p.id;
            return (
              <div
                key={p.id}
                className="studio-card group flex flex-col overflow-hidden rounded-2xl transition duration-200 hover:-translate-y-0.5 hover:border-indigo-400/40"
              >
                <div
                  onClick={() => onOpenProject(p.id)}
                  className="relative aspect-video w-full cursor-pointer overflow-hidden bg-[#06080C]"
                >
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
                  <div className="absolute top-2.5 left-2.5 flex items-center gap-1.5">
                    <StatusPill tone="neutral">{aspect}</StatusPill>
                    <StatusPill tone="ai">{p.mode.replace('_', ' ')}</StatusPill>
                  </div>
                </div>

                <div className="flex flex-1 flex-col justify-between gap-3 p-4 text-xs">
                  <div>
                    {isRenaming ? (
                      <div className="flex items-center gap-1">
                        <input
                          value={renameVal}
                          onChange={(e) => setRenameVal(e.target.value)}
                          onKeyDown={(e) => {
                            if (e.key === 'Enter') handleRename(p.id);
                            if (e.key === 'Escape') setEditingId(null);
                          }}
                          autoFocus
                          className="studio-input flex-1 rounded-lg px-2 py-1 text-xs"
                        />
                        <button onClick={() => handleRename(p.id)} className="rounded-lg bg-emerald-600 p-1.5 text-white">
                          <Check className="h-3.5 w-3.5" />
                        </button>
                        <button onClick={() => setEditingId(null)} className="rounded-lg bg-white/10 p-1.5 text-slate-300">
                          <X className="h-3.5 w-3.5" />
                        </button>
                      </div>
                    ) : (
                      <div className="flex items-center justify-between gap-2">
                        <div className="truncate text-sm font-bold text-white" title={p.name}>
                          {p.name}
                        </div>
                        <button
                          onClick={() => {
                            setEditingId(p.id);
                            setRenameVal(p.name);
                          }}
                          className="rounded p-1 text-slate-500 hover:bg-white/5 hover:text-white"
                          title="Rename Project"
                        >
                          <Edit3 className="h-3.5 w-3.5" />
                        </button>
                      </div>
                    )}

                    <div className="mt-1 flex flex-wrap items-center gap-2 text-[11px] text-slate-400 tabular-nums">
                      <span>{p.width}×{p.height} @ {p.fps}fps</span>
                      <span>•</span>
                      <span>{clipCount} clip(s)</span>
                      <span>•</span>
                      <span>{new Date(p.updated_at).toLocaleDateString()}</span>
                    </div>
                  </div>

                  <div className="flex items-center justify-between gap-2 pt-1">
                    <StatusPill tone={p.status === 'exported' ? 'ok' : 'active'}>{p.status}</StatusPill>
                    <div className="flex items-center gap-1.5">
                      <button
                        onClick={() => setDeleteTarget(p)}
                        className="rounded-lg border border-rose-500/20 bg-rose-500/10 p-1.5 text-rose-300 hover:bg-rose-500/25"
                        title="Delete Project"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                      <StudioButton variant="secondary" size="xs" onClick={() => onExportProject(p.id)}>
                        <Download className="h-3 w-3" /> Export
                      </StudioButton>
                      <StudioButton variant="primary" size="xs" onClick={() => onOpenProject(p.id)}>
                        <Layers className="h-3 w-3" /> Edit
                      </StudioButton>
                    </div>
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      )}

      <ConfirmDialog
        open={Boolean(deleteTarget)}
        title="Delete Editing Project?"
        message={`Delete timeline project "${deleteTarget?.name}"? Your original video files in the workspace library will NOT be deleted.`}
        confirmLabel="Delete Project"
        danger
        onConfirm={confirmDelete}
        onCancel={() => setDeleteTarget(null)}
      />
    </div>
  );
};
