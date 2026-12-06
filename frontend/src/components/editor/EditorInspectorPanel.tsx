import React, { useEffect, useState } from 'react';
import {
  BookmarkPlus,
  Check,
  Crop,
  Loader2,
  Palette,
  RotateCcw,
  ShieldCheck,
  Sliders,
  Sparkles,
  Subtitles,
  Volume2,
  VolumeX,
  Wand2,
} from 'lucide-react';
import { ProjectRecord, TimelineClip, TimelineState } from '../../types';
import { api, formatDuration } from '../../api/client';
import { StatusPill, StudioButton } from '../ui/StudioUI';
import { PRO_TRANSITIONS } from '../../utils/previewEffects';
import { EditorAiAssistantPanel } from './EditorAiAssistantPanel';
import { TranscriptSegment } from './CanvasOverlayStage';

export type RightInspectorTab = 'clip' | 'captions' | 'mixer' | 'assistant';

interface EditorInspectorPanelProps {
  project: ProjectRecord;
  timeline: TimelineState;
  selectedClip: TimelineClip | null;
  playhead: number;
  playing: boolean;
  activeRightTab: RightInspectorTab;
  sourceVideoId?: string;
  subtitleSegments: TranscriptSegment[];
  onSetRightTab: (t: RightInspectorTab) => void;
  onUpdateSelectedClip: (patch: Partial<TimelineClip>) => void;
  onCommitTimeline: (nextTl: TimelineState) => void;
  onToggleTrackProp: (trackId: string, prop: 'muted' | 'locked') => void;
  onAddKeyframe: () => void;
  onSeekPlayheadFromSource: (sourceSec: number) => void;
  onTranscriptUpdated: (segs: TranscriptSegment[]) => void;
  onTimelineUpdated: (updatedProject: ProjectRecord) => void;
  onTriggerPreview: () => void;
  onNotify: (msg: string, type?: 'ok' | 'err') => void;
}

const CAPTION_CARDS = [
  { id: 'highlight', name: 'Highlight', preview: 'Cyan Word Focus', dot: 'bg-cyan-400' },
  { id: 'word_pop', name: 'Word Pop', preview: 'Kinetic Badge Pop', dot: 'bg-sky-400' },
  { id: 'punchy', name: 'Punchy Gold', preview: 'Bold Gold Captions', dot: 'bg-amber-400' },
  { id: 'fintalks_glow', name: 'Neon Lime', preview: 'Creator Signature Glow', dot: 'bg-[#C4E22D]' },
  { id: 'studio', name: 'Studio Clean', preview: 'Sleek Slate Card', dot: 'bg-indigo-400' },
  { id: 'minimal', name: 'Minimal', preview: 'Clean White Edge', dot: 'bg-white' },
];

export const EditorInspectorPanel: React.FC<EditorInspectorPanelProps> = ({
  project,
  timeline,
  selectedClip,
  playhead,
  playing,
  activeRightTab,
  sourceVideoId,
  subtitleSegments,
  onSetRightTab,
  onUpdateSelectedClip,
  onCommitTimeline,
  onToggleTrackProp,
  onAddKeyframe,
  onSeekPlayheadFromSource,
  onTranscriptUpdated,
  onTimelineUpdated,
  onTriggerPreview,
  onNotify,
}) => {
  const [clipSubTab, setClipSubTab] = useState<'transform' | 'color' | 'audio'>('transform');
  const [editingSegs, setEditingSegs] = useState<TranscriptSegment[]>(subtitleSegments);
  const [transcribing, setTranscribing] = useState(false);
  const [savingTranscript, setSavingTranscript] = useState(false);
  const [voicePresets, setVoicePresets] = useState<Record<string, any>>({});
  const [vuTick, setVuTick] = useState(0);

  useEffect(() => {
    setEditingSegs(subtitleSegments);
  }, [subtitleSegments]);

  useEffect(() => {
    api
      .studioVoicePresets()
      .then((r) => setVoicePresets(r.presets || {}))
      .catch(() => {});
  }, []);

  useEffect(() => {
    if (!playing || activeRightTab !== 'mixer') return;
    const id = window.setInterval(() => setVuTick((t) => (t + 1) % 100), 140);
    return () => window.clearInterval(id);
  }, [playing, activeRightTab]);

  const handleQuickTranscribe = async () => {
    if (!sourceVideoId) return onNotify('No source video linked to transcribe.', 'err');
    setTranscribing(true);
    try {
      const res = await api.transcribe(sourceVideoId, 'small', 'auto');
      const segs = res.segments || [];
      onTranscriptUpdated(segs);
      onNotify(`Transcribed ${segs.length} subtitle cue(s) cleanly!`);
    } catch (e: any) {
      onNotify(e.message || 'Transcription failed', 'err');
    } finally {
      setTranscribing(false);
    }
  };

  const handleSaveInlineTranscript = async () => {
    if (!sourceVideoId) return;
    setSavingTranscript(true);
    try {
      const clean = editingSegs.map((s, idx) => ({
        id: s.id ?? idx,
        start: s.start,
        end: s.end,
        text: s.text,
      }));
      const res = await api.updateTranscript(sourceVideoId, clean, project.id);
      onTranscriptUpdated(res.segments || editingSegs);
      onNotify('Saved edited subtitles & regenerated project ASS overlay!');
    } catch (e: any) {
      onNotify(e.message || 'Could not save subtitles', 'err');
    } finally {
      setSavingTranscript(false);
    }
  };

  const handleSaveSnapshot = async () => {
    try {
      const label = `Checkpoint ${new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}`;
      await api.studioCreateSnapshot(project.id, label, 'Saved from Timeline Editor');
      onNotify(`Saved timeline snapshot "${label}".`);
    } catch (e: any) {
      onNotify(e.message, 'err');
    }
  };

  const handleQuickQc = async () => {
    try {
      const r = await api.studioFinalQc(project.id, sourceVideoId);
      const q = r.qc_report;
      onNotify(
        q?.passed
          ? `QC Passed cleanly (${(q.issues || []).length} warnings)!`
          : `QC found ${(q?.issues || []).length} issue(s) — open AI Studio -> QC for 1-click fixes.`,
        q?.passed ? 'ok' : 'err'
      );
    } catch (e: any) {
      onNotify(e.message, 'err');
    }
  };

  return (
    <div className="studio-card flex h-full w-full shrink-0 flex-col overflow-hidden rounded-xl bg-[#0D1017] lg:w-80 xl:w-[356px]">
      {/* 4-Tab Right Dock Switcher */}
      <div className="grid grid-cols-4 gap-1 border-b border-white/[0.07] bg-[#080A0F] p-1.5 text-[10px] font-semibold">
        {(
          [
            { id: 'clip', label: 'Clip', icon: Sliders },
            { id: 'captions', label: 'Captions', icon: Subtitles },
            { id: 'mixer', label: 'Mixer', icon: Volume2 },
            { id: 'assistant', label: 'AI Assist', icon: Sparkles },
          ] as const
        ).map((t) => {
          const Icon = t.icon;
          const active = activeRightTab === t.id;
          return (
            <button
              key={t.id}
              onClick={() => onSetRightTab(t.id)}
              className={`flex items-center justify-center gap-1 rounded-lg py-1.5 transition ${
                active
                  ? t.id === 'assistant'
                    ? 'bg-gradient-to-r from-indigo-600 to-violet-600 text-white shadow'
                    : 'bg-blue-600 text-white shadow'
                  : 'text-slate-400 hover:bg-white/[0.04] hover:text-white'
              }`}
            >
              <Icon className="h-3 w-3" />
              <span>{t.label}</span>
            </button>
          );
        })}
      </div>

      {/* Scrollable Inspector Body */}
      <div className="flex-1 space-y-3 overflow-y-auto p-3 text-xs">
        {activeRightTab === 'assistant' && (
          <div className="space-y-3">
            <div className="grid grid-cols-2 gap-1.5">
              <StudioButton variant="secondary" size="xs" onClick={handleSaveSnapshot}>
                <BookmarkPlus className="h-3 w-3 text-indigo-400" /> Save Snapshot
              </StudioButton>
              <StudioButton variant="secondary" size="xs" onClick={handleQuickQc}>
                <ShieldCheck className="h-3 w-3 text-emerald-400" /> Quick QC Check
              </StudioButton>
            </div>
            <EditorAiAssistantPanel
              project={project}
              timeline={timeline}
              selectedClip={selectedClip}
              playhead={playhead}
              onTimelineUpdated={onTimelineUpdated}
              onTriggerPreview={onTriggerPreview}
              onNotify={onNotify}
            />
          </div>
        )}

        {activeRightTab === 'captions' && (
          <div className="space-y-3">
            <div className="space-y-1.5">
              <div className="flex items-center justify-between">
                <span className="text-[10px] font-bold uppercase tracking-wider text-slate-400">Live Subtitle Style</span>
                <StatusPill tone="ai">{timeline.subtitle_style || 'highlight'}</StatusPill>
              </div>
              <div className="grid grid-cols-2 gap-1.5">
                {CAPTION_CARDS.map((card) => {
                  const active = (timeline.subtitle_style || 'highlight') === card.id;
                  return (
                    <button
                      key={card.id}
                      onClick={() => onCommitTimeline({ ...timeline, subtitle_style: card.id })}
                      className={`rounded-lg border p-2 text-left transition ${
                        active ? 'border-blue-500 bg-blue-600/20' : 'border-white/[0.07] bg-[#141923] hover:border-white/20'
                      }`}
                    >
                      <div className="flex items-center gap-1.5 text-[11px] font-semibold text-white">
                        <span className={`h-2 w-2 rounded-full ${card.dot}`} />
                        {card.name}
                      </div>
                      <div className="mt-0.5 text-[9px] text-slate-400">{card.preview}</div>
                    </button>
                  );
                })}
              </div>
            </div>

            <div className="space-y-2 border-t border-white/[0.07] pt-2.5">
              <div className="flex items-center justify-between">
                <span className="text-[10px] font-bold uppercase tracking-wider text-slate-400">
                  Transcript Lines ({editingSegs.length})
                </span>
                <div className="flex gap-1">
                  <StudioButton variant="secondary" size="xs" disabled={transcribing} onClick={handleQuickTranscribe}>
                    {transcribing ? <Loader2 className="h-3 w-3 animate-spin" /> : <Wand2 className="h-3 w-3 text-indigo-400" />}
                    {editingSegs.length ? 'Re-Sync' : 'Transcribe'}
                  </StudioButton>
                  {editingSegs.length > 0 && (
                    <StudioButton variant="success" size="xs" disabled={savingTranscript} onClick={handleSaveInlineTranscript}>
                      <Check className="h-3 w-3" /> Save
                    </StudioButton>
                  )}
                </div>
              </div>

              {editingSegs.length === 0 ? (
                <div className="rounded-xl border border-dashed border-white/10 p-5 text-center text-[11px] text-slate-500">
                  No captions generated yet. Click <strong>Transcribe</strong> above to unlock live word-pop subtitles &amp; click-to-seek editing.
                </div>
              ) : (
                <div className="space-y-1.5">
                  {editingSegs.map((seg, idx) => (
                    <div key={seg.id ?? idx} className="studio-well space-y-1 rounded-lg p-2">
                      <button
                        onClick={() => onSeekPlayheadFromSource(seg.start)}
                        className="rounded bg-blue-500/15 px-1.5 py-0.5 font-mono text-[9px] font-semibold text-blue-300 hover:bg-blue-500/30"
                        title="Jump playhead to this spoken cue"
                      >
                        {formatDuration(seg.start)} → {formatDuration(seg.end)}
                      </button>
                      <input
                        value={seg.text}
                        onChange={(e) =>
                          setEditingSegs((prev) => prev.map((x, i) => (i === idx ? { ...x, text: e.target.value } : x)))
                        }
                        className="studio-input w-full rounded px-2 py-1 text-[11px]"
                      />
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>
        )}

        {activeRightTab === 'mixer' && (
          <div className="space-y-3">
            {/* Master VU Visualizer */}
            <div className="studio-well space-y-1.5 rounded-xl p-2.5">
              <div className="flex items-center justify-between text-[10px]">
                <span className="font-bold uppercase tracking-wider text-slate-400">Master Stereo Bus</span>
                <span className="font-mono text-emerald-300">{timeline.normalize_audio ? '-14 LUFS Target' : 'Raw Gain'}</span>
              </div>
              {(['L', 'R'] as const).map((ch, ci) => {
                const level = playing ? 48 + ((vuTick * (ci === 0 ? 17 : 23) + ci * 19) % 42) : 6;
                return (
                  <div key={ch} className="flex items-center gap-2 text-[9px] font-mono text-slate-400">
                    <span>{ch}</span>
                    <div className="h-2 flex-1 overflow-hidden rounded-full bg-black">
                      <div
                        className="h-full rounded-full bg-gradient-to-r from-emerald-500 via-amber-400 to-rose-500 transition-all duration-100"
                        style={{ width: `${level}%` }}
                      />
                    </div>
                  </div>
                );
              })}
              <div className="grid grid-cols-2 gap-2 pt-1 text-[11px]">
                <label className="flex items-center gap-1.5 text-slate-300">
                  <input
                    type="checkbox"
                    checked={timeline.noise_reduction}
                    onChange={(e) => onCommitTimeline({ ...timeline, noise_reduction: e.target.checked })}
                  />
                  Noise Clean
                </label>
                <label className="flex items-center gap-1.5 text-slate-300">
                  <input
                    type="checkbox"
                    checked={timeline.normalize_audio}
                    onChange={(e) => onCommitTimeline({ ...timeline, normalize_audio: e.target.checked })}
                  />
                  -14 LUFS Norm
                </label>
              </div>
            </div>

            {/* Per-Track Mixer Channels */}
            <div className="space-y-1.5">
              <div className="text-[10px] font-bold uppercase tracking-wider text-slate-400">Track Faders</div>
              {timeline.tracks.map((tr) => {
                const trClips = timeline.clips.filter((c) => c.track_id === tr.id);
                const avgVol = trClips.length ? trClips[0].volume : 1;
                return (
                  <div key={tr.id} className="studio-well flex items-center justify-between gap-2 rounded-lg p-2 text-[11px]">
                    <div className="min-w-0 flex-1">
                      <div className="truncate font-semibold text-white">{tr.name}</div>
                      <div className="text-[9px] text-slate-500">{trClips.length} clip(s)</div>
                    </div>
                    <input
                      type="range"
                      min={0}
                      max={2}
                      step={0.05}
                      value={avgVol}
                      disabled={trClips.length === 0}
                      onChange={(e) => {
                        const v = Number(e.target.value);
                        onCommitTimeline({
                          ...timeline,
                          clips: timeline.clips.map((c) => (c.track_id === tr.id ? { ...c, volume: v } : c)),
                        });
                      }}
                      className="w-20"
                    />
                    <span className="w-9 text-right font-mono text-[10px] text-slate-300">{Math.round(avgVol * 100)}%</span>
                    <button
                      onClick={() => onToggleTrackProp(tr.id, 'muted')}
                      className={`rounded p-1 ${tr.muted ? 'bg-rose-500/20 text-rose-300' : 'text-slate-400 hover:text-white'}`}
                    >
                      {tr.muted ? <VolumeX className="h-3.5 w-3.5" /> : <Volume2 className="h-3.5 w-3.5" />}
                    </button>
                  </div>
                );
              })}
            </div>

            {/* Voice Studio Mastering Presets */}
            {Object.keys(voicePresets).length > 0 && (
              <div className="space-y-1.5 border-t border-white/[0.07] pt-2.5">
                <div className="text-[10px] font-bold uppercase tracking-wider text-slate-400">AI Voice Studio Presets</div>
                <div className="grid grid-cols-2 gap-1.5">
                  {Object.entries(voicePresets).map(([key, val]: [string, any]) => (
                    <button
                      key={key}
                      onClick={async () => {
                        try {
                          await api.studioVoiceApply(project.id, val);
                          const fresh = await api.getProject(project.id);
                          onTimelineUpdated(fresh.project || fresh);
                          onNotify(`Applied "${key.replace('_', ' ')}" Voice Studio mastering!`);
                        } catch (e: any) {
                          onNotify(e.message, 'err');
                        }
                      }}
                      className="rounded-lg border border-white/[0.08] bg-[#141923] px-2 py-1.5 text-left text-[10px] font-medium capitalize text-slate-200 hover:border-indigo-500/40 hover:text-white"
                    >
                      {key.replace(/_/g, ' ')}
                    </button>
                  ))}
                </div>
              </div>
            )}
          </div>
        )}

        {activeRightTab === 'clip' && (
          <>
            {!selectedClip ? (
              <div className="rounded-xl border border-dashed border-white/10 p-6 text-center text-[11px] text-slate-500">
                Select any clip on the timeline or drag an overlay inside the video canvas to customize properties.
              </div>
            ) : (
              <div className="space-y-3">
                <div className="flex items-center justify-between gap-2 rounded-lg border border-indigo-500/25 bg-indigo-500/10 px-2.5 py-2">
                  <div className="min-w-0">
                    <div className="truncate text-xs font-bold text-indigo-200">{selectedClip.label}</div>
                    <div className="text-[10px] uppercase text-indigo-300/70">{selectedClip.clip_type} • Track {selectedClip.track_id}</div>
                  </div>
                  <button
                    onClick={() =>
                      onUpdateSelectedClip({
                        lut_preset: 'none',
                        zoom_effect: 'none',
                        transition_in: 'none',
                        transition_duration: 0,
                        color: { brightness: 0, contrast: 1, saturation: 1, gamma: 1, blur: 0, glow: 0 },
                      })
                    }
                    className="rounded-md border border-white/10 bg-[#141923] px-2 py-1 text-[10px] text-slate-300 hover:text-white"
                    title="Reset Effects & Color"
                  >
                    <RotateCcw className="inline h-3 w-3" />
                  </button>
                </div>

                {/* Categorized Clip Sub-tabs */}
                <div className="studio-well grid grid-cols-3 gap-1 rounded-lg p-1 text-[10px] font-semibold">
                  {(
                    [
                      { id: 'transform', label: 'Transform' },
                      { id: 'color', label: 'Color & FX' },
                      { id: 'audio', label: 'Motion/Audio' },
                    ] as const
                  ).map((st) => (
                    <button
                      key={st.id}
                      onClick={() => setClipSubTab(st.id)}
                      className={`rounded-md py-1 transition ${
                        clipSubTab === st.id ? 'bg-[#1D2535] text-white' : 'text-slate-400 hover:text-white'
                      }`}
                    >
                      {st.label}
                    </button>
                  ))}
                </div>

                {clipSubTab === 'transform' && (
                  <div className="space-y-2.5">
                    {selectedClip.clip_type === 'text' && (
                      <label className="block space-y-1 rounded-xl border border-amber-400/25 bg-amber-500/10 p-2.5">
                        <span className="text-[11px] font-semibold text-amber-200">Headline Overlay Text</span>
                        <input
                          value={selectedClip.text_overlay?.text ?? selectedClip.label}
                          onChange={(e) =>
                            onUpdateSelectedClip({
                              label: e.target.value,
                              text_overlay: { ...(selectedClip.text_overlay || {}), text: e.target.value },
                            })
                          }
                          className="studio-input w-full rounded-lg px-2.5 py-1.5 text-xs"
                        />
                      </label>
                    )}

                    <div className="grid grid-cols-2 gap-2">
                      <label className="space-y-1">
                        <span className="text-[10px] text-slate-400">Source In (s)</span>
                        <input
                          type="number"
                          step="0.1"
                          min={0}
                          value={selectedClip.source_start}
                          onChange={(e) => onUpdateSelectedClip({ source_start: Number(e.target.value) })}
                          className="studio-input w-full rounded-lg px-2 py-1 font-mono text-xs"
                        />
                      </label>
                      <label className="space-y-1">
                        <span className="text-[10px] text-slate-400">Source Out (s)</span>
                        <input
                          type="number"
                          step="0.1"
                          min={0.2}
                          value={selectedClip.source_end}
                          onChange={(e) => onUpdateSelectedClip({ source_end: Number(e.target.value) })}
                          className="studio-input w-full rounded-lg px-2 py-1 font-mono text-xs"
                        />
                      </label>
                    </div>

                    <div className="studio-well space-y-1.5 rounded-xl p-2.5">
                      <div className="flex items-center justify-between text-[11px]">
                        <span className="text-slate-300">Clip Speed</span>
                        <span className="font-mono font-bold text-indigo-300">{selectedClip.speed}x</span>
                      </div>
                      <input
                        type="range"
                        min={0.25}
                        max={3}
                        step={0.05}
                        value={selectedClip.speed}
                        onChange={(e) => onUpdateSelectedClip({ speed: Number(e.target.value) })}
                        className="w-full"
                      />
                      <div className="grid grid-cols-5 gap-1 pt-0.5">
                        {[0.5, 1, 1.25, 1.5, 2].map((sp) => (
                          <button
                            key={sp}
                            onClick={() => onUpdateSelectedClip({ speed: sp })}
                            className={`rounded py-0.5 font-mono text-[10px] ${
                              selectedClip.speed === sp ? 'bg-blue-600 text-white' : 'bg-[#141923] text-slate-400 hover:text-white'
                            }`}
                          >
                            {sp}x
                          </button>
                        ))}
                      </div>
                    </div>

                    {selectedClip.overlay_style && (
                      <div className="studio-well space-y-2 rounded-xl border border-indigo-500/25 p-2.5 text-[11px]">
                        <div className="font-semibold text-indigo-200">
                          Canvas Position &amp; Scale ({selectedClip.overlay_style.pip_layout || 'pip'})
                        </div>
                        <div className="grid grid-cols-2 gap-2">
                          <label className="text-slate-300">
                            Opacity ({Math.round((selectedClip.overlay_style.opacity ?? 1) * 100)}%)
                            <input
                              type="range"
                              min={0.1}
                              max={1}
                              step={0.05}
                              value={selectedClip.overlay_style.opacity ?? 1}
                              onChange={(e) =>
                                onUpdateSelectedClip({
                                  overlay_style: { ...selectedClip.overlay_style, opacity: Number(e.target.value) },
                                })
                              }
                              className="w-full"
                            />
                          </label>
                          <label className="text-slate-300">
                            Scale ({Math.round((selectedClip.overlay_style.scale ?? 0.28) * 100)}%)
                            <input
                              type="range"
                              min={0.1}
                              max={1}
                              step={0.02}
                              value={selectedClip.overlay_style.scale ?? 0.28}
                              onChange={(e) =>
                                onUpdateSelectedClip({
                                  overlay_style: { ...selectedClip.overlay_style, scale: Number(e.target.value) },
                                })
                              }
                              className="w-full"
                            />
                          </label>
                          <label className="text-slate-300">
                            Pos X ({Math.round((selectedClip.overlay_style.x ?? 0.7) * 100)}%)
                            <input
                              type="range"
                              min={0}
                              max={0.85}
                              step={0.02}
                              value={selectedClip.overlay_style.x ?? 0.7}
                              onChange={(e) =>
                                onUpdateSelectedClip({
                                  overlay_style: { ...selectedClip.overlay_style, x: Number(e.target.value) },
                                })
                              }
                              className="w-full"
                            />
                          </label>
                          <label className="text-slate-300">
                            Pos Y ({Math.round((selectedClip.overlay_style.y ?? 0.1) * 100)}%)
                            <input
                              type="range"
                              min={0}
                              max={0.85}
                              step={0.02}
                              value={selectedClip.overlay_style.y ?? 0.1}
                              onChange={(e) =>
                                onUpdateSelectedClip({
                                  overlay_style: { ...selectedClip.overlay_style, y: Number(e.target.value) },
                                })
                              }
                              className="w-full"
                            />
                          </label>
                        </div>
                      </div>
                    )}

                    <div className="studio-well space-y-1.5 rounded-xl p-2.5">
                      <div className="flex items-center justify-between text-[11px]">
                        <span className="flex items-center gap-1 text-slate-300">
                          <Crop className="h-3 w-3 text-blue-400" /> Crop Frame (px)
                        </span>
                        <button
                          onClick={() => onUpdateSelectedClip({ crop: selectedClip.crop ? null : { x: 120, y: 0, w: 1080, h: 1080 } })}
                          className="text-[10px] font-semibold text-indigo-300 hover:underline"
                        >
                          {selectedClip.crop ? 'Reset' : 'Enable Crop'}
                        </button>
                      </div>
                      {selectedClip.crop && (
                        <div className="grid grid-cols-4 gap-1 text-[10px]">
                          {(['x', 'y', 'w', 'h'] as const).map((k) => (
                            <input
                              key={k}
                              type="number"
                              value={selectedClip.crop?.[k] ?? 0}
                              onChange={(e) =>
                                onUpdateSelectedClip({
                                  crop: {
                                    x: selectedClip.crop?.x ?? 0,
                                    y: selectedClip.crop?.y ?? 0,
                                    w: selectedClip.crop?.w ?? 1080,
                                    h: selectedClip.crop?.h ?? 1080,
                                    [k]: Number(e.target.value),
                                  },
                                })
                              }
                              className="studio-input rounded px-1.5 py-0.5 font-mono"
                              title={k.toUpperCase()}
                            />
                          ))}
                        </div>
                      )}
                    </div>
                  </div>
                )}

                {clipSubTab === 'color' && (
                  <div className="space-y-2.5">
                    <label className="block space-y-1">
                      <span className="flex items-center gap-1 text-[10px] text-slate-400">
                        <Palette className="h-3 w-3 text-indigo-400" /> Color LUT Preset
                      </span>
                      <select
                        value={selectedClip.lut_preset}
                        onChange={(e) => onUpdateSelectedClip({ lut_preset: e.target.value as any })}
                        className="studio-input w-full rounded-lg px-2.5 py-1.5 text-xs"
                      >
                        <option value="none">None (Natural)</option>
                        <option value="cinematic_warm">Cinematic Warm</option>
                        <option value="teal_orange">Teal &amp; Orange</option>
                        <option value="vibrant_creator">Vibrant Creator</option>
                        <option value="bw_dramatic">B&amp;W Dramatic</option>
                      </select>
                    </label>

                    <div className="grid grid-cols-2 gap-2 text-[11px]">
                      {[
                        { key: 'brightness', label: 'Exposure', min: -0.3, max: 0.3, step: 0.02, def: 0 },
                        { key: 'contrast', label: 'Contrast', min: 0.5, max: 1.8, step: 0.05, def: 1 },
                        { key: 'saturation', label: 'Saturation', min: 0, max: 2, step: 0.05, def: 1 },
                        { key: 'sharpen', label: 'Sharpen', min: 0, max: 1.4, step: 0.05, def: 0 },
                        { key: 'vignette', label: 'Vignette', min: 0, max: 1, step: 0.05, def: 0 },
                        { key: 'blur', label: 'Blur', min: 0, max: 8, step: 0.5, def: 0 },
                        { key: 'grain', label: 'Film Grain', min: 0, max: 16, step: 1, def: 0 },
                        { key: 'shake', label: 'Cam Shake', min: 0, max: 1, step: 0.05, def: 0 },
                      ].map((sl) => {
                        const val = Number((selectedClip.color as any)?.[sl.key] ?? sl.def);
                        return (
                          <label key={sl.key} className="studio-well space-y-0.5 rounded-lg p-2">
                            <div className="flex justify-between text-[10px]">
                              <span className="text-slate-400">{sl.label}</span>
                              <span className="font-mono text-slate-200">{sl.key === 'grain' ? val.toFixed(0) : val.toFixed(2)}</span>
                            </div>
                            <input
                              type="range"
                              min={sl.min}
                              max={sl.max}
                              step={sl.step}
                              value={val}
                              onChange={(e) =>
                                onUpdateSelectedClip({ color: { ...selectedClip.color, [sl.key]: Number(e.target.value) } })
                              }
                              className="w-full"
                            />
                          </label>
                        );
                      })}
                    </div>
                  </div>
                )}

                {clipSubTab === 'audio' && (
                  <div className="space-y-2.5">
                    <div className="grid grid-cols-2 gap-2">
                      <label className="space-y-1">
                        <span className="text-[10px] text-slate-400">Transition In</span>
                        <select
                          value={selectedClip.transition_in}
                          onChange={(e) =>
                            onUpdateSelectedClip({
                              transition_in: e.target.value as any,
                              transition_duration: e.target.value === 'none' ? 0 : 0.35,
                            })
                          }
                          className="studio-input w-full rounded-lg px-2 py-1 text-xs"
                        >
                          {PRO_TRANSITIONS.map((tr) => (
                            <option key={tr.id} value={tr.id}>
                              {tr.name}
                            </option>
                          ))}
                        </select>
                      </label>
                      <label className="space-y-1">
                        <span className="text-[10px] text-slate-400">Zoom Motion</span>
                        <select
                          value={selectedClip.zoom_effect}
                          onChange={(e) => onUpdateSelectedClip({ zoom_effect: e.target.value as any })}
                          className="studio-input w-full rounded-lg px-2 py-1 text-xs"
                        >
                          <option value="none">None</option>
                          <option value="subtle">Subtle Push</option>
                          <option value="punch_in">Punch In</option>
                          <option value="zoom_out">Zoom Out</option>
                          <option value="slow_push">Slow Cinema Push</option>
                        </select>
                      </label>
                    </div>

                    <label className="studio-well block space-y-1 rounded-xl p-2.5 text-[11px]">
                      <div className="flex justify-between">
                        <span className="text-slate-300">Clip Volume</span>
                        <span className="font-mono text-emerald-300">{Math.round(selectedClip.volume * 100)}%</span>
                      </div>
                      <input
                        type="range"
                        min={0}
                        max={2}
                        step={0.05}
                        value={selectedClip.volume}
                        onChange={(e) => onUpdateSelectedClip({ volume: Number(e.target.value) })}
                        className="w-full"
                      />
                    </label>

                    <div className="studio-well space-y-2 rounded-xl p-2.5">
                      <div className="text-[10px] font-bold uppercase tracking-wider text-emerald-300">Audio Fades &amp; Pan</div>
                      <div className="grid grid-cols-3 gap-2 text-[10px]">
                        <label className="text-slate-300">
                          Fade In (s)
                          <input
                            type="number"
                            step={0.05}
                            min={0}
                            max={4}
                            value={selectedClip.audio_fx?.fade_in ?? 0.05}
                            onChange={(e) =>
                              onUpdateSelectedClip({
                                audio_fx: { ...(selectedClip.audio_fx || {}), fade_in: Number(e.target.value) },
                              })
                            }
                            className="studio-input mt-0.5 w-full rounded px-1.5 py-0.5 font-mono"
                          />
                        </label>
                        <label className="text-slate-300">
                          Fade Out (s)
                          <input
                            type="number"
                            step={0.05}
                            min={0}
                            max={4}
                            value={selectedClip.audio_fx?.fade_out ?? 0.15}
                            onChange={(e) =>
                              onUpdateSelectedClip({
                                audio_fx: { ...(selectedClip.audio_fx || {}), fade_out: Number(e.target.value) },
                              })
                            }
                            className="studio-input mt-0.5 w-full rounded px-1.5 py-0.5 font-mono"
                          />
                        </label>
                        <label className="text-slate-300">
                          Pan (-1..1)
                          <input
                            type="number"
                            step={0.1}
                            min={-1}
                            max={1}
                            value={selectedClip.audio_fx?.pan ?? 0}
                            onChange={(e) =>
                              onUpdateSelectedClip({
                                audio_fx: { ...(selectedClip.audio_fx || {}), pan: Number(e.target.value) },
                              })
                            }
                            className="studio-input mt-0.5 w-full rounded px-1.5 py-0.5 font-mono"
                          />
                        </label>
                      </div>
                    </div>

                    <div className="studio-well space-y-1.5 rounded-xl p-2.5">
                      <div className="flex items-center justify-between text-[11px]">
                        <span className="text-slate-300">Keyframes ({selectedClip.keyframes?.length || 0})</span>
                        <StudioButton variant="secondary" size="xs" onClick={onAddKeyframe}>
                          + Keyframe @ {playhead.toFixed(1)}s
                        </StudioButton>
                      </div>
                      {(selectedClip.keyframes || []).map((kf, idx) => (
                        <div key={idx} className="flex items-center justify-between rounded-md bg-[#0B0E15] px-2 py-1 font-mono text-[10px] text-slate-300">
                          <span>@{kf.time}s • {kf.property}={kf.value}</span>
                          <button
                            onClick={() =>
                              onUpdateSelectedClip({
                                keyframes: selectedClip.keyframes.filter((_, i) => i !== idx),
                              })
                            }
                            className="text-rose-400 hover:text-rose-300"
                          >
                            ×
                          </button>
                        </div>
                      ))}
                    </div>
                  </div>
                )}
              </div>
            )}
          </>
        )}
      </div>
    </div>
  );
};
