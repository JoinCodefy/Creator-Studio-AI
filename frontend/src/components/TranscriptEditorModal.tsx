import React, { useEffect, useState } from 'react';
import { Check, FileText, Loader2, Sparkles, Trash2, X } from 'lucide-react';
import { api, formatDuration } from '../api/client';

interface TranscriptSegmentRow {
  id: number;
  start: number;
  end: number;
  text: string;
}

interface TranscriptEditorModalProps {
  open: boolean;
  videoId: string | null;
  projectId?: string | null;
  videoTitle?: string;
  onSaved?: () => void;
  onNotify: (msg: string, type?: 'ok' | 'err') => void;
  onClose: () => void;
}

export const TranscriptEditorModal: React.FC<TranscriptEditorModalProps> = ({
  open,
  videoId,
  projectId,
  videoTitle,
  onSaved,
  onNotify,
  onClose,
}) => {
  const [segments, setSegments] = useState<TranscriptSegmentRow[]>([]);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [genLang, setGenLang] = useState<'auto' | 'hinglish' | 'en' | 'hi'>('auto');

  useEffect(() => {
    if (!open || !videoId) return;
    setLoading(true);
    api
      .getTranscript(videoId)
      .then((res) => setSegments(res.segments || []))
      .catch(() => setSegments([]))
      .finally(() => setLoading(false));
  }, [open, videoId]);

  if (!open || !videoId) return null;

  const handleGenerateNow = async () => {
    setLoading(true);
    try {
      const res = await api.transcribe(videoId, 'base');
      setSegments(res.segments || []);
      onNotify(`Generated ${(res.segments || []).length} caption segments.`);
    } catch (e: any) {
      onNotify(e.message || 'Transcription failed', 'err');
    } finally {
      setLoading(false);
    }
  };

  const handleSave = async () => {
    setSaving(true);
    try {
      await api.updateTranscript(videoId, segments, projectId);
      onNotify('Saved transcript & regenerated burned-in ASS subtitles!');
      onSaved?.();
      onClose();
    } catch (e: any) {
      onNotify(e.message || 'Could not save transcript', 'err');
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/80 p-4 backdrop-blur-md">
      <div className="studio-card flex max-h-[88vh] w-full max-w-3xl flex-col overflow-hidden rounded-2xl shadow-2xl">
        <div className="flex items-center justify-between border-b border-white/[0.08] px-5 py-4">
          <div className="flex items-center gap-2.5 min-w-0">
            <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-indigo-500/20 text-indigo-300">
              <FileText className="h-4 w-4" />
            </div>
            <div className="min-w-0">
              <h3 className="truncate text-sm font-bold text-white">Interactive Caption &amp; Transcript Editor</h3>
              <p className="truncate text-[11px] text-slate-400">
                Fix AI words (e.g. Paitan → Python) for {videoTitle || videoId} — updates exports &amp; Shorts subtitles automatically.
              </p>
            </div>
          </div>
          <button onClick={onClose} className="rounded-xl p-1.5 text-slate-400 hover:bg-white/10 hover:text-white">
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="flex-1 overflow-y-auto p-5 space-y-2.5 text-xs">
          {loading ? (
            <div className="flex items-center justify-center gap-2 py-14 text-slate-400">
              <Loader2 className="h-4 w-4 animate-spin text-indigo-400" /> Loading speech segments...
            </div>
          ) : segments.length === 0 ? (
            <div className="studio-well rounded-2xl p-6 text-center space-y-3">
              <div className="text-slate-300 font-semibold">No transcript cached for this video yet.</div>
              <div className="flex items-center justify-center gap-2">
                <select
                  value={genLang}
                  onChange={(e) => setGenLang(e.target.value as any)}
                  className="studio-input rounded-xl px-3 py-1.5"
                >
                  <option value="auto">Auto (Clean English)</option>
                  <option value="hinglish">Hinglish (Roman)</option>
                  <option value="en">English Only</option>
                  <option value="hi">Hindi (हिंदी)</option>
                </select>
                <button
                  onClick={handleGenerateNow}
                  className="inline-flex items-center gap-1.5 rounded-xl bg-indigo-600 px-4 py-2 font-bold text-white hover:bg-indigo-500"
                >
                  <Sparkles className="h-3.5 w-3.5" /> Transcribe Now
                </button>
              </div>
            </div>
          ) : (
            segments.map((seg, idx) => (
              <div key={`${seg.id}-${idx}`} className="flex items-center gap-2 rounded-xl border border-white/[0.06] bg-white/[0.03] p-2">
                <span className="w-24 shrink-0 font-mono text-[10px] text-indigo-300 tabular-nums">
                  {formatDuration(seg.start)}–{formatDuration(seg.end)}
                </span>
                <input
                  value={seg.text}
                  onChange={(e) => {
                    const copy = [...segments];
                    copy[idx] = { ...seg, text: e.target.value };
                    setSegments(copy);
                  }}
                  className="studio-input flex-1 rounded-lg px-2.5 py-1.5 text-xs text-slate-100"
                />
                <button
                  onClick={() => setSegments(segments.filter((_, i) => i !== idx))}
                  className="rounded-lg p-1.5 text-slate-500 hover:bg-rose-500/15 hover:text-rose-300"
                  title="Remove caption segment"
                >
                  <Trash2 className="h-3.5 w-3.5" />
                </button>
              </div>
            ))
          )}
        </div>

        <div className="flex items-center justify-between border-t border-white/[0.08] bg-slate-950/70 px-5 py-3.5 text-xs">
          <span className="text-slate-400">{segments.length} caption line(s)</span>
          <div className="flex gap-2">
            <button onClick={onClose} className="rounded-xl border border-white/10 bg-white/5 px-4 py-2 font-semibold text-slate-300 hover:bg-white/10">
              Cancel
            </button>
            <button
              onClick={handleSave}
              disabled={saving || segments.length === 0}
              className="flex items-center gap-1.5 rounded-xl bg-gradient-to-r from-emerald-500 to-teal-500 px-4 py-2 font-bold text-white shadow disabled:opacity-40"
            >
              {saving ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Check className="h-3.5 w-3.5" />}
              Save &amp; Update Subtitles
            </button>
          </div>
        </div>
      </div>
    </div>
  );
};
