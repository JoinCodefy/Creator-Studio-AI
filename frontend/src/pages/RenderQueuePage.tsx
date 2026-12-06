import React, { useEffect, useState } from 'react';
import { Activity, Clock, Download, Play, RefreshCw, RotateCcw, StopCircle, Trash2, XCircle } from 'lucide-react';
import { JobRecord, PageId, VideoRecord } from '../types';
import { api, formatEta } from '../api/client';
import { EmptyState, StatusPill, StudioButton } from '../components/ui/StudioUI';

interface RenderQueuePageProps {
  jobs: JobRecord[];
  videos: VideoRecord[];
  onRefreshJobs: () => Promise<void>;
  onPreviewVideo: (v: VideoRecord) => void;
  onNavigate: (page: PageId) => void;
  onNotify: (msg: string, type?: 'ok' | 'err') => void;
}

export const RenderQueuePage: React.FC<RenderQueuePageProps> = ({
  jobs,
  videos,
  onRefreshJobs,
  onPreviewVideo,
  onNavigate,
  onNotify,
}) => {
  const [batches, setBatches] = useState<any[]>([]);
  const [filter, setFilter] = useState<'all' | 'active' | 'completed' | 'failed'>('all');

  const loadBatches = async () => {
    try {
      const r = await api.studioListBatches();
      setBatches(r.batches || []);
    } catch {
      // ignore if empty
    }
  };

  useEffect(() => {
    loadBatches();
  }, []);

  const filtered = jobs.filter((j) => {
    if (filter === 'active') return j.status === 'running' || j.status === 'queued';
    if (filter === 'completed') return j.status === 'completed';
    if (filter === 'failed') return j.status === 'failed' || j.status === 'cancelled';
    return true;
  });

  const failedCount = jobs.filter((j) => j.status === 'failed' || j.status === 'cancelled').length;
  const finishedCount = jobs.filter((j) => j.status === 'completed' || j.status === 'failed' || j.status === 'cancelled').length;

  const handleCancel = async (id: string) => {
    try {
      await api.cancelJob(id);
      await onRefreshJobs();
      onNotify('Job cancelled.');
    } catch (e: any) {
      onNotify(e.message, 'err');
    }
  };

  const handleRetry = async (id: string) => {
    try {
      await api.retryJob(id);
      await onRefreshJobs();
      onNotify('Retrying job...');
    } catch (e: any) {
      onNotify(e.message, 'err');
    }
  };

  const handleDeleteJob = async (job: JobRecord) => {
    const running = job.status === 'running' || job.status === 'queued';
    try {
      await api.deleteJob(job.id, running);
      await onRefreshJobs();
      onNotify(`Deleted queue item "${job.title || job.job_type}".`);
    } catch (e: any) {
      onNotify(e.message, 'err');
    }
  };

  const handleClearScope = async (scope: 'failed' | 'finished') => {
    try {
      const res = await api.clearJobs(scope);
      await onRefreshJobs();
      onNotify(`Removed ${res.deleted_count} ${scope === 'failed' ? 'failed/cancelled' : 'finished'} job(s) from queue.`);
    } catch (e: any) {
      onNotify(e.message, 'err');
    }
  };

  const handleDeleteBatch = async (batchId: string) => {
    try {
      await api.studioDeleteBatch(batchId);
      await loadBatches();
      onNotify('Removed batch run from queue.');
    } catch (e: any) {
      onNotify(e.message, 'err');
    }
  };

  return (
    <div className="space-y-5">
      <div className="studio-card flex flex-wrap items-center justify-between gap-3 rounded-2xl p-5">
        <div>
          <h1 className="text-lg font-bold text-white">Render &amp; Processing Queue</h1>
          <p className="text-xs text-slate-400">
            Track FFmpeg exports, AI edits, Style analysis, and batch renders cleanly without cluttering the timeline workspace.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <div className="studio-well flex rounded-xl p-1 text-xs">
            {(['all', 'active', 'completed', 'failed'] as const).map((k) => (
              <button
                key={k}
                onClick={() => setFilter(k)}
                className={`rounded-lg px-3 py-1 font-semibold capitalize transition ${
                  filter === k ? 'bg-gradient-to-r from-blue-600 to-indigo-600 text-white shadow' : 'text-slate-400 hover:text-white'
                }`}
              >
                {k}
              </button>
            ))}
          </div>
          <StudioButton variant="secondary" size="sm" onClick={() => { onRefreshJobs(); loadBatches(); }}>
            <RefreshCw className="h-3.5 w-3.5" /> Refresh
          </StudioButton>
          {failedCount > 0 && (
            <StudioButton
              variant="danger"
              size="sm"
              onClick={() => handleClearScope('failed')}
              title="Delete all failed & cancelled queue items"
            >
              <Trash2 className="h-3.5 w-3.5" /> Clear Failed ({failedCount})
            </StudioButton>
          )}
          {finishedCount > 0 && (
            <StudioButton
              variant="secondary"
              size="sm"
              onClick={() => handleClearScope('finished')}
              title="Delete all completed, failed & cancelled queue items"
            >
              <Trash2 className="h-3.5 w-3.5 text-rose-400" /> Clear All Finished ({finishedCount})
            </StudioButton>
          )}
          <StudioButton variant="primary" size="sm" onClick={() => onNavigate('export')}>
            <Download className="h-3.5 w-3.5" /> Open Export Studio
          </StudioButton>
        </div>
      </div>

      {filtered.length === 0 ? (
        <EmptyState
          icon={Activity}
          title="Queue is empty"
          description="Start an FFmpeg render from Export Studio or an AI Edit pipeline to monitor progress and outputs here."
          action={
            <StudioButton variant="primary" onClick={() => onNavigate('export')}>
              <Download className="h-3.5 w-3.5" /> Open Export Studio
            </StudioButton>
          }
        />
      ) : (
        <div className="space-y-2.5">
          {filtered.map((j) => {
            const running = j.status === 'running' || j.status === 'queued';
            const outVidId = j.result?.video?.id;
            const outVid = outVidId ? videos.find((v) => v.id === outVidId) : undefined;
            return (
              <div key={j.id} className="studio-card rounded-xl p-4 text-xs">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <div className="flex items-center gap-2">
                      <span className="text-sm font-semibold text-white">{j.title || j.job_type}</span>
                      <StatusPill tone={j.status === 'completed' ? 'ok' : j.status === 'failed' ? 'err' : running ? 'active' : 'neutral'}>
                        {j.status}
                      </StatusPill>
                    </div>
                    <div className="mt-1 text-[11px] text-slate-400">
                      Type: {j.job_type} • Stage: {j.stage} • Updated {new Date(j.updated_at).toLocaleTimeString()}
                    </div>
                  </div>

                  <div className="flex items-center gap-2">
                    <span className="flex items-center gap-1 font-mono text-[11px] text-slate-300 tabular-nums">
                      <Clock className="h-3.5 w-3.5 text-slate-500" />
                      {formatEta(j.result?.elapsed_seconds)} • {Math.round(j.progress)}%
                    </span>
                    {running && (
                      <StudioButton variant="danger" size="xs" onClick={() => handleCancel(j.id)}>
                        <StopCircle className="h-3 w-3" /> Cancel
                      </StudioButton>
                    )}
                    {(j.status === 'failed' || j.status === 'cancelled') && (
                      <StudioButton variant="secondary" size="xs" onClick={() => handleRetry(j.id)}>
                        <RotateCcw className="h-3 w-3" /> Retry
                      </StudioButton>
                    )}
                    {outVid && (
                      <StudioButton variant="primary" size="xs" onClick={() => onPreviewVideo(outVid)}>
                        <Play className="h-3 w-3" /> Play Output
                      </StudioButton>
                    )}
                    <StudioButton
                      variant="ghost"
                      size="xs"
                      onClick={() => handleDeleteJob(j)}
                      title={running ? 'Force stop and remove from queue' : 'Delete from Render Queue'}
                    >
                      <Trash2 className="h-3.5 w-3.5 text-rose-400" /> Delete
                    </StudioButton>
                  </div>
                </div>

                <div className="mt-2.5 h-1.5 w-full overflow-hidden rounded-full bg-[#090B10]">
                  <div
                    className={`h-full transition-all ${j.status === 'failed' ? 'bg-rose-500' : j.status === 'completed' ? 'bg-emerald-500' : 'bg-blue-500'}`}
                    style={{ width: `${j.progress}%` }}
                  />
                </div>

                {j.error_text && (
                  <div className="mt-2 flex items-start gap-1.5 rounded-md border border-rose-500/30 bg-rose-500/10 p-2 text-[11px] text-rose-300">
                    <XCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" /> {j.error_text}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}

      {batches.length > 0 && (
        <div className="studio-card space-y-2.5 rounded-xl p-4 text-xs">
          <div className="text-sm font-semibold text-white">Batch Processing Runs ({batches.length})</div>
          {batches.map((b) => (
            <div key={b.id} className="studio-well flex items-center justify-between rounded-lg p-3">
              <div>
                <div className="font-semibold text-white">{b.name} ({b.operation})</div>
                <div className="text-[11px] text-slate-400">{b.completed_items}/{b.total_items} completed</div>
              </div>
              <div className="flex items-center gap-2">
                <StatusPill tone={b.status === 'completed' ? 'ok' : b.status === 'failed' ? 'err' : 'active'}>{b.status}</StatusPill>
                {b.status === 'running' && (
                  <StudioButton variant="danger" size="xs" onClick={() => api.studioCancelBatch(b.id).then(loadBatches)}>Cancel</StudioButton>
                )}
                {b.status === 'failed' && (
                  <StudioButton variant="secondary" size="xs" onClick={() => api.studioRetryBatch(b.id).then(loadBatches)}>Retry</StudioButton>
                )}
                <StudioButton variant="ghost" size="xs" onClick={() => handleDeleteBatch(b.id)} title="Delete batch item">
                  <Trash2 className="h-3.5 w-3.5 text-rose-400" /> Delete
                </StudioButton>
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
};
