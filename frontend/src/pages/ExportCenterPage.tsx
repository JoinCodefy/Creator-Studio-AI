import React, { useEffect, useState } from 'react';
import { Clock, Download, Play, RefreshCw, RotateCcw, ShieldCheck, StopCircle, Trash2, UploadCloud } from 'lucide-react';
import { JobRecord, ProjectRecord, QCReport, VideoRecord } from '../types';
import { api, formatEta } from '../api/client';
import { StudioProcessModal } from '../components/StudioProcessModal';

interface ExportCenterPageProps {
  initialProjectId?: string;
  videos?: VideoRecord[];
  onRefreshLibrary: () => Promise<void>;
  onPreviewVideo?: (v: VideoRecord) => void;
  onUploadVideo?: (v: VideoRecord) => void;
  onNotify: (msg: string, type?: 'ok' | 'err') => void;
}

const EXPORT_PRESETS: Array<{ id: string; label: string; res: '1080p' | '2k' | 'shorts_1080p' | 'shorts_2k'; fps: 24 | 25 | 30 | 50 | 60; codec: 'h264' | 'h265'; vkbps: number; akbps: number }> = [
  { id: 'yt_1080p', label: 'YouTube 1080p', res: '1080p', fps: 30, codec: 'h264', vkbps: 8000, akbps: 192 },
  { id: 'yt_2k', label: 'YouTube 2K QHD', res: '2k', fps: 30, codec: 'h264', vkbps: 14000, akbps: 256 },
  { id: 'yt_4k_hi', label: 'YouTube 4K / HEVC Master', res: '2k', fps: 60, codec: 'h265', vkbps: 24000, akbps: 320 },
  { id: 'shorts', label: 'Shorts 1080×1920', res: 'shorts_1080p', fps: 30, codec: 'h264', vkbps: 8000, akbps: 192 },
  { id: 'reels', label: 'Instagram Reels', res: 'shorts_1080p', fps: 30, codec: 'h264', vkbps: 7000, akbps: 192 },
  { id: 'custom', label: 'Custom', res: '1080p', fps: 30, codec: 'h264', vkbps: 8000, akbps: 192 },
];

export const ExportCenterPage: React.FC<ExportCenterPageProps> = ({
  initialProjectId,
  videos = [],
  onRefreshLibrary,
  onPreviewVideo,
  onUploadVideo,
  onNotify,
}) => {
  const [selectedPreset, setSelectedPreset] = useState('yt_1080p');
  const [projects, setProjects] = useState<ProjectRecord[]>([]);
  const [projectId, setProjectId] = useState(initialProjectId || '');
  const [resolution, setResolution] = useState<'1080p' | '2k' | 'shorts_1080p' | 'shorts_2k'>('1080p');
  const [fps, setFps] = useState<24 | 25 | 30 | 50 | 60>(30);
  const [codec, setCodec] = useState<'h264' | 'h265'>('h264');
  const [vBitrate, setVBitrate] = useState(8000);
  const [aBitrate, setABitrate] = useState(192);
  const [useHw, setUseHw] = useState(true);
  const [burnSubtitles, setBurnSubtitles] = useState(true);
  const [outputName, setOutputName] = useState('');
  const [shortCapSec, setShortCapSec] = useState<number>(60);
  const [jobs, setJobs] = useState<JobRecord[]>([]);
  const [qcReports, setQcReports] = useState<QCReport[]>([]);
  const [activeExportJobId, setActiveExportJobId] = useState<string | null>(null);
  const [showProcessModal, setShowProcessModal] = useState(false);

  const load = async () => {
    const [p, j, q] = await Promise.all([api.listProjects(), api.jobs(), api.listQc()]);
    setProjects(p.projects);
    if (!projectId && p.projects.length > 0) setProjectId(initialProjectId || p.projects[0].id);
    setJobs(j.jobs.filter((x: JobRecord) => x.job_type === 'render'));
    setQcReports(q.reports);
  };

  useEffect(() => {
    load();
    const t = setInterval(load, 850);
    return () => clearInterval(t);
  }, []);

  const selectedProjForSync = projects.find((p) => p.id === projectId) || null;
  useEffect(() => {
    if (!selectedProjForSync) return;
    const ar = selectedProjForSync.timeline?.aspect_ratio || (selectedProjForSync.height > selectedProjForSync.width ? '9:16' : '16:9');
    if (ar === '9:16') {
      setSelectedPreset('shorts');
      setResolution((r) => (r.startsWith('shorts_') ? r : 'shorts_1080p'));
      const td = Number(selectedProjForSync.timeline?.target_duration_sec || 60);
      setShortCapSec(Math.min(60, Math.max(15, td)));
    } else if (ar === '16:9' && selectedPreset === 'shorts') {
      setSelectedPreset('yt_1080p');
      setResolution('1080p');
    }
  }, [projectId, selectedProjForSync?.timeline?.aspect_ratio, selectedProjForSync?.timeline?.target_duration_sec]);

  const handleStartExport = async () => {
    if (!projectId) return onNotify('Create or select a project first.', 'err');
    const isShortOut = resolution.startsWith('shorts_');
    try {
      const job = await api.renderProject({
        project_id: projectId,
        resolution,
        fps,
        codec,
        video_bitrate_kbps: vBitrate,
        audio_bitrate_kbps: aBitrate,
        use_hardware_accel: useHw,
        burn_subtitles: burnSubtitles,
        output_name: outputName.trim() || null,
        max_duration_sec: isShortOut && shortCapSec > 0 ? Math.min(60, shortCapSec) : null,
      });
      setActiveExportJobId(job.id);
      setShowProcessModal(true);
      onNotify('Started FFmpeg Export with live preview & telemetry.');
      await load();
      setTimeout(onRefreshLibrary, 2500);
    } catch (e: any) {
      onNotify(e.message, 'err');
    }
  };

  const selectedProj = projects.find((p) => p.id === projectId) || null;
  const sourceVid =
    videos.find((v) => v.id === (selectedProj?.source_video_id || selectedProj?.timeline?.clips?.[0]?.video_id)) || null;
  const activeExportJob = jobs.find((j) => j.id === activeExportJobId) || null;
  const rawEstDurationSec = Math.max(
    1,
    ...(selectedProj?.timeline?.clips || []).map((c) => c.timeline_start + Math.max(0.5, c.source_end - c.source_start)),
    sourceVid?.duration || 10
  );
  const estDurationSec = resolution.startsWith('shorts_') && shortCapSec > 0
    ? Math.min(rawEstDurationSec, Math.min(60, shortCapSec))
    : rawEstDurationSec;
  const estSizeMb = (((vBitrate + aBitrate) * estDurationSec) / 8192).toFixed(1);

  return (
    <div className="space-y-6">
      <div className="studio-card rounded-xl p-6">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h1 className="text-xl font-bold tracking-tight text-white">Export Studio</h1>
            <p className="mt-0.5 text-xs text-slate-400">
              Render MP4 (H.264 / H.265 + AAC Stereo) cleanly to your local Exports folder. Outputs up to 2K crisp master (HEVC 24Mbps high-bitrate profile supported).
            </p>
          </div>
          <div className="rounded-lg border border-white/10 bg-[#090B10] px-3 py-2 text-right text-xs">
            <div className="text-[10px] text-slate-400">Est. Output Size ({Math.round(estDurationSec)}s)</div>
            <div className="font-mono font-bold text-blue-300">~{estSizeMb} MB</div>
          </div>
        </div>

        {/* Export Presets Bar */}
        <div className="mt-4 flex flex-wrap gap-1.5">
          {EXPORT_PRESETS.map((pr) => (
            <button
              key={pr.id}
              onClick={() => {
                setSelectedPreset(pr.id);
                if (pr.id !== 'custom') {
                  setResolution(pr.res);
                  setFps(pr.fps);
                  setCodec(pr.codec);
                  setVBitrate(pr.vkbps);
                  setABitrate(pr.akbps);
                }
              }}
              className={`rounded-lg border px-3 py-1.5 text-xs font-medium transition ${
                selectedPreset === pr.id
                  ? 'border-blue-500 bg-blue-600 text-white'
                  : 'border-white/10 bg-[#191F2B] text-slate-300 hover:text-white'
              }`}
            >
              {pr.label}
            </button>
          ))}
        </div>

        <div className="mt-5 grid gap-3.5 sm:grid-cols-2 lg:grid-cols-4 text-xs">
          <label className="space-y-1.5">
            <span className="font-medium text-slate-400">Timeline Project</span>
            <select value={projectId} onChange={(e) => setProjectId(e.target.value)} className="studio-input w-full rounded-xl px-3 py-2">
              {projects.map((p) => (
                <option key={p.id} value={p.id}>{p.name}</option>
              ))}
            </select>
          </label>
          <label className="space-y-1.5">
            <span className="font-medium text-slate-400">Resolution Preset</span>
            <select value={resolution} onChange={(e) => setResolution(e.target.value as any)} className="studio-input w-full rounded-xl px-3 py-2">
              <option value="1080p">1920×1080 Full HD (16:9)</option>
              <option value="2k">2560×1440 QHD 2K (16:9)</option>
              <option value="shorts_1080p">1080×1920 Vertical Full HD (9:16)</option>
              <option value="shorts_2k">1440×2560 Vertical 2K (9:16)</option>
            </select>
          </label>
          <label className="space-y-1.5">
            <span className="font-medium text-slate-400">Frame Rate</span>
            <select value={fps} onChange={(e) => setFps(Number(e.target.value) as any)} className="studio-input w-full rounded-xl px-3 py-2">
              {[24, 25, 30, 50, 60].map((f) => (
                <option key={f} value={f}>{f} FPS</option>
              ))}
            </select>
          </label>
          <label className="space-y-1.5">
            <span className="font-medium text-slate-400">Codec</span>
            <select value={codec} onChange={(e) => setCodec(e.target.value as any)} className="studio-input w-full rounded-xl px-3 py-2">
              <option value="h264">H.264 (MP4 Universal)</option>
              <option value="h265">H.265 / HEVC</option>
            </select>
          </label>
          <label className="space-y-1.5">
            <span className="font-medium text-slate-400">Video Bitrate (kbps)</span>
            <input type="number" min={1000} max={50000} step={500} value={vBitrate} onChange={(e) => setVBitrate(Number(e.target.value))} className="studio-input w-full rounded-xl px-3 py-2" />
          </label>
          <label className="space-y-1.5">
            <span className="font-medium text-slate-400">Audio Bitrate (kbps)</span>
            <input type="number" min={96} max={512} step={32} value={aBitrate} onChange={(e) => setABitrate(Number(e.target.value))} className="studio-input w-full rounded-xl px-3 py-2" />
          </label>
          <label className="space-y-1.5">
            <span className="font-medium text-slate-400">Output Name (optional)</span>
            <input value={outputName} onChange={(e) => setOutputName(e.target.value)} placeholder="Final Cut" className="studio-input w-full rounded-xl px-3 py-2" />
          </label>
          {resolution.startsWith('shorts_') && (
            <label className="space-y-1.5">
              <span className="font-medium text-pink-300">9:16 Short Max Duration (Max 60s)</span>
              <select
                value={shortCapSec}
                onChange={(e) => setShortCapSec(Number(e.target.value))}
                className="studio-input w-full rounded-xl border-pink-500/35 px-3 py-2 text-pink-100"
              >
                <option value={15}>Cap at 15s (Fast Hook)</option>
                <option value={30}>Cap at 30s (Recommended Short)</option>
                <option value={40}>Cap at 40s (Mid-Story Short)</option>
                <option value={60}>Cap at 60s (YouTube Shorts Max)</option>
                <option value={0}>No Cap (Use Full Timeline)</option>
              </select>
            </label>
          )}
          <div className="flex flex-col justify-end gap-2">
            <label className="flex items-center gap-2 text-slate-300">
              <input type="checkbox" checked={useHw} onChange={(e) => setUseHw(e.target.checked)} />
              Hardware Encode (CPU fallback)
            </label>
            <label className="flex items-center gap-2 text-slate-300">
              <input type="checkbox" checked={burnSubtitles} onChange={(e) => setBurnSubtitles(e.target.checked)} />
              Burn Subtitles (if generated)
            </label>
          </div>
        </div>

        <button
          onClick={handleStartExport}
          disabled={!projectId}
          className="mt-5 flex items-center gap-2 rounded-xl bg-gradient-to-r from-emerald-500 to-teal-500 px-5 py-2.5 text-sm font-bold text-white shadow-lg transition hover:brightness-110 disabled:opacity-40"
        >
          <Download className="h-4 w-4" /> Queue FFmpeg Export
        </button>
      </div>

      {/* Export Queue + QC Reports */}
      <div className="grid gap-5 lg:grid-cols-2">
        <div className="studio-card rounded-2xl p-5 text-xs">
          <div className="flex items-center justify-between">
            <h2 className="text-sm font-bold text-white">Export Queue ({jobs.length})</h2>
            <div className="flex items-center gap-1.5">
              {jobs.some((j) => j.status === 'failed' || j.status === 'cancelled') && (
                <button
                  onClick={() => api.clearJobs('failed', 'render').then((r) => { load(); onNotify(`Cleared ${r.deleted_count} failed export(s).`); })}
                  className="inline-flex items-center gap-1 rounded-lg border border-rose-500/30 bg-rose-500/10 px-2.5 py-1 text-[11px] font-semibold text-rose-300 hover:bg-rose-500/20"
                  title="Remove failed & cancelled export jobs"
                >
                  <Trash2 className="h-3 w-3" /> Clear Failed
                </button>
              )}
              <button onClick={load} className="rounded-lg p-1.5 text-slate-400 hover:bg-white/10 hover:text-white"><RefreshCw className="h-4 w-4" /></button>
            </div>
          </div>
          <div className="mt-3.5 space-y-3">
            {jobs.map((j) => {
              const running = j.status === 'running' || j.status === 'queued';
              return (
                <div key={j.id} className="studio-well rounded-xl p-3.5">
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-bold text-slate-100">{j.title}</span>
                    <span className="rounded-full border border-white/10 bg-white/5 px-2.5 py-0.5 text-[10px] font-bold uppercase text-slate-200">{j.status}</span>
                  </div>
                  <div className="mt-1.5 flex items-center justify-between text-[11px] text-slate-400">
                    <span>{j.stage}</span>
                    <span className="flex items-center gap-2 font-mono tabular-nums">
                      <Clock className="h-3 w-3" />
                      {formatEta(j.result?.elapsed_seconds)}
                      {running && j.result?.eta_seconds != null && ` • ETA ~${formatEta(j.result.eta_seconds)}`}
                      • {Math.round(j.progress)}%
                    </span>
                  </div>
                  <div className="mt-2 h-2 overflow-hidden rounded-full bg-slate-900">
                    <div className="h-full rounded-full bg-gradient-to-r from-emerald-500 to-teal-400 transition-all" style={{ width: `${j.progress}%` }} />
                  </div>
                  {j.result?.render?.upscaled_source_warning && (
                    <div className="mt-2 text-amber-300">{j.result.render.upscaled_source_warning}</div>
                  )}
                  {j.error_text && <div className="mt-2 text-rose-400">{j.error_text}</div>}
                  <div className="mt-2.5 flex gap-2">
                    {running && (
                      <button onClick={() => api.cancelJob(j.id).then(load)} className="flex items-center gap-1 rounded-lg border border-rose-500/30 bg-rose-500/15 px-2.5 py-1 text-rose-300">
                        <StopCircle className="h-3 w-3" /> Cancel
                      </button>
                    )}
                    {(j.status === 'failed' || j.status === 'cancelled') && (
                      <button onClick={() => api.retryJob(j.id).then(load)} className="flex items-center gap-1 rounded-lg border border-blue-400/30 bg-blue-500/20 px-2.5 py-1 text-blue-200">
                        <RotateCcw className="h-3 w-3" /> Retry
                      </button>
                    )}
                    {j.status === 'completed' && j.result?.video && onPreviewVideo && (
                      <button onClick={() => onPreviewVideo(j.result.video)} className="flex items-center gap-1 rounded-lg bg-emerald-600 px-2.5 py-1 font-semibold text-white hover:bg-emerald-500">
                        <Play className="h-3 w-3" /> Play Exported Video
                      </button>
                    )}
                    {j.status === 'completed' && j.result?.video && onUploadVideo && (
                      <button onClick={() => onUploadVideo(j.result.video)} className="flex items-center gap-1 rounded-lg border border-rose-500/40 bg-rose-500/15 px-2.5 py-1 font-semibold text-rose-200 hover:bg-rose-500/25">
                        <UploadCloud className="h-3 w-3" /> Upload to YouTube
                      </button>
                    )}
                    <button
                      onClick={() => api.deleteJob(j.id, running).then(() => { load(); onNotify('Deleted queue entry.'); }).catch((e: any) => onNotify(e.message, 'err'))}
                      className="ml-auto flex items-center gap-1 rounded-lg border border-white/10 bg-white/5 px-2 py-1 text-rose-300 hover:bg-rose-500/15"
                      title={running ? 'Force remove active export' : 'Delete export job'}
                    >
                      <Trash2 className="h-3 w-3" /> Delete
                    </button>
                  </div>
                </div>
              );
            })}
          </div>
        </div>

        <div className="studio-card rounded-2xl p-5 text-xs">
          <h2 className="flex items-center gap-2 text-sm font-bold text-white">
            <ShieldCheck className="h-4 w-4 text-emerald-400" /> Recent Quality Control Reports
          </h2>
          <div className="mt-3.5 max-h-96 space-y-2.5 overflow-y-auto pr-1">
            {qcReports.map((r) => (
              <div key={r.id} className="studio-well rounded-xl p-3.5">
                <div className="flex items-center justify-between gap-2">
                  <span className="truncate font-semibold text-slate-200">{r.target_path || r.project_id}</span>
                  <span className={`rounded-full px-2.5 py-0.5 text-[10px] font-bold ${r.passed ? 'bg-emerald-500/20 text-emerald-300' : 'bg-rose-500/20 text-rose-300'}`}>
                    {r.passed ? 'PASSED' : 'BLOCKED'}
                  </span>
                </div>
                {r.issues.length > 0 && (
                  <div className="mt-1.5 text-amber-300">{r.issues.map((i) => i.message).join(' | ')}</div>
                )}
              </div>
            ))}
          </div>
        </div>
      </div>

      <StudioProcessModal
        open={showProcessModal}
        title={`Exporting ${outputName.trim() || selectedProj?.name || 'Video'}`}
        subtitle="Non-destructive FFmpeg Hardware Render & Quality Control"
        job={activeExportJob}
        sourceVideo={sourceVid}
        timelineClips={selectedProj?.timeline?.clips.filter((c) => c.clip_type === 'video' || c.track_id === 'v1')}
        brollClips={selectedProj?.timeline?.clips.filter((c) => c.clip_type === 'broll' || c.track_id === 'v2')}
        textClips={selectedProj?.timeline?.clips.filter((c) => c.clip_type === 'text' || c.track_id === 's1')}
        videosList={videos}
        aspectRatio={resolution.startsWith('shorts_') ? '9:16' : '16:9'}
        accent="emerald"
        stages={[
          'Pre-render Quality Control',
          'Filtergraph & Audio Loudnorm',
          'FFmpeg Hardware Encode',
          'Post-render QC & Index',
        ]}
        specs={[
          { label: 'Project', value: selectedProj?.name || 'Selected Timeline' },
          { label: 'Resolution', value: resolution.toUpperCase(), highlight: true },
          { label: 'Codec', value: `${codec.toUpperCase()} (${useHw ? 'HW Accel' : 'CPU'})` },
          { label: 'Frame Rate', value: `${fps} FPS` },
          { label: 'Video Bitrate', value: `${vBitrate} kbps` },
          { label: 'Subtitles', value: burnSubtitles ? 'Burned-in' : 'Disabled' },
        ]}
        onCancel={activeExportJob ? () => api.cancelJob(activeExportJob.id).then(load) : undefined}
        onClose={() => {
          setShowProcessModal(false);
          onRefreshLibrary();
        }}
      />
    </div>
  );
};
