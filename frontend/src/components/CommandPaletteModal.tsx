import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  Activity,
  Bot,
  Film,
  FolderOpen,
  Home,
  Keyboard,
  Layers,
  Palette,
  Play,
  Plus,
  Radio,
  RefreshCw,
  Search,
  Settings,
  Sparkles,
  UploadCloud,
  Wand2,
  X,
} from 'lucide-react';
import { PageId, ProjectRecord, VideoRecord } from '../types';
import { formatDuration } from '../api/client';

interface CommandPaletteModalProps {
  open: boolean;
  onClose: () => void;
  projects: ProjectRecord[];
  videos: VideoRecord[];
  onNavigate: (page: PageId) => void;
  onOpenProject: (projectId: string) => void;
  onEditVideo: (v: VideoRecord) => void;
  onPreviewVideo: (v: VideoRecord) => void;
  onNewProject: () => void;
  onRescanMedia: () => void;
  onOpenShortcuts: () => void;
}

interface PaletteItem {
  id: string;
  section: string;
  label: string;
  sublabel?: string;
  icon: React.FC<{ className?: string }>;
  badge?: string;
  onSelect: () => void;
}

export const CommandPaletteModal: React.FC<CommandPaletteModalProps> = ({
  open,
  onClose,
  projects,
  videos,
  onNavigate,
  onOpenProject,
  onEditVideo,
  onPreviewVideo,
  onNewProject,
  onRescanMedia,
  onOpenShortcuts,
}) => {
  const [query, setQuery] = useState('');
  const [activeIdx, setActiveIdx] = useState(0);
  const inputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    if (open) {
      setQuery('');
      setActiveIdx(0);
      setTimeout(() => inputRef.current?.focus(), 30);
    }
  }, [open]);

  const allItems = useMemo<PaletteItem[]>(() => {
    const quickActions: PaletteItem[] = [
      {
        id: 'act_new_proj',
        section: 'Quick Actions',
        label: 'Create New Video Project',
        sublabel: 'Open guided 16:9 / 9:16 project wizard',
        icon: Plus,
        badge: 'Wizard',
        onSelect: onNewProject,
      },
      {
        id: 'act_rescan',
        section: 'Quick Actions',
        label: 'Rescan Workspace Media Folder',
        sublabel: 'Index newly dropped videos and prune missing files',
        icon: RefreshCw,
        badge: 'Sync',
        onSelect: onRescanMedia,
      },
      {
        id: 'act_shortcuts',
        section: 'Quick Actions',
        label: 'View Keyboard Shortcuts',
        sublabel: 'NLE transport, razor cut, trim & AI shortcuts',
        icon: Keyboard,
        badge: '?',
        onSelect: onOpenShortcuts,
      },
    ];

    const navPages: PaletteItem[] = [
      { id: 'nav_home', section: 'Navigate', label: 'Home Studio', icon: Home, onSelect: () => onNavigate('home') },
      { id: 'nav_editor', section: 'Navigate', label: 'AI Video Editor (Timeline)', icon: Layers, onSelect: () => onNavigate('editor') },
      { id: 'nav_projects', section: 'Navigate', label: 'Projects Manager', icon: FolderOpen, onSelect: () => onNavigate('projects') },
      { id: 'nav_ai', section: 'Navigate', label: 'AI Studio Hub (Director, Storyboard, Voice, Shorts)', icon: Wand2, onSelect: () => onNavigate('ai_studio') },
      { id: 'nav_obs', section: 'Navigate', label: 'OBS Live Studio & Auto-Shorts', icon: Radio, onSelect: () => onNavigate('obs_live') },
      { id: 'nav_media', section: 'Navigate', label: 'Media Library', icon: Film, onSelect: () => onNavigate('media') },
      { id: 'nav_tpl', section: 'Navigate', label: 'Creator Style Templates', icon: Sparkles, onSelect: () => onNavigate('templates') },
      { id: 'nav_brand', section: 'Navigate', label: 'Brand Kit Studio', icon: Palette, onSelect: () => onNavigate('brand_kit') },
      { id: 'nav_queue', section: 'Navigate', label: 'Render & Processing Queue', icon: Activity, onSelect: () => onNavigate('render_queue') },
      { id: 'nav_pub', section: 'Navigate', label: 'YouTube Connect & Publish Studio', icon: UploadCloud, onSelect: () => onNavigate('publish') },
      { id: 'nav_tools', section: 'Navigate', label: 'Tools & AI Agent Control Center', icon: Bot, onSelect: () => onNavigate('tools_agents') },
      { id: 'nav_set', section: 'Navigate', label: 'Workspace & AI Engine Settings', icon: Settings, onSelect: () => onNavigate('settings') },
    ];

    const projectItems: PaletteItem[] = projects.slice(0, 8).map((p) => ({
      id: `proj_${p.id}`,
      section: 'Projects',
      label: p.name,
      sublabel: `${p.timeline?.aspect_ratio || '16:9'} • ${p.width}×${p.height} • ${p.timeline?.clips?.length || 0} clips`,
      icon: Layers,
      badge: 'Open Editor',
      onSelect: () => onOpenProject(p.id),
    }));

    const mediaItems: PaletteItem[] = videos
      .filter((v) => !v.missing)
      .slice(0, 10)
      .flatMap((v) => [
        {
          id: `vid_edit_${v.id}`,
          section: 'Media',
          label: `Edit "${v.title}"`,
          sublabel: `${v.category.toUpperCase()} • ${formatDuration(v.duration)} • ${v.width}×${v.height}`,
          icon: Film,
          badge: 'Edit',
          onSelect: () => onEditVideo(v),
        },
        {
          id: `vid_play_${v.id}`,
          section: 'Media',
          label: `Preview "${v.title}"`,
          sublabel: `${formatDuration(v.duration)} • ${v.codec?.toUpperCase() || 'VIDEO'}`,
          icon: Play,
          badge: 'Watch',
          onSelect: () => onPreviewVideo(v),
        },
      ]);

    return [...quickActions, ...projectItems, ...navPages, ...mediaItems];
  }, [projects, videos, onNavigate, onOpenProject, onEditVideo, onPreviewVideo, onNewProject, onRescanMedia, onOpenShortcuts]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return allItems.slice(0, 14);
    return allItems
      .filter((item) => item.label.toLowerCase().includes(q) || (item.sublabel || '').toLowerCase().includes(q) || item.section.toLowerCase().includes(q))
      .slice(0, 14);
  }, [allItems, query]);

  useEffect(() => {
    setActiveIdx(0);
  }, [query]);

  if (!open) return null;

  return (
    <div className="fixed inset-0 z-50 flex items-start justify-center bg-black/75 px-4 pt-[12vh] backdrop-blur-md" onClick={onClose}>
      <div
        onClick={(e) => e.stopPropagation()}
        onKeyDown={(e) => {
          if (e.key === 'Escape') onClose();
          else if (e.key === 'ArrowDown') {
            e.preventDefault();
            setActiveIdx((i) => Math.min(filtered.length - 1, i + 1));
          } else if (e.key === 'ArrowUp') {
            e.preventDefault();
            setActiveIdx((i) => Math.max(0, i - 1));
          } else if (e.key === 'Enter' && filtered[activeIdx]) {
            e.preventDefault();
            filtered[activeIdx].onSelect();
            onClose();
          }
        }}
        className="animate-studio-in w-full max-w-xl overflow-hidden rounded-2xl border border-white/15 bg-[#0D1017] shadow-2xl"
      >
        <div className="flex items-center gap-3 border-b border-white/[0.08] px-4 py-3">
          <Search className="h-4 w-4 text-indigo-400" />
          <input
            ref={inputRef}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Jump to project, video, workspace or command..."
            className="flex-1 bg-transparent text-sm text-white placeholder-slate-500 outline-none"
          />
          <button onClick={onClose} className="rounded-md p-1 text-slate-400 hover:bg-white/5 hover:text-white">
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="max-h-[54vh] overflow-y-auto p-2">
          {filtered.length === 0 ? (
            <div className="py-10 text-center text-xs text-slate-500">No matching commands, projects, or media found.</div>
          ) : (
            filtered.map((item, idx) => {
              const Icon = item.icon;
              const isActive = idx === activeIdx;
              return (
                <button
                  key={item.id}
                  onMouseEnter={() => setActiveIdx(idx)}
                  onClick={() => {
                    item.onSelect();
                    onClose();
                  }}
                  className={`flex w-full items-center justify-between gap-3 rounded-xl px-3 py-2 text-left transition ${
                    isActive ? 'bg-indigo-600/25 text-white ring-1 ring-indigo-500/45' : 'text-slate-300 hover:bg-white/[0.04]'
                  }`}
                >
                  <div className="flex min-w-0 items-center gap-3">
                    <div className={`rounded-lg p-1.5 ${isActive ? 'bg-indigo-500/25 text-indigo-300' : 'bg-[#141923] text-slate-400'}`}>
                      <Icon className="h-3.5 w-3.5" />
                    </div>
                    <div className="min-w-0">
                      <div className="truncate text-xs font-semibold text-white">{item.label}</div>
                      {item.sublabel && <div className="truncate text-[10px] text-slate-400">{item.sublabel}</div>}
                    </div>
                  </div>
                  <div className="flex shrink-0 items-center gap-2">
                    <span className="text-[10px] uppercase tracking-wider text-slate-500">{item.section}</span>
                    {item.badge && (
                      <span className="rounded border border-white/10 bg-[#141923] px-1.5 py-0.5 text-[10px] font-medium text-indigo-200">
                        {item.badge}
                      </span>
                    )}
                  </div>
                </button>
              );
            })
          )}
        </div>

        <div className="flex items-center justify-between border-t border-white/[0.07] bg-[#080A0F] px-4 py-2 text-[10px] text-slate-500">
          <span>Use ↑ ↓ arrows to navigate • Enter to run</span>
          <span>Esc to close</span>
        </div>
      </div>
    </div>
  );
};
