import React, { useEffect, useState } from 'react';
import { CheckCircle, FileText, Image, Layers, ShieldCheck, Sparkles, Wand2 } from 'lucide-react';
import { JobRecord, QCReport, StyleProfile, VideoRecord } from '../types';
import { api, apiUrl, formatDuration, formatEta } from '../api/client';
import { JobProgressBanner } from '../components/JobProgressBanner';
import { StudioProcessModal } from '../components/StudioProcessModal';
import { TranscriptEditorModal } from '../components/TranscriptEditorModal';

interface AiStudioPageProps {
  videos: VideoRecord[];
  initialStyleId?: string;
  initialVideo?: VideoRecord | null;
  onOpenTimeline: (projectId?: string) => void;
  onNotify: (msg: string, type?: 'ok' | 'err') => void;
}

export const AiStudioPage: React.FC<AiStudioPageProps> = ({
  videos,
  initialStyleId,
  initialVideo,
  onOpenTimeline,
  onNotify,
}) => {
  const [videoId, setVideoId] = useState(initialVideo?.id || videos.find((v) => !v.missing)?.id || '');
  const [styles, setStyles] = useState<StyleProfile[]>([]);
  const [styleId, setStyleId] = useState(initialStyleId || '');
  const [mode, setMode] = useState<'fully_automatic' | 'ai_assisted'>('ai_assisted');
  const [removeSilence, setRemoveSilence] = useState(true);
  const [addSubtitles, setAddSubtitles] = useState(true);
  const [enableInternetBroll, setEnableInternetBroll] = useState(true);
  const [transcriptLang, setTranscriptLang] = useState<'auto' | 'hinglish' | 'en' | 'hi'>('auto');
  const [subtitleStyle, setSubtitleStyle] = useState('highlight');
  const [targetAspect, setTargetAspect] = useState<'16:9' | '9:16' | '1:1'>('16:9');
  const [preferGemini, setPreferGemini] = useState(true);
  const [busy, setBusy] = useState(false);
  const [activeJob, setActiveJob] = useState<JobRecord | null>(null);
  const [showProcessModal, setShowProcessModal] = useState(false);
  const [showTranscriptEditor, setShowTranscriptEditor] = useState(false);
  const [editResult, setEditResult] = useState<any>(null);

  const [topicHint, setTopicHint] = useState('');
  const [seoData, setSeoData] = useState<any>(null);
  const [thumbCandidates, setThumbCandidates] = useState<any[]>([]);
  const [thumbTs, setThumbTs] = useState(1.0);
  const [thumbHeadline, setThumbHeadline] = useState('');
  const [thumbSub, setThumbSub] = useState('');
  const [thumbLayout, setThumbLayout] = useState<'bold_left' | 'center_badge' | 'split_contrast' | 'clean_frame'>('bold_left');
  const [composedThumb, setComposedThumb] = useState<string | null>(null);
  const [qcReport, setQcReport] = useState<QCReport | null>(null);

  useEffect(() => {
    api.listStyles().then((r) => setStyles(r.styles)).catch(() => {});
  }, []);

  useEffect(() => {
    if (initialStyleId) setStyleId(initialStyleId);
  }, [initialStyleId]);

  useEffect(() => {
    const activeVids = videos.filter((v) => !v.missing);
    if (initialVideo) setVideoId(initialVideo.id);
    else if (!videoId && activeVids.length > 0) setVideoId(activeVids[0].id);
  }, [initialVideo, videos, videoId]);

  const selectedVidObj = videos.find((v) => v.id === videoId);
  const estEditSec = Math.max(8, Math.round((selectedVidObj?.duration || 25) * 0.35));
  const selectedStyleObj = styles.find((s) => s.id === styleId);

  const handleAutoEdit = async () => {
    if (!videoId) return onNotify('Select a raw or source video first.', 'err');
    setBusy(true);
    try {
      const job = await api.autoEdit({
        video_id: videoId,
        mode,
        style_profile_id: styleId || null,
        remove_silence: removeSilence,
        add_subtitles: addSubtitles,
        subtitle_style: subtitleStyle,
        prefer_gemini: preferGemini,
        target_aspect: targetAspect,
        transcript_language: transcriptLang,
        enable_internet_broll: enableInternetBroll,
      });
      setActiveJob(job);
      setShowProcessModal(true);
      onNotify('AI Editing pipeline running (SceneDetect + Whisper + Auto-Editor + Planner)...');
      let failCount = 0;
      const timer = setInterval(async () => {
        try {
          const j = await api.getJob(job.id);
          failCount = 0;
          setActiveJob(j);
          if (j.status === 'completed') {
            clearInterval(timer);
            setBusy(false);
            setEditResult(j.result);
            onNotify(
              j.result?.fallback_notice
                ? `Edit built (${j.result.engine_used}): ${j.result.fallback_notice}`
                : `AI edit plan created via ${j.result?.engine_used}!`
            );
          } else if (j.status === 'failed' || j.status === 'cancelled') {
            clearInterval(timer);
            setBusy(false);
            onNotify(j.error_text || 'Auto-edit failed', 'err');
          }
        } catch {
          failCount += 1;
          if (failCount >= 5) {
            clearInterval(timer);
            setBusy(false);
          }
        }
      }, 350);
    } catch (e: any) {
      setBusy(false);
      onNotify(e.message, 'err');
    }
  };

  const handleSeo = async () => {
    if (!videoId) return onNotify('Select a video first.', 'err');
    setBusy(true);
    try {
      const job = await api.generateSeo({ video_id: videoId, topic_hint: topicHint, prefer_gemini: preferGemini });
      const timer = setInterval(async () => {
        const j = await api.getJob(job.id);
        if (j.status === 'completed') {
          clearInterval(timer);
          setBusy(false);
          setSeoData(j.result);
          setThumbCandidates(j.result?.frame_candidates || []);
          if (j.result?.thumbnail_concepts?.[0]?.headline) {
            setThumbHeadline(j.result.thumbnail_concepts[0].headline);
          }
          onNotify(`Generated SEO & Thumbnail concepts via ${j.result?.engine_used}.`);
        } else if (j.status === 'failed') {
          clearInterval(timer);
          setBusy(false);
          onNotify(j.error_text || 'SEO generation failed.', 'err');
        }
      }, 1000);
    } catch (e: any) {
      setBusy(false);
      onNotify(e.message, 'err');
    }
  };

  const handleComposeThumb = async () => {
    if (!videoId) return;
    try {
      const res = await api.composeThumbnail({
        video_id: videoId,
        timestamp: thumbTs,
        headline: thumbHeadline,
        subheadline: thumbSub,
        layout: thumbLayout,
      });
      setComposedThumb(apiUrl(`/api/library/thumbnails/${res.filename}?t=${Date.now()}`));
      onNotify('Composed local 1280×720 thumbnail.');
    } catch (e: any) {
      onNotify(e.message, 'err');
    }
  };

  const handleRunQc = async () => {
    if (!videoId) return;
    try {
      const rep = await api.runQc({ video_id: videoId });
      setQcReport(rep);
      onNotify(rep.passed ? 'Quality Control passed.' : 'QC reported issues to review.', rep.passed ? 'ok' : 'err');
    } catch (e: any) {
      onNotify(e.message, 'err');
    }
  };

  return (
    <div className="space-y-6">
      {/* AI Auto Editor Panel */}
      <div className="studio-card rounded-2xl p-6 space-y-4">
        <div>
          <div className="inline-flex items-center gap-1.5 rounded-full border border-indigo-400/30 bg-indigo-500/15 px-3 py-0.5 text-[10px] font-bold uppercase tracking-widest text-indigo-200">
            <Wand2 className="h-3 w-3" /> Autonomous Video Assembly
          </div>
          <h1 className="mt-2 text-2xl font-extrabold tracking-tight text-white">
            AI Editing Studio (Automatic &amp; AI-Assisted)
          </h1>
          <p className="mt-1 text-xs text-slate-400">
            Analyze footage → Faster-Whisper transcription → PySceneDetect &amp; Auto-Editor silence removal → Gemini or local Ollama editing plan → editable NLE timeline.
          </p>
        </div>

        <div className="grid gap-3 md:grid-cols-3 text-xs">
          <select value={videoId} onChange={(e) => setVideoId(e.target.value)} className="studio-input rounded-xl px-3.5 py-2.5">
            <option value="">Select Source Video...</option>
            {videos.map((v) => (
              <option key={v.id} value={v.id}>{v.title} ({v.category})</option>
            ))}
          </select>
          <select value={styleId} onChange={(e) => setStyleId(e.target.value)} className="studio-input rounded-xl px-3.5 py-2.5">
            <option value="">No Reference Style (Default Balanced)</option>
            {styles.map((s) => (
              <option key={s.id} value={s.id}>Style: {s.name}</option>
            ))}
          </select>
          <select value={mode} onChange={(e) => setMode(e.target.value as any)} className="studio-input rounded-xl px-3.5 py-2.5">
            <option value="ai_assisted">AI Assisted (Editable Timeline)</option>
            <option value="fully_automatic">Fully Automatic</option>
          </select>
        </div>

        <div className="flex flex-wrap items-center gap-4 text-xs text-slate-300">
          <label className="flex items-center gap-1.5">
            <input type="checkbox" checked={removeSilence} onChange={(e) => setRemoveSilence(e.target.checked)} />
            Auto-Editor Silence Removal
          </label>
          <label className="flex items-center gap-1.5">
            <input type="checkbox" checked={addSubtitles} onChange={(e) => setAddSubtitles(e.target.checked)} />
            Faster-Whisper Subtitles
          </label>
          <label className="flex items-center gap-1.5" title="Fetch relevant brand logos & B-Roll photos automatically for spoken topics">
            <input type="checkbox" checked={enableInternetBroll} onChange={(e) => setEnableInternetBroll(e.target.checked)} />
            Auto Internet Logos &amp; B-Roll
          </label>
          <select value={subtitleStyle} onChange={(e) => setSubtitleStyle(e.target.value)} className="studio-input rounded-xl px-3 py-1.5">
            <option value="highlight">Highlight Captions</option>
            <option value="word_pop">Word Pop</option>
            <option value="punchy">Punchy Yellow</option>
            <option value="studio">Studio Lower-Third</option>
            <option value="minimal">Minimal</option>
          </select>
          <select
            value={transcriptLang}
            onChange={(e) => setTranscriptLang(e.target.value as any)}
            className="studio-input rounded-xl px-3 py-1.5"
            title="Prevents Urdu/Tamil script mix-ups on Hinglish or English audio"
          >
            <option value="auto">Lang: Auto (Clean English)</option>
            <option value="hinglish">Lang: Hinglish (Roman)</option>
            <option value="en">Lang: English Only</option>
            <option value="hi">Lang: Hindi (हिंदी)</option>
          </select>
          <select value={targetAspect} onChange={(e) => setTargetAspect(e.target.value as any)} className="studio-input rounded-xl px-3 py-1.5">
            <option value="16:9">16:9 Landscape</option>
            <option value="9:16">9:16 Vertical</option>
            <option value="1:1">1:1 Square</option>
          </select>
          <label className="flex items-center gap-1.5">
            <input type="checkbox" checked={preferGemini} onChange={(e) => setPreferGemini(e.target.checked)} />
            Prefer Gemini (Free Tier)
          </label>
          {videoId && (
            <span className="rounded-full border border-indigo-400/30 bg-indigo-500/15 px-3 py-1 text-[11px] font-semibold text-indigo-200 tabular-nums">
              Est. time: ~{formatEta(estEditSec)}
            </span>
          )}
        </div>

        {selectedStyleObj && (
          <div className="rounded-xl border border-amber-400/30 bg-amber-500/10 px-3.5 py-2.5 text-[11px] text-amber-200">
            Cloned Style Active: <strong>{selectedStyleObj.name}</strong> ({selectedStyleObj.ai_profile.color_mood} grading,{' '}
            {selectedStyleObj.ai_profile.zoom_pattern} zoom, {selectedStyleObj.ai_profile.subtitle_style} captions)
          </div>
        )}

        <div className="flex flex-wrap gap-2.5">
          <button
            onClick={handleAutoEdit}
            disabled={busy || !videoId}
            className="flex items-center gap-2 rounded-xl bg-gradient-to-r from-indigo-600 via-violet-600 to-fuchsia-600 px-5 py-2.5 text-xs font-bold text-white shadow-lg transition hover:brightness-110 disabled:opacity-50"
          >
            <Sparkles className="h-4 w-4" />
            {busy ? `Editing (${Math.round(activeJob?.progress || 0)}%)...` : 'Generate AI Edit Project'}
          </button>
          <button
            onClick={() => setShowTranscriptEditor(true)}
            disabled={!videoId}
            className="flex items-center gap-2 rounded-xl border border-indigo-400/30 bg-indigo-500/15 px-4 py-2.5 text-xs font-semibold text-indigo-200 transition hover:bg-indigo-500/25 disabled:opacity-40"
          >
            <FileText className="h-4 w-4" /> Edit Transcript / Captions
          </button>
          <button
            onClick={handleRunQc}
            disabled={!videoId}
            className="flex items-center gap-2 rounded-xl border border-white/10 bg-white/5 px-4 py-2.5 text-xs font-semibold text-slate-200 transition hover:bg-white/10"
          >
            <ShieldCheck className="h-4 w-4 text-emerald-400" /> Run Quality Control
          </button>
          {editResult && (
            <button onClick={() => onOpenTimeline(editResult?.project?.id)} className="flex items-center gap-1.5 rounded-xl bg-gradient-to-r from-emerald-500 to-teal-500 px-4 py-2.5 text-xs font-bold text-white shadow">
              <Layers className="h-4 w-4" /> Open Generated Timeline
            </button>
          )}
        </div>

        {activeJob && (
          <JobProgressBanner
            job={activeJob}
            fallbackEtaSec={estEditSec}
            accent="indigo"
            onCancel={() => api.cancelJob(activeJob.id)}
          />
        )}

        {editResult && (
          <div className="studio-well rounded-2xl p-4 text-xs">
            <div className="font-bold text-emerald-300">
              Project Ready: {editResult.project?.name} • Engine: {editResult.engine_used}
            </div>
            <p className="mt-1 text-slate-400">{editResult.editing_plan?.summary}</p>
            {editResult.broll_suggestions?.length > 0 && (
              <div className="mt-2 text-slate-300">
                B-Roll Suggestions: {editResult.broll_suggestions.map((b: any) => `${b.at_second}s (${b.topic})`).join(' • ')}
              </div>
            )}
          </div>
        )}
      </div>

      {/* Thumbnail & SEO Agent */}
      <div className="grid gap-5 lg:grid-cols-2">
        <div className="studio-card space-y-3.5 rounded-2xl p-5 text-xs">
          <h2 className="flex items-center gap-2 text-base font-bold text-white">
            <Image className="h-4 w-4 text-amber-400" /> Thumbnail Designer &amp; Local Frame Picker
          </h2>
          <div className="grid grid-cols-2 gap-2.5">
            <input
              value={thumbHeadline}
              onChange={(e) => setThumbHeadline(e.target.value)}
              placeholder="Thumbnail Headline..."
              className="studio-input rounded-xl px-3 py-2"
            />
            <input
              value={thumbSub}
              onChange={(e) => setThumbSub(e.target.value)}
              placeholder="Subheadline..."
              className="studio-input rounded-xl px-3 py-2"
            />
            <select value={thumbLayout} onChange={(e) => setThumbLayout(e.target.value as any)} className="studio-input rounded-xl px-3 py-2">
              <option value="bold_left">Bold Left Split</option>
              <option value="center_badge">Bottom Center Badge</option>
              <option value="split_contrast">Diagonal Split Contrast</option>
              <option value="clean_frame">Clean Extracted Frame</option>
            </select>
            <input
              type="number"
              step="0.5"
              min={0}
              value={thumbTs}
              onChange={(e) => setThumbTs(Number(e.target.value))}
              className="studio-input rounded-xl px-3 py-2"
              placeholder="Frame timestamp (s)"
            />
          </div>

          <button onClick={handleComposeThumb} disabled={!videoId} className="rounded-xl bg-gradient-to-r from-amber-500 to-orange-500 px-4 py-2 font-bold text-white shadow transition hover:brightness-110">
            Compose 1280×720 Thumbnail Locally
          </button>

          {thumbCandidates.length > 0 && (
            <div className="grid grid-cols-4 gap-2 pt-2">
              {thumbCandidates.map((c: any) => (
                <button
                  key={c.filename}
                  onClick={() => setThumbTs(c.timestamp)}
                  className="overflow-hidden rounded-xl border border-white/10 hover:border-amber-400"
                >
                  <img src={apiUrl(`/api/library/thumbnails/${c.filename}`)} alt="" className="aspect-video w-full object-cover" />
                  <div className="bg-slate-950 py-0.5 text-[10px] text-slate-400">{c.timestamp}s</div>
                </button>
              ))}
            </div>
          )}

          {composedThumb && (
            <img src={composedThumb} alt="Composed Thumbnail" className="mt-2 aspect-video w-full rounded-2xl border border-white/15 object-cover shadow-xl" />
          )}
        </div>

        <div className="studio-card space-y-3.5 rounded-2xl p-5 text-xs">
          <h2 className="flex items-center gap-2 text-base font-bold text-white">
            <Sparkles className="h-4 w-4 text-sky-400" /> SEO Titles, Description, Tags &amp; Chapters
          </h2>
          <div className="flex gap-2">
            <input
              value={topicHint}
              onChange={(e) => setTopicHint(e.target.value)}
              placeholder="Topic or target keyword hint..."
              className="studio-input flex-1 rounded-xl px-3.5 py-2"
            />
            <button onClick={handleSeo} disabled={busy || !videoId} className="rounded-xl bg-gradient-to-r from-sky-500 to-indigo-600 px-4 py-2 font-bold text-white shadow transition hover:brightness-110">
              Generate SEO
            </button>
          </div>

          {seoData && (
            <div className="studio-well space-y-3 rounded-2xl p-4">
              <div>
                <div className="font-bold text-slate-200">Suggested Titles:</div>
                <ul className="mt-1 list-disc pl-4 text-slate-300 space-y-0.5">
                  {(seoData.titles || []).map((t: string, i: number) => <li key={i}>{t}</li>)}
                </ul>
              </div>
              <div>
                <div className="font-bold text-slate-200">Tags:</div>
                <div className="mt-1.5 flex flex-wrap gap-1.5">
                  {(seoData.tags || []).map((tag: string, i: number) => (
                    <span key={i} className="rounded-full border border-sky-400/20 bg-sky-500/10 px-2.5 py-0.5 text-[11px] text-sky-200">#{tag}</span>
                  ))}
                </div>
              </div>
              <div>
                <div className="font-bold text-slate-200">Chapters:</div>
                <pre className="mt-1 whitespace-pre-wrap text-[11px] text-slate-400">
                  {(seoData.chapters || []).map((c: any) => `${c.time} - ${c.title}`).join('\n')}
                </pre>
              </div>
            </div>
          )}
        </div>
      </div>

      {/* QC Report */}
      {qcReport && (
        <div className="studio-card rounded-2xl p-5 text-xs">
          <div className="flex items-center gap-2 font-bold text-white">
            <CheckCircle className={`h-4 w-4 ${qcReport.passed ? 'text-emerald-400' : 'text-rose-400'}`} />
            Quality Control Report — {qcReport.passed ? 'PASSED' : 'ISSUES FOUND'}
          </div>
          {qcReport.issues.length === 0 ? (
            <p className="mt-1.5 text-emerald-300">All checks passed (integrity, aspect ratio, black frames, clipping, silence, sync, thumbnail).</p>
          ) : (
            <ul className="mt-2 space-y-1">
              {qcReport.issues.map((iss, i) => (
                <li key={i} className={iss.severity === 'error' ? 'text-rose-400' : 'text-amber-300'}>
                  [{iss.severity.toUpperCase()}] {iss.check}: {iss.message}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}

      <TranscriptEditorModal
        open={showTranscriptEditor}
        videoId={videoId || null}
        projectId={editResult?.project?.id || null}
        videoTitle={selectedVidObj?.title}
        onNotify={onNotify}
        onClose={() => setShowTranscriptEditor(false)}
      />

      <StudioProcessModal
        open={showProcessModal}
        title="AI Editing Pipeline & Live Preview"
        subtitle="SceneDetect + Faster-Whisper ASR + Auto-Editor + Gemini/Ollama Timeline Assembly"
        job={activeJob}
        sourceVideo={selectedVidObj || null}
        aspectRatio={targetAspect}
        fallbackEtaSec={estEditSec}
        accent="indigo"
        stages={[
          'PySceneDetect & Audio Stats',
          'Faster-Whisper Transcription',
          'AI Plan & Style DNA',
          'Non-Destructive Timeline Build',
        ]}
        specs={[
          { label: 'Source Footage', value: selectedVidObj?.title || 'Selected Video' },
          { label: 'Editing Mode', value: mode.replace('_', ' '), highlight: true },
          { label: 'Target Aspect', value: targetAspect },
          { label: 'Cloned Style', value: selectedStyleObj?.name || 'Balanced Default', highlight: Boolean(selectedStyleObj) },
          { label: 'Subtitles', value: addSubtitles ? subtitleStyle : 'Off' },
          { label: 'Silence Trim', value: removeSilence ? 'Auto-Editor Active' : 'Keep All' },
          { label: 'Source Dur', value: selectedVidObj ? formatDuration(selectedVidObj.duration) : '--' },
        ]}
        onCancel={activeJob ? () => api.cancelJob(activeJob.id) : undefined}
        primaryDoneLabel="Open Generated Timeline"
        onPrimaryDone={() => {
          setShowProcessModal(false);
          onOpenTimeline(editResult?.project?.id || activeJob?.result?.project?.id);
        }}
        onClose={() => setShowProcessModal(false)}
      />
    </div>
  );
};
