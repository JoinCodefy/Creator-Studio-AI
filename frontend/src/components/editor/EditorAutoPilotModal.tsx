import React, { useEffect, useState } from 'react';
import {
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Clock,
  Loader2,
  Pause,
  Play,
  Sliders,
  Sparkles,
  Square,
  X,
  XCircle,
} from 'lucide-react';
import { AgentProfileRecord, AgentWorkflowRecord, ProjectRecord, StyleProfile, VideoRecord } from '../../types';
import { api, formatDuration } from '../../api/client';
import { useSmoothProgress } from '../../hooks/useSmoothProgress';
import { StatusPill, StudioButton } from '../ui/StudioUI';

interface EditorAutoPilotModalProps {
  open: boolean;
  project: ProjectRecord | null;
  videos: VideoRecord[];
  styles: StyleProfile[];
  onClose: () => void;
  onProjectUpdated: (project: ProjectRecord) => void;
  onNotify: (msg: string, type?: 'ok' | 'err') => void;
}

export const EditorAutoPilotModal: React.FC<EditorAutoPilotModalProps> = ({
  open,
  project,
  videos,
  styles,
  onClose,
  onProjectUpdated,
  onNotify,
}) => {
  const [mode, setMode] = useState<'auto_pilot' | 'hybrid' | 'manual_control'>('auto_pilot');
  const [profiles, setProfiles] = useState<AgentProfileRecord[]>([]);
  const [selectedProfileId, setSelectedProfileId] = useState('prof_yt_pro');
  const [refStyleId, setRefStyleId] = useState('');
  const [subtitleStyle, setSubtitleStyle] = useState('fintalks_glow');
  const [targetRes, setTargetRes] = useState<'1080p' | '2k' | 'shorts_1080p' | 'shorts_2k'>(
    project?.timeline?.aspect_ratio === '9:16' ? 'shorts_1080p' : '1080p'
  );
  const [shortDurationSec, setShortDurationSec] = useState<15 | 30 | 40 | 60>(() => {
    const td = Number(project?.timeline?.target_duration_sec || 30);
    return ([15, 30, 40, 60].includes(td) ? td : 30) as 15 | 30 | 40 | 60;
  });

  useEffect(() => {
    if (project?.timeline?.aspect_ratio === '9:16') {
      setTargetRes((r) => (r.startsWith('shorts_') ? r : 'shorts_1080p'));
      const td = Number(project?.timeline?.target_duration_sec || 30);
      if ([15, 30, 40, 60].includes(td)) setShortDurationSec(td as 15 | 30 | 40 | 60);
    } else if (project?.timeline?.aspect_ratio === '16:9') {
      setTargetRes((r) => (r.startsWith('shorts_') ? '1080p' : r));
    }
  }, [project?.id, project?.timeline?.aspect_ratio, project?.timeline?.target_duration_sec]);
  const [enableBroll, setEnableBroll] = useState(true);
  const [enableSfx, setEnableSfx] = useState(true);
  const [enablePip, setEnablePip] = useState(true);
  const [enableMusic, setEnableMusic] = useState(true);
  const [enableMotionGfx, setEnableMotionGfx] = useState(true);
  const [instructions, setInstructions] = useState('Clean pacing cuts, zoom motion, balanced voice EQ, and crisp captions.');

  const [showAdvanced, setShowAdvanced] = useState(false);
  const [activeWf, setActiveWf] = useState<AgentWorkflowRecord | null>(null);
  const [launching, setLaunching] = useState(false);

  useEffect(() => {
    if (!open) return;
    api.controlProfiles().then((r) => setProfiles(r.profiles || [])).catch(() => {});
  }, [open]);

  useEffect(() => {
    if (!activeWf || !['running', 'planned'].includes(activeWf.status)) return;
    const t = setInterval(async () => {
      try {
        const res = await api.controlWorkflow(activeWf.id);
        setActiveWf(res.workflow);
        if (res.workflow.status === 'completed') {
          const fresh = await api.getProject(res.workflow.project_id);
          onProjectUpdated(fresh.project || fresh);
          onNotify('AI AutoPilot finished editing your project!');
        }
      } catch {
        // ignore transient poll hiccup
      }
    }, 650);
    return () => clearInterval(t);
  }, [activeWf?.id, activeWf?.status]);

  const wfRunning = activeWf?.status === 'running' || activeWf?.status === 'planned';
  const wfCompleted = activeWf?.status === 'completed';
  const { displayPct, elapsedSec } = useSmoothProgress(
    activeWf?.progress || 0,
    Boolean(wfRunning),
    Boolean(wfCompleted),
    activeWf?.id || null
  );

  if (!open || !project) return null;

  const sourceVidId = project.source_video_id || project.timeline.clips.find((c) => c.video_id)?.video_id || videos[0]?.id || '';

  const handleStart = async () => {
    if (!sourceVidId) return onNotify('Add a video to the project first.', 'err');
    setLaunching(true);
    try {
      const enabledAgents = [
        'ai_project_manager',
        'video_analyst',
        'storytelling_agent',
        'transcription_agent',
        'smart_cutting_agent',
        enableBroll || enablePip ? 'broll_agent' : null,
        enableSfx || enableMusic ? 'sound_designer_agent' : null,
        enableMotionGfx ? 'motion_graphics_agent' : null,
        'camera_director_agent',
        'colorist_agent',
        'audio_engineer_agent',
        'quality_inspector_agent',
        'rendering_agent',
      ].filter(Boolean) as string[];

      const res = await api.controlPlanWorkflow({
        project_id: project.id,
        video_id: sourceVidId,
        mode,
        prompt: instructions,
        profile_id: selectedProfileId,
        enabled_agents: mode === 'manual_control' ? enabledAgents : undefined,
        editing_prefs: {
          subtitle_style: subtitleStyle,
          style_profile_id: refStyleId || 'style_fintalks_preset',
          aspect: targetRes.startsWith('shorts_') ? '9:16' : '16:9',
          ...(targetRes.startsWith('shorts_') ? { target_duration_sec: shortDurationSec } : {}),
        },
        render_prefs: {
          resolution: targetRes,
          burn_subtitles: true,
          use_hardware_accel: true,
        },
        auto_start: mode !== 'hybrid',
      });
      setActiveWf(res.workflow);
      onNotify(mode === 'hybrid' ? 'AI Plan prepared — approve to start rendering.' : 'AI AutoPilot started.');
    } catch (e: any) {
      onNotify(e.message, 'err');
    } finally {
      setLaunching(false);
    }
  };

  const runningNode = activeWf?.nodes.find((n) => n.status === 'running') || activeWf?.nodes.find((n) => n.status === 'waiting_for_approval');
  const failedNodes = (activeWf?.nodes || []).filter((n) => n.status === 'failed');

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/80 p-4 backdrop-blur-sm">
      <div className="flex max-h-[90vh] w-full max-w-2xl flex-col overflow-hidden rounded-xl border border-white/10 bg-[#121620] shadow-2xl">
        <div className="flex items-center justify-between border-b border-white/[0.08] bg-[#0B0D12] px-5 py-3.5">
          <div className="flex items-center gap-2 text-sm font-bold text-white">
            <Sparkles className="h-4 w-4 text-blue-400" /> AI Edit &amp; AutoPilot Setup
          </div>
          <button onClick={onClose} className="rounded-md p-1 text-slate-400 hover:bg-white/5 hover:text-white">
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="flex-1 space-y-4 overflow-y-auto p-5 text-xs">
          {/* Format Distinction: Full 16:9 Video vs 9:16 Vertical Short (Max 60s) */}
          <div className="grid grid-cols-2 gap-2">
            <button
              type="button"
              onClick={() => targetRes.startsWith('shorts_') && setTargetRes('1080p')}
              className={`rounded-xl border px-3 py-2 text-left transition ${
                !targetRes.startsWith('shorts_')
                  ? 'border-indigo-500 bg-indigo-500/15 text-white'
                  : 'border-white/10 bg-[#141923] text-slate-300 hover:border-white/20'
              }`}
            >
              <div className="font-bold">16:9 Full Video</div>
              <div className="text-[10px] text-slate-400">Edits complete raw video end-to-end</div>
            </button>
            <button
              type="button"
              onClick={() => !targetRes.startsWith('shorts_') && setTargetRes('shorts_1080p')}
              className={`rounded-xl border px-3 py-2 text-left transition ${
                targetRes.startsWith('shorts_')
                  ? 'border-pink-500 bg-pink-500/15 text-white'
                  : 'border-white/10 bg-[#141923] text-slate-300 hover:border-white/20'
              }`}
            >
              <div className="font-bold">9:16 Short / Reel (Max 60s)</div>
              <div className="text-[10px] text-slate-400">Auto-picks 15s / 30s / 40s / 60s highlight</div>
            </button>
          </div>

          {targetRes.startsWith('shorts_') && (
            <div className="rounded-xl border border-pink-500/30 bg-pink-950/20 p-3 space-y-2">
              <div className="flex items-center justify-between">
                <span className="font-bold text-pink-200">Short Target Duration (Max 60s)</span>
                <span className="text-[10px] text-slate-300">Never exports the full raw video</span>
              </div>
              <div className="grid grid-cols-4 gap-2">
                {([15, 30, 40, 60] as const).map((sec) => (
                  <button
                    key={sec}
                    type="button"
                    onClick={() => setShortDurationSec(sec)}
                    className={`rounded-lg border px-2 py-1.5 font-bold transition ${
                      shortDurationSec === sec
                        ? 'border-pink-400 bg-pink-600/30 text-white'
                        : 'border-white/10 bg-[#141923] text-slate-300'
                    }`}
                  >
                    {sec}s{sec === 60 ? ' Max' : ''}
                  </button>
                ))}
              </div>
            </div>
          )}

          {/* Execution Mode Selector */}
          <div className="grid grid-cols-3 gap-2">
            {[
              { id: 'auto_pilot' as const, label: 'Fully Automatic' },
              { id: 'hybrid' as const, label: 'AI Assisted' },
              { id: 'manual_control' as const, label: 'Manual Selection' },
            ].map((m) => (
              <button
                key={m.id}
                onClick={() => setMode(m.id)}
                className={`rounded-lg border px-3 py-2 font-semibold transition ${
                  mode === m.id ? 'border-blue-500 bg-blue-600/20 text-white' : 'border-white/10 bg-[#191F2B] text-slate-300'
                }`}
              >
                {m.label}
              </button>
            ))}
          </div>

          <div className="grid gap-3 sm:grid-cols-2">
            <label className="space-y-1">
              <span className="font-medium text-slate-300">Editing Style Profile</span>
              <select value={selectedProfileId} onChange={(e) => setSelectedProfileId(e.target.value)} className="studio-input w-full rounded-lg px-2.5 py-2">
                {profiles.map((p) => (
                  <option key={p.id} value={p.id}>{p.name}</option>
                ))}
              </select>
            </label>
            <label className="space-y-1">
              <span className="font-medium text-slate-300">Reference Video Style</span>
              <select value={refStyleId} onChange={(e) => setRefStyleId(e.target.value)} className="studio-input w-full rounded-lg px-2.5 py-2">
                <option value="">Default Preset</option>
                {styles.map((s) => (
                  <option key={s.id} value={s.id}>{s.name}</option>
                ))}
              </select>
            </label>
            <label className="space-y-1">
              <span className="font-medium text-slate-300">Subtitle Style</span>
              <select value={subtitleStyle} onChange={(e) => setSubtitleStyle(e.target.value)} className="studio-input w-full rounded-lg px-2.5 py-2">
                <option value="fintalks_glow">Dynamic Glow Captions</option>
                <option value="highlight">Highlight Keywords</option>
                <option value="punchy">Punchy Yellow</option>
                <option value="studio">Studio Clean</option>
                <option value="minimal">Minimal</option>
              </select>
            </label>
            <label className="space-y-1">
              <span className="font-medium text-slate-300">Target Resolution</span>
              <select value={targetRes} onChange={(e) => setTargetRes(e.target.value as any)} className="studio-input w-full rounded-lg px-2.5 py-2">
                <option value="1080p">YouTube 1080p (16:9)</option>
                <option value="2k">YouTube 2K QHD (16:9)</option>
                <option value="shorts_1080p">Shorts / Reels Full HD (9:16)</option>
                <option value="shorts_2k">Shorts / Reels 2K (9:16)</option>
              </select>
            </label>
          </div>

          {/* Track Layer Toggles */}
          <div className="studio-well grid grid-cols-2 gap-2 rounded-lg p-3 sm:grid-cols-3">
            {[
              { label: 'Uploaded / AI B-Roll', val: enableBroll, set: setEnableBroll },
              { label: 'Custom Sound Effects', val: enableSfx, set: setEnableSfx },
              { label: 'PIP Overlays', val: enablePip, set: setEnablePip },
              { label: 'Background Music', val: enableMusic, set: setEnableMusic },
              { label: 'Motion Graphics', val: enableMotionGfx, set: setEnableMotionGfx },
            ].map((opt) => (
              <label key={opt.label} className="flex items-center gap-2 text-slate-200">
                <input type="checkbox" checked={opt.val} onChange={(e) => opt.set(e.target.checked)} />
                <span>{opt.label}</span>
              </label>
            ))}
          </div>

          {/* Collapsible Advanced Settings (Collapsed by Default) */}
          <div className="rounded-lg border border-white/10 bg-[#090B10]">
            <button
              onClick={() => setShowAdvanced((s) => !s)}
              className="flex w-full items-center justify-between px-3.5 py-2.5 text-left font-medium text-slate-300 hover:text-white"
            >
              <span className="flex items-center gap-1.5">
                <Sliders className="h-3.5 w-3.5 text-slate-400" /> Advanced Creative Instructions
              </span>
              {showAdvanced ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}
            </button>
            {showAdvanced && (
              <div className="border-t border-white/[0.06] p-3">
                <textarea
                  rows={2}
                  value={instructions}
                  onChange={(e) => setInstructions(e.target.value)}
                  className="studio-input w-full rounded-lg p-2 text-xs"
                />
              </div>
            )}
          </div>

          {/* Live Execution Telemetry */}
          {activeWf && (() => {
            const enabledNodes = activeWf.nodes.filter((n) => n.enabled);
            const doneCount = enabledNodes.filter((n) => n.status === 'completed' || n.status === 'skipped').length;
            const roundedPct = Math.round(displayPct);
            return (
              <div className="studio-well space-y-3 rounded-xl border border-indigo-500/25 p-3.5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2 font-semibold text-white">
                    {wfRunning ? (
                      <Loader2 className="h-4 w-4 animate-spin text-indigo-400" />
                    ) : wfCompleted ? (
                      <CheckCircle2 className="h-4 w-4 text-emerald-400" />
                    ) : null}
                    <span>
                      {runningNode ? `Active Agent: ${runningNode.name}` : `Status: ${activeWf.status.toUpperCase()}`}
                    </span>
                  </div>

                  <div className="flex items-center gap-2">
                    <span className="inline-flex items-center gap-1 font-mono text-[10px] text-slate-400 tabular-nums">
                      <Clock className="h-3 w-3" /> {formatDuration(elapsedSec)} • Step {Math.min(enabledNodes.length, doneCount + (runningNode ? 1 : 0))}/{enabledNodes.length}
                    </span>
                    <StatusPill tone={wfCompleted ? 'ok' : activeWf.status === 'failed' ? 'err' : 'active'}>
                      {roundedPct}%
                    </StatusPill>
                  </div>
                </div>

                {runningNode && (
                  <div className="flex items-center justify-between gap-2 rounded-lg bg-[#07090D] px-2.5 py-1.5 text-[11px] text-indigo-200">
                    <span className="truncate">{runningNode.message}</span>
                    {runningNode.tool_used && (
                      <span className="shrink-0 rounded border border-white/10 bg-[#141923] px-1.5 py-0.5 font-mono text-[9px] text-slate-300">
                        {runningNode.tool_used}
                      </span>
                    )}
                  </div>
                )}

                <div className="h-2 w-full overflow-hidden rounded-full bg-[#141923] p-0.5">
                  <div
                    className={`h-full rounded-full transition-all duration-300 ${
                      activeWf.status === 'failed'
                        ? 'bg-rose-500'
                        : wfCompleted
                          ? 'bg-emerald-500'
                          : 'studio-progress-flow bg-gradient-to-r from-blue-600 via-cyan-400 to-indigo-600'
                    }`}
                    style={{ width: `${Math.max(wfRunning ? 4 : 0, displayPct)}%` }}
                  />
                </div>

                {/* Live Agent Step Pills */}
                <div className="flex flex-wrap gap-1 pt-0.5">
                  {enabledNodes.map((n) => (
                    <span
                      key={n.id}
                      className={`inline-flex items-center gap-1 rounded-md border px-1.5 py-0.5 text-[9px] font-medium ${
                        n.status === 'completed'
                          ? 'border-emerald-500/30 bg-emerald-500/15 text-emerald-300'
                          : n.status === 'running'
                            ? 'border-blue-400/50 bg-blue-500/20 text-blue-200'
                            : n.status === 'failed'
                              ? 'border-rose-500/40 bg-rose-500/15 text-rose-300'
                              : 'border-white/[0.06] bg-[#0B0E15] text-slate-500'
                      }`}
                    >
                      {n.status === 'running' && <span className="h-1.5 w-1.5 animate-ping rounded-full bg-blue-400" />}
                      {n.name.replace(' Agent', '')}
                    </span>
                  ))}
                </div>

                {failedNodes.length > 0 && (
                  <div className="space-y-1 rounded-md border border-rose-500/35 bg-rose-500/10 p-2.5 text-[11px] text-rose-200">
                    {failedNodes.map((fn) => (
                      <div key={fn.id} className="flex items-start gap-1.5">
                        <XCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                        <span><strong>{fn.name}:</strong> {fn.error || fn.message}</span>
                      </div>
                    ))}
                  </div>
                )}

                <div className="flex flex-wrap gap-2 pt-1">
                  {activeWf.status === 'waiting_for_approval' && (
                    <StudioButton variant="primary" size="xs" onClick={async () => setActiveWf((await api.controlApproveWorkflow(activeWf.id, { auto_render: true })).workflow)}>
                      <Play className="h-3 w-3" /> Approve Plan &amp; Run
                    </StudioButton>
                  )}
                  {activeWf.status === 'running' && (
                    <StudioButton variant="secondary" size="xs" onClick={async () => setActiveWf((await api.controlPauseWorkflow(activeWf.id)).workflow)}>
                      <Pause className="h-3 w-3" /> Pause
                    </StudioButton>
                  )}
                  {activeWf.status === 'paused' && (
                    <StudioButton variant="primary" size="xs" onClick={async () => setActiveWf((await api.controlResumeWorkflow(activeWf.id)).workflow)}>
                      <Play className="h-3 w-3" /> Resume
                    </StudioButton>
                  )}
                  {['running', 'paused', 'waiting_for_approval'].includes(activeWf.status) && (
                    <StudioButton variant="danger" size="xs" onClick={async () => setActiveWf((await api.controlCancelWorkflow(activeWf.id)).workflow)}>
                      <Square className="h-3 w-3" /> Cancel
                    </StudioButton>
                  )}
                </div>
              </div>
            );
          })()}
        </div>

        <div className="flex items-center justify-end gap-2 border-t border-white/[0.08] bg-[#0B0D12] px-5 py-3.5">
          <StudioButton variant="secondary" onClick={onClose}>Close</StudioButton>
          <StudioButton variant="primary" disabled={launching || activeWf?.status === 'running'} onClick={handleStart}>
            <Sparkles className="h-3.5 w-3.5" /> {launching ? 'Preparing...' : 'Run AI Edit Pipeline'}
          </StudioButton>
        </div>
      </div>
    </div>
  );
};
