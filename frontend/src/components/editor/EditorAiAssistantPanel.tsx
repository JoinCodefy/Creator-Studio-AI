import React, { useState } from 'react';
import { Check, Eye, Loader2, Send, Sparkles, X } from 'lucide-react';
import { ProjectRecord, TimelineClip, TimelineState } from '../../types';
import { api } from '../../api/client';
import { StudioButton } from '../ui/StudioUI';

interface EditorAiAssistantPanelProps {
  project: ProjectRecord;
  timeline: TimelineState;
  selectedClip: TimelineClip | null;
  playhead: number;
  onTimelineUpdated: (updatedProject: ProjectRecord) => void;
  onTriggerPreview: () => void;
  onNotify: (msg: string, type?: 'ok' | 'err') => void;
}

interface ProposedEditPlan {
  kind: 'speech_cuts' | 'creative_profile' | 'broll_plan' | 'local_clip_edit';
  title: string;
  affectedRange: string;
  assetsToUse: string[];
  effectsToApply: string[];
  explanation: string;
  payload: any;
}

const QUICK_PROMPTS = [
  'Make this section more cinematic',
  'Add relevant B-roll here',
  'Remove unnecessary pauses',
  'Make captions dynamic',
  'Add subtle zoom effects',
  'Improve audio quality',
  'Make this video look more professional',
];

export const EditorAiAssistantPanel: React.FC<EditorAiAssistantPanelProps> = ({
  project,
  timeline,
  selectedClip,
  playhead,
  onTimelineUpdated,
  onTriggerPreview,
  onNotify,
}) => {
  const [instruction, setInstruction] = useState('');
  const [analyzing, setAnalyzing] = useState(false);
  const [applying, setApplying] = useState(false);
  const [proposal, setProposal] = useState<ProposedEditPlan | null>(null);

  const rangeStart = selectedClip ? selectedClip.timeline_start : Math.max(0, playhead);
  const rangeEnd = selectedClip
    ? selectedClip.timeline_start + (selectedClip.source_end - selectedClip.source_start)
    : Math.max(rangeStart + 4, rangeStart + 8);

  const handleAnalyzeInstruction = async (promptText?: string) => {
    const q = (promptText ?? instruction).trim();
    if (!q) return onNotify('Describe what you want AI Assistant to change.', 'err');
    if (promptText) setInstruction(promptText);
    setAnalyzing(true);
    setProposal(null);
    const low = q.toLowerCase();
    const vidId = project.source_video_id || timeline.clips.find((c) => c.video_id)?.video_id || '';

    try {
      // 1. Silence / pause / filler cleanup -> SpeechEditorService
      if (low.includes('pause') || low.includes('silence') || low.includes('filler')) {
        if (!vidId) throw new Error('Assign or import a source video before analyzing pauses.');
        const res = await api.studioAnalyzeSpeech({
          project_id: project.id,
          video_id: vidId,
          min_pause_sec: 0.7,
          remove_fillers: true,
          remove_repetitions: true,
        });
        const cuts = res.cuts || [];
        setProposal({
          kind: 'speech_cuts',
          title: `Tighten Dialogue (${cuts.length} cut cues found)`,
          affectedRange: selectedClip ? `${rangeStart.toFixed(1)}s – ${rangeEnd.toFixed(1)}s (Project Dialogue)` : 'Full Dialogue Track',
          assetsToUse: ['Word-level ASR Transcript'],
          effectsToApply: ['Non-destructive pause removal', 'Jump-cut punch-in smoothing'],
          explanation: cuts.length
            ? `Detected ${cuts.length} long pauses or filler tokens totaling ~${cuts.reduce((s: number, c: any) => s + (c.duration || 0), 0).toFixed(1)}s.`
            : 'Dialogue is already tight; minimal dead-air cuts detected.',
          payload: { cuts },
        });
        return;
      }

      // 2. B-roll / custom assets -> MediaDirectorEngine
      if (low.includes('b-roll') || low.includes('broll') || low.includes('overlay')) {
        if (!vidId) throw new Error('Source video required for context-aware B-roll placement.');
        const startRes = await api.directorStartPlan({
          project_id: project.id,
          video_id: vidId,
          controls: {
            mode: 'ai_assisted',
            max_overlay_count: 4,
          },
        });
        let plan = null;
        const deadline = Date.now() + 20000;
        while (Date.now() < deadline) {
          const j = await api.getJob(startRes.job.id);
          if (j.job.status === 'completed') {
            const pRes = await api.directorGetPlan(project.id);
            plan = pRes.plan;
            break;
          }
          if (j.job.status === 'failed' || j.job.status === 'cancelled') {
            throw new Error(j.job.error_text || 'B-roll analysis failed');
          }
          await new Promise((r) => setTimeout(r, 450));
        }
        const placements = plan?.placements || [];
        setProposal({
          kind: 'broll_plan',
          title: `Smart B-Roll Placement (${placements.length} suggestions)`,
          affectedRange: `${rangeStart.toFixed(1)}s – ${rangeEnd.toFixed(1)}s`,
          assetsToUse: placements.slice(0, 4).map((p: any) => p.asset_name || 'B-Roll Asset'),
          effectsToApply: ['Face-safe PIP / B-Roll framing', 'Fade in/out ducking'],
          explanation: placements.length
            ? `Found ${placements.length} context-matched placement slot(s) synced to spoken topics.`
            : 'No custom B-roll uploaded yet — upload assets in Left Bin -> B-Roll or AI Studio -> Media Director first.',
          payload: { plan },
        });
        return;
      }

      // 3. Direct targeted clip adjustments (zoom / cinematic LUT / audio / captions)
      if (
        selectedClip &&
        (low.includes('zoom') || low.includes('cinematic') || low.includes('caption') || low.includes('audio'))
      ) {
        const effects: string[] = [];
        const patch: Partial<TimelineClip> = {};
        if (low.includes('zoom')) {
          patch.zoom_effect = 'slow_push';
          effects.push('Kinetic Slow Push Zoom');
        }
        if (low.includes('cinematic') || low.includes('professional')) {
          patch.lut_preset = 'cinematic_warm';
          patch.color = { ...(selectedClip.color || { brightness: 0, contrast: 1, saturation: 1, gamma: 1, blur: 0, glow: 0 }), contrast: 1.08, saturation: 1.12, vignette: 0.28, sharpen: 0.35 };
          effects.push('Cinematic Warm LUT + Contrast & Subtle Vignette');
        }
        if (low.includes('audio')) {
          effects.push('Noise Reduction + -14 LUFS Normalization');
        }
        if (low.includes('caption')) {
          effects.push('Dynamic Highlight Captions Enabled');
        }
        setProposal({
          kind: 'local_clip_edit',
          title: `Targeted Edit on "${selectedClip.label}"`,
          affectedRange: `${rangeStart.toFixed(1)}s – ${rangeEnd.toFixed(1)}s`,
          assetsToUse: [selectedClip.label],
          effectsToApply: effects.length ? effects : ['Professional Color & Zoom Pass'],
          explanation: `Tailored non-destructive update specifically to your selected element (${selectedClip.clip_type}) without altering unrelated timeline segments.`,
          payload: {
            patch,
            enableAudioPolish: low.includes('audio'),
            dynamicCaptions: low.includes('caption'),
          },
        });
        return;
      }

      // 4. Full Creative Director Blueprint for holistic project instructions
      if (!vidId) throw new Error('Select or import a source video to run AI Creative Director.');
      const runRes = await api.studioRunCreativeDirector({
        project_id: project.id,
        video_id: vidId,
        prompt: q,
        auto_apply: false,
      });
      let blueprint = null;
      const deadline = Date.now() + 25000;
      while (Date.now() < deadline) {
        const j = await api.getJob(runRes.job.id);
        if (j.job.status === 'completed') {
          const cd = await api.studioGetCreativeDirector(project.id);
          blueprint = cd.creative_direction;
          break;
        }
        if (j.job.status === 'failed' || j.job.status === 'cancelled') {
          throw new Error(j.job.error_text || 'AI Assistant analysis failed');
        }
        await new Promise((r) => setTimeout(r, 500));
      }
      const prof = blueprint?.profile || {};
      setProposal({
        kind: 'creative_profile',
        title: `Creative Blueprint: ${prof.content_category || 'Creator Edit'}`,
        affectedRange: `Full Timeline (${timeline.clips.length} clips)`,
        assetsToUse: ['Motion Graphics Suggestions', 'Audio Polish Chain', 'LUT & Framing Profile'],
        effectsToApply: [
          prof.enable_zoom_effects ? 'Dynamic Zoom Rhythm' : '',
          prof.enable_voice_polish ? 'Voice Clarity & -14 LUFS' : '',
          prof.color_intent ? `Color: ${prof.color_intent}` : '',
          prof.caption_style ? `Captions: ${prof.caption_style}` : '',
        ].filter(Boolean),
        explanation: blueprint?.ai_reasoning || prof.tone || 'Generated complete editable creative blueprint ready to apply.',
        payload: { blueprint },
      });
    } catch (e: any) {
      onNotify(e.message || 'AI Assistant could not analyze instruction.', 'err');
    } finally {
      setAnalyzing(false);
    }
  };

  const handleApplyProposal = async () => {
    if (!proposal) return;
    setApplying(true);
    try {
      if (proposal.kind === 'speech_cuts') {
        const cutIds = (proposal.payload.cuts || []).map((c: any) => c.id);
        if (cutIds.length === 0) {
          onNotify('No pause cuts needed.');
          setProposal(null);
          return;
        }
        await api.studioApplySpeech({
          project_id: project.id,
          cuts: proposal.payload.cuts,
          approved_cut_ids: cutIds,
          add_jump_cut_zoom: true,
        });
        const fresh = await api.getProject(project.id);
        onTimelineUpdated(fresh.project || fresh);
        onNotify(`Applied ${cutIds.length} speech pause cuts cleanly!`);
      } else if (proposal.kind === 'broll_plan') {
        const plan = proposal.payload.plan;
        if (!plan?.id || !(plan.placements || []).length) {
          onNotify('No placements in B-roll plan yet — add B-roll in Left Bin first.', 'err');
          return;
        }
        await api.directorApproveAll(plan.id, true);
        await api.directorApplyPlan(plan.id, { project_id: project.id, apply_approved_only: true });
        const fresh = await api.getProject(project.id);
        onTimelineUpdated(fresh.project || fresh);
        onNotify(`Applied ${plan.placements.length} Smart B-roll placement(s) to timeline.`);
      } else if (proposal.kind === 'local_clip_edit' && selectedClip) {
        const nextClips = timeline.clips.map((c) =>
          c.id === selectedClip.id ? { ...c, ...proposal.payload.patch } : c
        );
        const nextTl: TimelineState = {
          ...timeline,
          clips: nextClips,
          noise_reduction: proposal.payload.enableAudioPolish ? true : timeline.noise_reduction,
          normalize_audio: proposal.payload.enableAudioPolish ? true : timeline.normalize_audio,
          subtitle_style: proposal.payload.dynamicCaptions ? 'highlight' : timeline.subtitle_style,
        };
        const updated = await api.updateTimeline(project.id, nextTl);
        onTimelineUpdated(updated);
        onNotify(`Applied AI Assistant changes to "${selectedClip.label}".`);
      } else if (proposal.kind === 'creative_profile' && proposal.payload.blueprint) {
        const bp = proposal.payload.blueprint;
        await api.studioApplyCreativeProfile(project.id, bp.profile, bp.suggested_graphics || []);
        const fresh = await api.getProject(project.id);
        onTimelineUpdated(fresh.project || fresh);
        onNotify('Applied AI Creative Blueprint to timeline (Undo available).');
      }
      setProposal(null);
    } catch (e: any) {
      onNotify(e.message, 'err');
    } finally {
      setApplying(false);
    }
  };

  return (
    <div className="space-y-3 text-xs">
      <div className="flex items-center gap-1.5 text-sm font-semibold text-white">
        <Sparkles className="h-4 w-4 text-blue-400" /> AI Editing Assistant
      </div>
      <p className="text-[11px] leading-relaxed text-slate-400">
        Context: <span className="text-slate-200">{selectedClip ? `Selected "${selectedClip.label}" (${rangeStart.toFixed(1)}s–${rangeEnd.toFixed(1)}s)` : `Playhead @ ${playhead.toFixed(1)}s`}</span>
      </p>

      <div className="space-y-2">
        <textarea
          rows={3}
          value={instruction}
          onChange={(e) => setInstruction(e.target.value)}
          placeholder='e.g. "Make this section more cinematic" or "Remove unnecessary pauses"'
          className="studio-input w-full rounded-lg p-2.5 text-xs"
        />
        <StudioButton
          variant="primary"
          className="w-full"
          disabled={analyzing}
          onClick={() => handleAnalyzeInstruction()}
        >
          {analyzing ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Send className="h-3.5 w-3.5" />}
          {analyzing ? 'Analyzing Timeline...' : 'Propose AI Changes'}
        </StudioButton>
      </div>

      <div className="space-y-1">
        <div className="text-[10px] font-semibold uppercase tracking-wider text-slate-500">Quick Instructions</div>
        <div className="flex flex-wrap gap-1.5">
          {QUICK_PROMPTS.map((q) => (
            <button
              key={q}
              disabled={analyzing}
              onClick={() => handleAnalyzeInstruction(q)}
              className="rounded-md border border-white/10 bg-[#191F2B] px-2 py-1 text-[11px] text-slate-300 transition hover:border-blue-500/40 hover:text-white disabled:opacity-45"
            >
              {q}
            </button>
          ))}
        </div>
      </div>

      {proposal && (
        <div className="space-y-2.5 rounded-lg border border-blue-500/35 bg-[#090B10] p-3">
          <div className="font-semibold text-blue-300">{proposal.title}</div>
          <div className="space-y-1 text-[11px] text-slate-300">
            <div><span className="text-slate-500">Affected Range:</span> {proposal.affectedRange}</div>
            <div><span className="text-slate-500">Assets:</span> {proposal.assetsToUse.join(', ') || 'Timeline clips'}</div>
            <div><span className="text-slate-500">Effects:</span> {proposal.effectsToApply.join(' • ')}</div>
            <div className="pt-1 text-slate-400">{proposal.explanation}</div>
          </div>
          <div className="flex flex-wrap gap-1.5 pt-1">
            <StudioButton variant="success" size="xs" className="flex-1" disabled={applying} onClick={handleApplyProposal}>
              <Check className="h-3 w-3" /> {applying ? 'Applying...' : 'Apply'}
            </StudioButton>
            <StudioButton variant="secondary" size="xs" onClick={onTriggerPreview}>
              <Eye className="h-3 w-3" /> Preview
            </StudioButton>
            <StudioButton variant="danger" size="xs" onClick={() => setProposal(null)}>
              <X className="h-3 w-3" /> Reject
            </StudioButton>
          </div>
        </div>
      )}
    </div>
  );
};
