import React, { useState } from 'react';
import { AlertCircle, FolderPlus, RefreshCw, Search, Upload } from 'lucide-react';
import { VideoCategory, VideoRecord } from '../types';
import { api, formatBytes } from '../api/client';
import { VideoCard } from '../components/VideoCard';
import { ConfirmDialog } from '../components/ConfirmDialog';

interface LibraryPageProps {
  title: string;
  fixedCategory?: string;
  videos: VideoRecord[];
  onRefresh: () => Promise<void>;
  onPreview: (v: VideoRecord) => void;
  onEdit: (v: VideoRecord) => void;
  onGenerateShorts: (v: VideoRecord) => void;
  onExport: (v: VideoRecord) => void;
  onUpload: (v: VideoRecord) => void;
  onNotify: (msg: string, type?: 'ok' | 'err') => void;
}

export const LibraryPage: React.FC<LibraryPageProps> = ({
  title,
  fixedCategory,
  videos,
  onRefresh,
  onPreview,
  onEdit,
  onGenerateShorts,
  onExport,
  onUpload,
  onNotify,
}) => {
  const [search, setSearch] = useState('');
  const [categoryFilter, setCategoryFilter] = useState<string>(fixedCategory || 'all');
  const [sortBy, setSortBy] = useState<'newest' | 'duration' | 'size' | 'name'>('newest');
  const [draggingOver, setDraggingOver] = useState(false);
  const [importCategory, setImportCategory] = useState<VideoCategory>((fixedCategory as VideoCategory) || 'raw');
  const [localPathInput, setLocalPathInput] = useState('');
  const [copyLocalFile, setCopyLocalFile] = useState(false);
  const [busy, setBusy] = useState(false);
  const [uploadPct, setUploadPct] = useState<number | null>(null);
  const [uploadLabel, setUploadLabel] = useState('');
  const [errorBanner, setErrorBanner] = useState<string | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<VideoRecord | null>(null);

  const effectiveVideos = videos
    .filter((v) => {
      if (v.missing) return false;
      if (fixedCategory === 'edited_group') {
        if (!['edited', 'final_1080p', 'final_2k'].includes(v.category)) return false;
      } else if (fixedCategory) {
        if (v.category !== fixedCategory) return false;
      } else if (categoryFilter !== 'all' && v.category !== categoryFilter) {
        return false;
      }
      if (search.trim()) {
        const q = search.trim().toLowerCase();
        return v.title.toLowerCase().includes(q) || v.file_path.toLowerCase().includes(q);
      }
      return true;
    })
    .sort((a, b) => {
      if (sortBy === 'duration') return (b.duration || 0) - (a.duration || 0);
      if (sortBy === 'size') return (b.file_size || 0) - (a.file_size || 0);
      if (sortBy === 'name') return a.title.localeCompare(b.title);
      return new Date(b.created_at).getTime() - new Date(a.created_at).getTime();
    });

  const handleFileUpload = async (files: FileList | null) => {
    if (!files || !files.length) return;
    setBusy(true);
    setErrorBanner(null);
    try {
      const list = Array.from(files);
      for (let i = 0; i < list.length; i++) {
        const file = list[i];
        setUploadLabel(`Uploading ${file.name} (${formatBytes(file.size)})...`);
        setUploadPct(0);
        await api.importUpload(
          file,
          fixedCategory === 'reference' ? 'reference' : importCategory,
          undefined,
          (pct) => setUploadPct(pct)
        );
      }
      await onRefresh();
      onNotify(`Imported ${list.length} video(s) into local library.`);
    } catch (e: any) {
      setErrorBanner(e.message);
      onNotify(e.message, 'err');
    } finally {
      setBusy(false);
      setUploadPct(null);
      setUploadLabel('');
    }
  };

  const handleImportPath = async () => {
    if (!localPathInput.trim()) return;
    setBusy(true);
    setErrorBanner(null);
    try {
      await api.importPath(
        localPathInput.trim(),
        fixedCategory === 'reference' ? 'reference' : importCategory,
        undefined,
        copyLocalFile
      );
      setLocalPathInput('');
      await onRefresh();
      onNotify(copyLocalFile ? 'Copied local file into Creator-Studio-AI.' : 'Linked local video instantly (zero copy).');
    } catch (e: any) {
      setErrorBanner(e.message);
      onNotify(e.message, 'err');
    } finally {
      setBusy(false);
    }
  };

  const handleScan = async () => {
    setBusy(true);
    try {
      const res = await api.scanLibrary(true);
      await onRefresh();
      const pruned = Number(res.pruned_count || 0);
      onNotify(
        `Scanned ${res.scanned_count} active video(s)${pruned > 0 ? `, removed ${pruned} deleted file(s)` : ''}.`
      );
    } catch (e: any) {
      onNotify(e.message, 'err');
    } finally {
      setBusy(false);
    }
  };

  const handleRecover = async (v: VideoRecord) => {
    try {
      await api.recoverVideo(v.id);
      await onRefresh();
      onNotify(`Recovered '${v.title}'.`);
    } catch (e: any) {
      onNotify(e.message, 'err');
    }
  };

  const confirmDelete = async () => {
    if (!deleteTarget) return;
    try {
      await api.deleteVideo(deleteTarget.id, true, true);
      setDeleteTarget(null);
      await onRefresh();
      onNotify(`Deleted '${deleteTarget.title}'.`);
    } catch (e: any) {
      onNotify(e.message, 'err');
    }
  };

  return (
    <div
      onDragOver={(e) => {
        if (e.dataTransfer?.types?.includes('Files')) {
          e.preventDefault();
          setDraggingOver(true);
        }
      }}
      onDragLeave={() => setDraggingOver(false)}
      onDrop={(e) => {
        if (e.dataTransfer.files?.length) {
          e.preventDefault();
          setDraggingOver(false);
          handleFileUpload(e.dataTransfer.files);
        }
      }}
      className={`space-y-5 rounded-2xl transition ${draggingOver ? 'ring-2 ring-indigo-500/70 bg-indigo-950/10' : ''}`}
    >
      <div className="studio-card flex flex-wrap items-center justify-between gap-4 rounded-2xl p-5">
        <div>
          <h1 className="text-xl font-bold tracking-tight text-white">{title}</h1>
          <p className="mt-1 text-xs text-slate-400">
            Showing <strong className="text-slate-200">{effectiveVideos.length}</strong> local media file(s) • Originals stay untouched unless copied
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          {!fixedCategory && (
            <select
              value={importCategory}
              onChange={(e) => setImportCategory(e.target.value as VideoCategory)}
              className="studio-input rounded-xl px-3 py-2 text-xs"
            >
              <option value="raw">Import as Raw</option>
              <option value="reference">Import as Reference</option>
              <option value="edited">Import as Edited</option>
            </select>
          )}
          <label className="flex cursor-pointer items-center gap-2 rounded-xl bg-gradient-to-r from-indigo-600 to-violet-600 px-4 py-2 text-xs font-semibold text-white shadow-lg transition hover:brightness-110">
            <Upload className="h-3.5 w-3.5" />
            {busy ? 'Importing...' : 'Upload Video(s)'}
            <input
              type="file"
              accept="video/*"
              multiple
              disabled={busy}
              className="hidden"
              onChange={(e) => {
                handleFileUpload(e.target.files);
                e.target.value = '';
              }}
            />
          </label>
          <button
            onClick={handleScan}
            disabled={busy}
            className="flex items-center gap-1.5 rounded-xl border border-amber-400/35 bg-amber-500/15 px-3.5 py-2 text-xs font-semibold text-amber-200 transition hover:bg-amber-500/25"
            title="Sync folders and remove deleted videos from Library"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${busy ? 'animate-spin' : ''}`} /> Rescan &amp; Remove Deleted
          </button>
        </div>
      </div>

      {/* Filter & Instant Zero-Copy Path Import */}
      <div className="studio-card grid gap-3 rounded-2xl p-4 md:grid-cols-12">
        <div className="relative md:col-span-4">
          <Search className="pointer-events-none absolute top-2.5 left-3.5 h-4 w-4 text-slate-500" />
          <input
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Search by title or local path..."
            className="studio-input w-full rounded-xl py-2 pr-3 pl-10 text-xs placeholder-slate-500"
          />
        </div>
        <div className="md:col-span-2">
          <select
            value={sortBy}
            onChange={(e) => setSortBy(e.target.value as any)}
            className="studio-input w-full rounded-xl px-3 py-2 text-xs"
            title="Sort Media Library"
          >
            <option value="newest">Sort: Newest</option>
            <option value="duration">Sort: Longest</option>
            <option value="size">Sort: Largest</option>
            <option value="name">Sort: Title A–Z</option>
          </select>
        </div>
        {!fixedCategory && (
          <div className="md:col-span-2">
            <select
              value={categoryFilter}
              onChange={(e) => setCategoryFilter(e.target.value)}
              className="studio-input w-full rounded-xl px-3 py-2 text-xs"
            >
              <option value="all">All Categories</option>
              <option value="raw">Raw Videos</option>
              <option value="edited">Edited</option>
              <option value="final_1080p">Final 1080p</option>
              <option value="final_2k">Final 2K</option>
              <option value="shorts">Shorts</option>
              <option value="reference">Reference Videos</option>
            </select>
          </div>
        )}
        <div className={`flex flex-wrap items-center gap-2 ${fixedCategory ? 'md:col-span-6' : 'md:col-span-4'}`}>
          <input
            value={localPathInput}
            onChange={(e) => setLocalPathInput(e.target.value)}
            placeholder='Paste Windows path e.g. "D:\Capcut export video\Gen AI\0317.mp4"'
            className="studio-input min-w-[200px] flex-1 rounded-xl px-3 py-2 text-xs placeholder-slate-500"
          />
          <label
            className="flex items-center gap-1.5 text-[11px] text-slate-400"
            title="Unchecked = Instant zero-copy link without duplicating multi-GB files"
          >
            <input type="checkbox" checked={copyLocalFile} onChange={(e) => setCopyLocalFile(e.target.checked)} />
            Copy file
          </label>
          <button
            onClick={handleImportPath}
            disabled={busy || !localPathInput.trim()}
            className="flex items-center gap-1.5 rounded-xl border border-white/10 bg-white/5 px-3.5 py-2 text-xs font-semibold text-slate-200 transition hover:bg-white/10 disabled:opacity-40"
          >
            <FolderPlus className="h-3.5 w-3.5 text-indigo-300" /> Import Path
          </button>
        </div>
      </div>

      {uploadPct !== null && (
        <div className="studio-card rounded-2xl border-indigo-500/35 bg-indigo-950/20 p-4 text-xs">
          <div className="flex justify-between font-semibold text-indigo-200">
            <span>{uploadLabel}</span>
            <span className="font-mono tabular-nums">{uploadPct}%</span>
          </div>
          <div className="mt-2 h-2 overflow-hidden rounded-full bg-slate-900">
            <div className="h-full rounded-full bg-gradient-to-r from-indigo-500 to-cyan-400 transition-all" style={{ width: `${uploadPct}%` }} />
          </div>
        </div>
      )}

      {errorBanner && (
        <div className="flex items-center justify-between gap-2 rounded-2xl border border-rose-500/35 bg-rose-950/40 px-4 py-3 text-xs text-rose-200">
          <span className="flex items-center gap-2"><AlertCircle className="h-4 w-4 text-rose-400" /> {errorBanner}</span>
          <button onClick={() => setErrorBanner(null)} className="font-semibold text-rose-300 hover:underline">Dismiss</button>
        </div>
      )}

      {effectiveVideos.length === 0 ? (
        <div className="studio-card rounded-2xl border-dashed border-white/10 p-14 text-center">
          <p className="text-sm font-semibold text-slate-200">No videos in this view yet.</p>
          <p className="mt-1.5 text-xs text-slate-500">
            Upload a local video file or paste a Windows file path above to link it instantly without copying.
          </p>
        </div>
      ) : (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
          {effectiveVideos.map((v) => (
            <VideoCard
              key={v.id}
              video={v}
              onPreview={onPreview}
              onEdit={onEdit}
              onGenerateShorts={onGenerateShorts}
              onExport={onExport}
              onUpload={onUpload}
              onDelete={setDeleteTarget}
              onRecover={handleRecover}
            />
          ))}
        </div>
      )}

      <ConfirmDialog
        open={Boolean(deleteTarget)}
        title="Delete Video File?"
        message={`This will permanently delete "${deleteTarget?.title}" from Creator-Studio-AI disk storage and remove its index entry. Original external files outside Creator-Studio-AI are untouched.`}
        confirmLabel="Delete Permanently"
        danger
        onConfirm={confirmDelete}
        onCancel={() => setDeleteTarget(null)}
      />
    </div>
  );
};
