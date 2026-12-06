import React, { useEffect, useRef, useState } from 'react';
import {
  Film,
  Image,
  Layers,
  Mic,
  Music,
  Palette,
  Play,
  Plus,
  Search,
  Sparkles,
  Square,
  Sticker,
  Type,
  Upload,
  Volume2,
  Wand2,
  Zap,
} from 'lucide-react';
import { CustomAssetRecord, ProjectRecord, StyleProfile, TimelineClip, TimelineState, VideoRecord } from '../../types';
import { api, apiUrl, formatDuration } from '../../api/client';
import { StudioButton } from '../ui/StudioUI';
import { LUT_CSS, PRO_TRANSITIONS } from '../../utils/previewEffects';
import { ExternalDragPayload } from './TimelineDock';

export type LeftBinTab =
  | 'media'
  | 'broll'
  | 'audio'
  | 'text'
  | 'motion_gfx'
  | 'transitions'
  | 'effects'
  | 'templates';

interface EditorLeftBinProps {
  project: ProjectRecord;
  timeline: TimelineState;
  videos: VideoRecord[];
  directorAssets: CustomAssetRecord[];
  styles: StyleProfile[];
  sfxItems: Array<{ id: string; label: string; filename: string; role: string; path: string }>;
  selectedClip: TimelineClip | null;
  previewVideoObj?: VideoRecord;
  playhead: number;
  widthPx: number;
  polishing: boolean;
  onSelectClipPatch: (patch: Partial<TimelineClip>) => void;
  onCommitTimeline: (nextTl: TimelineState) => void;
  onAddVideoClip: (videoId: string, trackId?: string, atSec?: number) => void;
  onAddCustomAsset: (asset: CustomAssetRecord, preferredTrack?: string, atSec?: number) => void;
  onUploadBinAsset: (category: string, files: FileList | null) => void;
  onAiAutoPlace: () => void;
  onAddSfxClip: (sfx: { id: string; label: string; role: string; path: string }, targetTrack?: string) => void;
  onApplyStyleProfile: (styleId: string) => void;
  onProPolish: () => void;
  onProjectReloaded: (freshProj: ProjectRecord) => void;
  onSetDraggingExternalAsset: (payload: ExternalDragPayload) => void;
  onOpenTranscriptEditor: () => void;
  onNotify: (msg: string, type?: 'ok' | 'err') => void;
}

const BIN_TABS: Array<{ id: LeftBinTab; label: string; icon: React.FC<{ className?: string }> }> = [
  { id: 'media', label: 'Media', icon: Film },
  { id: 'broll', label: 'Overlays', icon: Image },
  { id: 'audio', label: 'Audio', icon: Music },
  { id: 'text', label: 'Titles', icon: Type },
  { id: 'motion_gfx', label: 'Graphics', icon: Layers },
  { id: 'transitions', label: 'Transit', icon: Zap },
  { id: 'effects', label: 'Color', icon: Palette },
  { id: 'templates', label: 'Styles', icon: Sparkles },
];

const TEXT_PRESETS = [
  { id: 'hook', name: 'Hook Pill', desc: 'Top attention anchor', color: '#FFFFFF', size: 62, y: 'h*0.12' },
  { id: 'lower_third', name: 'Lower Third', desc: 'Creator / Topic intro', color: '#38BDF8', size: 46, y: 'h*0.78' },
  { id: 'impact', name: 'Center Bold', desc: 'Key stat / Punchline', color: '#FACC15', size: 68, y: 'h*0.44' },
  { id: 'brand', name: 'Neon Highlight', desc: 'FinTalks Lime badge', color: '#C4E22D', size: 58, y: 'h*0.16' },
];

const LUT_SWATCHES = [
  { id: 'none', name: 'Natural Raw' },
  { id: 'cinematic_warm', name: 'Cinema Warm' },
  { id: 'teal_orange', name: 'Teal & Orange' },
  { id: 'vibrant_creator', name: 'Vibrant Pop' },
  { id: 'bw_dramatic', name: 'B&W Noir' },
] as const;

export const EditorLeftBin: React.FC<EditorLeftBinProps> = ({
  project,
  timeline,
  videos,
  directorAssets,
  styles,
  sfxItems,
  selectedClip,
  previewVideoObj,
  playhead,
  widthPx,
  polishing,
  onSelectClipPatch,
  onCommitTimeline,
  onAddVideoClip,
  onAddCustomAsset,
  onUploadBinAsset,
  onAiAutoPlace,
  onAddSfxClip,
  onApplyStyleProfile,
  onProPolish,
  onProjectReloaded,
  onSetDraggingExternalAsset,
  onOpenTranscriptEditor,
  onNotify,
}) => {
  const [tab, setTab] = useState<LeftBinTab>('media');
  const [search, setSearch] = useState('');
  const [assetFilter, setAssetFilter] = useState<'all' | 'broll' | 'pip' | 'sticker' | 'logo'>('all');
  const overlayTracks = timeline.tracks.filter((t) => t.kind === 'overlay');
  const audioTracks = timeline.tracks.filter((t) => t.kind === 'audio');
  const subtitleTracks = timeline.tracks.filter((t) => t.kind === 'subtitle');
  const [targetOverlayTrackId, setTargetOverlayTrackId] = useState<string>('v2');
  const [targetAudioTrackId, setTargetAudioTrackId] = useState<string>('a2');
  const [targetSubTrackId, setTargetSubTrackId] = useState<string>('s1');
  const [titleText, setTitleText] = useState('');
  const [titleColor, setTitleColor] = useState('#FFFFFF');
  const [titleSize, setTitleSize] = useState(56);
  const [titleY, setTitleY] = useState('h*0.14');
  const [mgSuggestions, setMgSuggestions] = useState<any[]>([]);
  const [suggestingGfx, setSuggestingGfx] = useState(false);

  useEffect(() => {
    if (overlayTracks.length && !overlayTracks.some((t) => t.id === targetOverlayTrackId)) {
      setTargetOverlayTrackId(overlayTracks[0].id);
    }
    if (audioTracks.length && !audioTracks.some((t) => t.id === targetAudioTrackId)) {
      setTargetAudioTrackId(audioTracks.find((t) => t.id.startsWith('a2'))?.id || audioTracks[0].id);
    }
    if (subtitleTracks.length && !subtitleTracks.some((t) => t.id === targetSubTrackId)) {
      setTargetSubTrackId(subtitleTracks[0].id);
    }
  }, [timeline.tracks]);

  // Voiceover recorder state
  const [recordingVo, setRecordingVo] = useState(false);
  const [recordSec, setRecordSec] = useState(0);
  const mediaRecRef = useRef<MediaRecorder | null>(null);
  const chunksRef = useRef<Blob[]>([]);
  const recTimerRef = useRef<number | null>(null);

  // SFX audition audio element
  const auditionAudioRef = useRef<HTMLAudioElement | null>(null);
  const [playingSfxId, setPlayingSfxId] = useState<string | null>(null);

  useEffect(() => {
    return () => {
      auditionAudioRef.current?.pause();
      if (recTimerRef.current) window.clearInterval(recTimerRef.current);
    };
  }, []);

  const auditionSfx = (sfx: { id: string; path: string }) => {
    if (playingSfxId === sfx.id) {
      auditionAudioRef.current?.pause();
      setPlayingSfxId(null);
      return;
    }
    auditionAudioRef.current?.pause();
    const audio = new Audio(api.brollAssetUrl(sfx.path));
    auditionAudioRef.current = audio;
    setPlayingSfxId(sfx.id);
    audio.onended = () => setPlayingSfxId(null);
    audio.onerror = () => {
      setPlayingSfxId(null);
      onNotify('Audio audition stream not ready yet.', 'err');
    };
    audio.play().catch(() => setPlayingSfxId(null));
  };

  const toggleVoiceoverRecord = async () => {
    if (recordingVo) {
      mediaRecRef.current?.stop();
      setRecordingVo(false);
      if (recTimerRef.current) window.clearInterval(recTimerRef.current);
      return;
    }
    if (!navigator.mediaDevices?.getUserMedia) {
      onNotify('Microphone recording is unavailable in this webview.', 'err');
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const mr = new MediaRecorder(stream);
      chunksRef.current = [];
      mr.ondataavailable = (e) => {
        if (e.data.size > 0) chunksRef.current.push(e.data);
      };
      mr.onstop = async () => {
        stream.getTracks().forEach((t) => t.stop());
        const blob = new Blob(chunksRef.current, { type: 'audio/webm' });
        if (blob.size < 400) return;
        const file = new File([blob], `voiceover_${Date.now()}.webm`, { type: 'audio/webm' });
        try {
          await api.studioUploadVoiceover(project.id, file, Number(playhead.toFixed(2)), 1.0);
          const fresh = await api.getProject(project.id);
          onProjectReloaded(fresh.project || fresh);
          onNotify(`Recorded & attached Voiceover @ ${playhead.toFixed(1)}s!`);
        } catch (err: any) {
          onNotify(err.message || 'Voiceover upload failed', 'err');
        }
      };
      mediaRecRef.current = mr;
      mr.start();
      setRecordSec(0);
      setRecordingVo(true);
      recTimerRef.current = window.setInterval(() => setRecordSec((s) => s + 1), 1000);
    } catch {
      onNotify('Microphone permission denied or no mic connected.', 'err');
    }
  };

  const handleAddTextPreset = (presetText?: string, overrideColor?: string, overrideSize?: number, overrideY?: string) => {
    const label = (presetText ?? titleText).trim() || 'Headline Callout';
    const destSub = subtitleTracks.some((t) => t.id === targetSubTrackId) ? targetSubTrackId : 's1';
    const titleClip: TimelineClip = {
      id: `txt_${Math.random().toString(16).slice(2, 10)}`,
      track_id: destSub,
      source_path: '',
      label,
      clip_type: 'text',
      source_start: 0,
      source_end: 3.5,
      timeline_start: Number(playhead.toFixed(2)),
      speed: 1,
      volume: 1,
      transition_in: 'fade',
      transition_duration: 0.3,
      color: { brightness: 0, contrast: 1, saturation: 1, gamma: 1, blur: 0, glow: 0 },
      lut_preset: 'none',
      text_overlay: {
        text: label,
        font_size: overrideSize ?? titleSize,
        color: overrideColor ?? titleColor,
        y: overrideY ?? titleY,
      },
      keyframes: [],
      zoom_effect: 'none',
    };
    onCommitTimeline({ ...timeline, clips: [...timeline.clips, titleClip] });
    setTitleText('');
    onNotify(`Added "${label}" to Subtitles/Titles @ ${playhead.toFixed(1)}s`);
  };

  const usableVideos = videos.filter((v) => !v.missing && (!search.trim() || v.title.toLowerCase().includes(search.toLowerCase())));
  const filteredDirectorAssets = directorAssets.filter((a) => {
    if (search.trim() && !a.name.toLowerCase().includes(search.toLowerCase())) return false;
    if (assetFilter === 'broll') return a.category === 'broll_video' || a.category === 'reference_visual';
    if (assetFilter === 'pip') return a.category === 'pip_media';
    if (assetFilter === 'sticker') return a.category === 'overlay_sticker';
    if (assetFilter === 'logo') return a.category === 'logo_brand';
    return !a.mime_type.startsWith('audio/') && a.category !== 'sound_effect' && a.category !== 'bgm';
  });

  const thumbPreviewUrl = previewVideoObj?.thumbnail_path
    ? apiUrl(`/api/library/videos/${previewVideoObj.id}/thumbnail?t=${encodeURIComponent(previewVideoObj.modified_at || '')}`)
    : '';

  return (
    <div
      className="studio-card flex h-full shrink-0 overflow-hidden rounded-xl"
      style={{ width: typeof window !== 'undefined' && window.innerWidth >= 1024 ? `${widthPx}px` : '100%' }}
    >
      {/* Sleek Vertical Tool Icon Rail */}
      <div className="flex w-14 shrink-0 flex-col items-center gap-1 border-r border-white/[0.07] bg-[#080A0F] py-2">
        {BIN_TABS.map((t) => {
          const Icon = t.icon;
          const active = tab === t.id;
          return (
            <button
              key={t.id}
              onClick={() => setTab(t.id)}
              className={`flex w-12 flex-col items-center gap-0.5 rounded-lg py-1.5 text-[9px] font-medium transition ${
                active ? 'bg-blue-600/20 text-blue-300 ring-1 ring-blue-500/40' : 'text-slate-400 hover:bg-white/[0.04] hover:text-white'
              }`}
              title={t.label}
            >
              <Icon className="h-3.5 w-3.5" />
              <span className="truncate">{t.label}</span>
            </button>
          );
        })}
      </div>

      {/* Active Bin Browser */}
      <div className="flex min-w-0 flex-1 flex-col overflow-hidden bg-[#0D1017]">
        <div className="border-b border-white/[0.07] px-3 py-2">
          <div className="relative">
            <Search className="pointer-events-none absolute top-2 left-2.5 h-3 w-3 text-slate-500" />
            <input
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder={`Search ${BIN_TABS.find((b) => b.id === tab)?.label.toLowerCase()}...`}
              className="studio-input w-full rounded-lg py-1.5 pr-2 pl-7 text-[11px]"
            />
          </div>
        </div>

        <div className="flex-1 space-y-2.5 overflow-y-auto p-2.5 text-xs">
          {tab === 'media' && (
            <>
              {usableVideos.map((v) => (
                <div
                  key={v.id}
                  draggable
                  onDragStart={() => onSetDraggingExternalAsset({ kind: 'video', videoId: v.id })}
                  className="studio-well group cursor-grab space-y-2 rounded-xl p-2 hover:border-indigo-500/45 active:cursor-grabbing"
                >
                  <div className="flex items-center gap-2">
                    <div className="relative h-10 w-16 shrink-0 overflow-hidden rounded-md bg-black">
                      {v.thumbnail_path ? (
                        <img src={apiUrl(`/api/library/videos/${v.id}/thumbnail?t=${encodeURIComponent(v.modified_at)}`)} alt={v.title} className="h-full w-full object-cover" />
                      ) : (
                        <Film className="m-auto h-4 w-4 text-slate-600" />
                      )}
                      <span className="absolute right-0.5 bottom-0.5 rounded bg-black/80 px-1 font-mono text-[8px] text-white">
                        {formatDuration(v.duration)}
                      </span>
                    </div>
                    <div className="min-w-0 flex-1">
                      <div className="truncate text-[11px] font-semibold text-white">{v.title}</div>
                      <div className="text-[10px] text-slate-400 tabular-nums">
                        {v.width}×{v.height} • {v.category}
                      </div>
                    </div>
                  </div>
                  <div className="grid grid-cols-3 gap-1">
                    <button onClick={() => onAddVideoClip(v.id, 'v1')} className="rounded-md bg-blue-600/20 py-1 text-[10px] font-semibold text-blue-300 hover:bg-blue-600/35">
                      + Main V1
                    </button>
                    <button
                      onClick={() => onAddVideoClip(v.id, overlayTracks.some((t) => t.id === targetOverlayTrackId) ? targetOverlayTrackId : 'v2')}
                      className="rounded-md bg-[#171D29] py-1 text-[10px] font-medium text-slate-200 hover:bg-white/10"
                      title="Add to selected Overlay / B-Roll track"
                    >
                      + {overlayTracks.find((t) => t.id === targetOverlayTrackId)?.name || 'Overlay'}
                    </button>
                    <button
                      onClick={() => onAddVideoClip(v.id, audioTracks.some((t) => t.id === targetAudioTrackId) ? targetAudioTrackId : 'a2')}
                      className="rounded-md bg-emerald-500/15 py-1 text-[10px] font-semibold text-emerald-300 hover:bg-emerald-500/25"
                    >
                      + Audio
                    </button>
                  </div>
                </div>
              ))}
              {usableVideos.length === 0 && (
                <div className="rounded-xl border border-dashed border-white/10 p-6 text-center text-[11px] text-slate-500">
                  No media matches your filter.
                </div>
              )}
            </>
          )}

          {tab === 'broll' && (
            <>
              <div className="flex items-center justify-between gap-2 text-[10px]">
                <span className="text-slate-400">Target Track:</span>
                <select
                  value={targetOverlayTrackId}
                  onChange={(e) => setTargetOverlayTrackId(e.target.value)}
                  className="studio-input flex-1 rounded-md px-2 py-1 text-[10px]"
                >
                  {overlayTracks.map((t) => (
                    <option key={t.id} value={t.id}>{t.name}</option>
                  ))}
                </select>
              </div>
              <div className="flex flex-wrap gap-1">
                {(['all', 'broll', 'pip', 'sticker', 'logo'] as const).map((k) => (
                  <button
                    key={k}
                    onClick={() => setAssetFilter(k)}
                    className={`rounded-md px-2 py-0.5 text-[10px] font-medium capitalize ${
                      assetFilter === k ? 'bg-blue-600 text-white' : 'bg-[#141923] text-slate-400 hover:text-white'
                    }`}
                  >
                    {k}
                  </button>
                ))}
              </div>
              <div className="flex gap-1.5">
                <label className="flex flex-1 cursor-pointer items-center justify-center gap-1 rounded-lg border border-white/10 bg-[#141923] py-1.5 text-[10px] font-medium text-slate-200 hover:bg-[#1D2434]">
                  <Upload className="h-3 w-3 text-blue-400" /> Upload Asset
                  <input
                    type="file"
                    multiple
                    className="hidden"
                    onChange={(e) =>
                      onUploadBinAsset(
                        assetFilter === 'sticker' ? 'overlay_sticker' : assetFilter === 'logo' ? 'logo_brand' : assetFilter === 'pip' ? 'pip_media' : 'broll_video',
                        e.target.files
                      )
                    }
                  />
                </label>
                <StudioButton variant="ai" size="xs" onClick={onAiAutoPlace}>
                  <Wand2 className="h-3 w-3" /> Auto Place
                </StudioButton>
              </div>
              {filteredDirectorAssets.map((asset) => (
                <div
                  key={asset.id}
                  draggable
                  onDragStart={() => onSetDraggingExternalAsset({ kind: 'custom', asset })}
                  className="studio-well flex cursor-grab items-center justify-between gap-2 rounded-lg p-2 hover:border-indigo-500/40"
                >
                  <div className="flex min-w-0 items-center gap-2">
                    <img src={api.directorAssetPreviewUrl(asset.id)} alt={asset.name} className="h-9 w-12 shrink-0 rounded bg-black object-cover" />
                    <div className="min-w-0">
                      <div className="truncate text-[11px] font-semibold text-white">{asset.name}</div>
                      <div className="text-[10px] text-slate-400">
                        {asset.duration ? formatDuration(asset.duration) : 'Image'} • {asset.category.replace('_', ' ')}
                      </div>
                    </div>
                  </div>
                  <StudioButton variant="secondary" size="xs" onClick={() => onAddCustomAsset(asset, targetOverlayTrackId)}>
                    + Add
                  </StudioButton>
                </div>
              ))}
              {filteredDirectorAssets.length === 0 && (
                <div className="rounded-xl border border-dashed border-white/10 p-5 text-center text-[11px] text-slate-500">
                  <Sticker className="mx-auto mb-1.5 h-5 w-5 text-slate-600" />
                  Upload custom B-roll clips, PNG stickers, PIP images, or channel logos above.
                </div>
              )}
            </>
          )}

          {tab === 'audio' && (
            <>
              {/* In-Editor Mic Voiceover Recorder */}
              <div className="studio-well space-y-2 rounded-xl border border-indigo-500/25 p-2.5">
                <div className="flex items-center justify-between text-[11px]">
                  <span className="flex items-center gap-1.5 font-semibold text-white">
                    <Mic className={`h-3.5 w-3.5 ${recordingVo ? 'animate-pulse text-rose-400' : 'text-indigo-400'}`} />
                    Voiceover Mic
                  </span>
                  {recordingVo && <span className="font-mono text-rose-300">REC {formatDuration(recordSec)}</span>}
                </div>
                <StudioButton
                  variant={recordingVo ? 'danger' : 'primary'}
                  size="xs"
                  className="w-full"
                  onClick={toggleVoiceoverRecord}
                >
                  {recordingVo ? <Square className="h-3 w-3 fill-current" /> : <Mic className="h-3 w-3" />}
                  {recordingVo ? 'Stop & Drop @ Playhead' : `Record Voiceover @ ${playhead.toFixed(1)}s`}
                </StudioButton>
              </div>

              <div className="flex items-center justify-between gap-2 text-[10px]">
                <span className="text-slate-400">Target Audio:</span>
                <select
                  value={targetAudioTrackId}
                  onChange={(e) => setTargetAudioTrackId(e.target.value)}
                  className="studio-input flex-1 rounded-md px-2 py-1 text-[10px]"
                >
                  {audioTracks.map((t) => (
                    <option key={t.id} value={t.id}>{t.name}</option>
                  ))}
                </select>
              </div>

              <div className="flex items-center justify-between">
                <span className="text-[10px] font-bold uppercase tracking-wider text-slate-400">Studio SFX Pack</span>
                <label className="cursor-pointer rounded-md border border-white/10 bg-[#141923] px-2 py-0.5 text-[10px] text-slate-200 hover:bg-[#1E2638]">
                  + Audio
                  <input type="file" multiple accept="audio/*" className="hidden" onChange={(e) => onUploadBinAsset('sound_effect', e.target.files)} />
                </label>
              </div>

              <div className="space-y-1.5">
                {sfxItems.map((sfx) => (
                  <div
                    key={sfx.id}
                    draggable
                    onDragStart={() => onSetDraggingExternalAsset({ kind: 'sfx', sfx })}
                    className="studio-well flex items-center justify-between gap-2 rounded-lg p-2 hover:border-emerald-500/40"
                  >
                    <button
                      onClick={() => auditionSfx(sfx)}
                      className={`flex h-6 w-6 shrink-0 items-center justify-center rounded-full ${
                        playingSfxId === sfx.id ? 'bg-emerald-500 text-white' : 'bg-[#141923] text-emerald-300 hover:bg-emerald-500/20'
                      }`}
                      title="Audition SFX"
                    >
                      {playingSfxId === sfx.id ? <Volume2 className="h-3 w-3 animate-pulse" /> : <Play className="h-3 w-3 fill-current" />}
                    </button>
                    <div className="min-w-0 flex-1">
                      <div className="truncate text-[11px] font-medium text-white">{sfx.label}</div>
                      <div className="text-[9px] uppercase text-slate-500">{sfx.role}</div>
                    </div>
                    <button
                      onClick={() => onAddSfxClip(sfx, targetAudioTrackId)}
                      className="rounded-md bg-emerald-500/15 px-2 py-1 text-[10px] font-semibold text-emerald-300 hover:bg-emerald-500/25"
                    >
                      + Add
                    </button>
                  </div>
                ))}
              </div>

              {directorAssets
                .filter((a) => a.mime_type.startsWith('audio/') || a.category === 'sound_effect' || a.category === 'bgm')
                .map((asset) => (
                  <div key={asset.id} className="studio-well space-y-1.5 rounded-lg p-2">
                    <div className="flex items-center justify-between gap-2">
                      <span className="truncate text-[11px] font-medium text-white">{asset.name}</span>
                      <StudioButton variant="secondary" size="xs" onClick={() => onAddCustomAsset(asset, targetAudioTrackId)}>
                        + Add
                      </StudioButton>
                    </div>
                    <audio controls preload="none" src={api.directorAssetFileUrl(asset.id)} className="h-7 w-full" />
                  </div>
                ))}
            </>
          )}

          {tab === 'text' && (
            <div className="space-y-3">
              {subtitleTracks.length > 1 && (
                <div className="flex items-center justify-between gap-2 text-[10px]">
                  <span className="text-slate-400">Title Track:</span>
                  <select
                    value={targetSubTrackId}
                    onChange={(e) => setTargetSubTrackId(e.target.value)}
                    className="studio-input flex-1 rounded-md px-2 py-1 text-[10px]"
                  >
                    {subtitleTracks.map((t) => (
                      <option key={t.id} value={t.id}>{t.name}</option>
                    ))}
                  </select>
                </div>
              )}
              <div className="space-y-1.5">
                <label className="text-[10px] font-bold uppercase tracking-wider text-slate-400">Custom Headline @ {playhead.toFixed(1)}s</label>
                <input
                  value={titleText}
                  onChange={(e) => setTitleText(e.target.value)}
                  placeholder="Enter text overlay..."
                  className="studio-input w-full rounded-lg px-2.5 py-2 text-xs"
                />
                <div className="flex items-center justify-between gap-2 pt-0.5">
                  <div className="flex items-center gap-1">
                    {['#FFFFFF', '#FACC15', '#38BDF8', '#C4E22D', '#FB7185'].map((c) => (
                      <button
                        key={c}
                        onClick={() => setTitleColor(c)}
                        style={{ backgroundColor: c }}
                        className={`h-4 w-4 rounded-full border ${titleColor === c ? 'scale-125 border-white ring-1 ring-blue-500' : 'border-white/20'}`}
                      />
                    ))}
                  </div>
                  <StudioButton variant="primary" size="xs" onClick={() => handleAddTextPreset()}>
                    <Plus className="h-3 w-3" /> Add Text
                  </StudioButton>
                </div>
              </div>

              <div className="space-y-1.5 border-t border-white/[0.07] pt-2.5">
                <div className="text-[10px] font-bold uppercase tracking-wider text-slate-400">1-Click Title Templates</div>
                <div className="grid grid-cols-1 gap-1.5">
                  {TEXT_PRESETS.map((pr) => (
                    <button
                      key={pr.id}
                      onClick={() => {
                        setTitleColor(pr.color);
                        setTitleSize(pr.size);
                        setTitleY(pr.y);
                        handleAddTextPreset(titleText.trim() || pr.name, pr.color, pr.size, pr.y);
                      }}
                      className="studio-well flex items-center justify-between rounded-lg p-2 text-left transition hover:border-amber-400/40"
                    >
                      <div>
                        <div className="text-[11px] font-bold" style={{ color: pr.color }}>
                          {pr.name}
                        </div>
                        <div className="text-[10px] text-slate-500">{pr.desc}</div>
                      </div>
                      <span className="rounded bg-white/5 px-1.5 py-0.5 text-[9px] text-slate-300">+ Insert</span>
                    </button>
                  ))}
                </div>
              </div>

              <div className="border-t border-white/[0.07] pt-2">
                <StudioButton variant="secondary" size="xs" className="w-full" onClick={onOpenTranscriptEditor}>
                  Open Full Transcript Modal
                </StudioButton>
              </div>
            </div>
          )}

          {tab === 'motion_gfx' && (
            <div className="space-y-2.5">
              <div className="flex items-center justify-between">
                <span className="text-[10px] font-bold uppercase tracking-wider text-slate-400">AI Callouts &amp; Stat Cards</span>
                <StudioButton
                  variant="ai"
                  size="xs"
                  disabled={suggestingGfx}
                  onClick={async () => {
                    const vidId = project?.source_video_id || previewVideoObj?.id;
                    if (!vidId) return onNotify('Import or assign a source video first.', 'err');
                    setSuggestingGfx(true);
                    try {
                      const r = await api.studioSuggestGraphics(vidId);
                      setMgSuggestions(r.suggestions || []);
                      onNotify(`Generated ${(r.suggestions || []).length} graphic card suggestion(s).`);
                    } catch (e: any) {
                      onNotify(e.message, 'err');
                    } finally {
                      setSuggestingGfx(false);
                    }
                  }}
                >
                  {suggestingGfx ? 'Scanning...' : 'Suggest'}
                </StudioButton>
              </div>

              {mgSuggestions.map((sg, idx) => (
                <div key={idx} className="studio-well space-y-1.5 rounded-xl p-2.5">
                  <div className="text-[11px] font-semibold text-white">{sg.title}</div>
                  <div className="text-[10px] text-slate-400">
                    {sg.template} • @ {sg.start_time}s
                  </div>
                  <StudioButton
                    variant="secondary"
                    size="xs"
                    className="w-full"
                    onClick={async () => {
                      await api.studioRenderGraphic({ ...sg, project_id: project.id });
                      const fresh = await api.getProject(project.id);
                      onProjectReloaded(fresh.project || fresh);
                      onNotify(`Added motion graphic "${sg.title}"!`);
                    }}
                  >
                    Render &amp; Insert
                  </StudioButton>
                </div>
              ))}
              {mgSuggestions.length === 0 && (
                <div className="rounded-xl border border-dashed border-white/10 p-5 text-center text-[11px] text-slate-500">
                  Click Suggest to scan your transcript for KPI badges, diagrams &amp; lower thirds.
                </div>
              )}
            </div>
          )}

          {tab === 'transitions' && (
            <div className="space-y-2.5">
              <div className="flex items-center justify-between text-[10px] text-slate-400">
                <span>Apply to selected clip ({selectedClip ? selectedClip.label : 'None'})</span>
              </div>
              {selectedClip && (
                <label className="studio-well block space-y-1 rounded-lg p-2 text-[10px] text-slate-300">
                  <div className="flex justify-between">
                    <span>Duration</span>
                    <span className="font-mono text-indigo-300">{selectedClip.transition_duration.toFixed(2)}s</span>
                  </div>
                  <input
                    type="range"
                    min={0.1}
                    max={1.5}
                    step={0.05}
                    value={selectedClip.transition_duration || 0.35}
                    onChange={(e) => onSelectClipPatch({ transition_duration: Number(e.target.value) })}
                    className="w-full"
                  />
                </label>
              )}
              <div className="grid grid-cols-2 gap-1.5">
                {PRO_TRANSITIONS.map((tr) => (
                  <button
                    key={tr.id}
                    disabled={!selectedClip}
                    onClick={() =>
                      onSelectClipPatch({
                        transition_in: tr.id,
                        transition_duration: tr.id === 'none' ? 0 : selectedClip?.transition_duration || 0.35,
                      })
                    }
                    className={`flex items-center gap-1.5 rounded-lg border px-2 py-2 text-left text-[10px] font-medium transition disabled:opacity-40 ${
                      selectedClip?.transition_in === tr.id
                        ? 'border-blue-500 bg-blue-600/20 text-white'
                        : 'border-white/[0.07] bg-[#141923] text-slate-300 hover:border-white/20'
                    }`}
                  >
                    <Zap className="h-3 w-3 shrink-0 text-cyan-400" />
                    <span className="truncate">{tr.name}</span>
                  </button>
                ))}
              </div>
            </div>
          )}

          {tab === 'effects' && (
            <div className="space-y-3">
              <div className="space-y-1.5">
                <div className="text-[10px] font-bold uppercase tracking-wider text-slate-400">Visual Color LUTs</div>
                <div className="grid grid-cols-2 gap-1.5">
                  {LUT_SWATCHES.map((lut) => {
                    const active = selectedClip?.lut_preset === lut.id;
                    return (
                      <button
                        key={lut.id}
                        disabled={!selectedClip}
                        onClick={() => onSelectClipPatch({ lut_preset: lut.id })}
                        className={`overflow-hidden rounded-lg border text-left transition disabled:opacity-40 ${
                          active ? 'border-blue-500 ring-1 ring-blue-500/50' : 'border-white/[0.08] bg-[#141923] hover:border-white/20'
                        }`}
                      >
                        <div className="h-11 w-full overflow-hidden bg-gradient-to-br from-slate-800 to-slate-950">
                          {thumbPreviewUrl ? (
                            <img src={thumbPreviewUrl} alt={lut.name} style={{ filter: LUT_CSS[lut.id] || undefined }} className="h-full w-full object-cover" />
                          ) : (
                            <div
                              className="h-full w-full bg-gradient-to-tr from-blue-900 via-amber-700 to-rose-700"
                              style={{ filter: LUT_CSS[lut.id] || undefined }}
                            />
                          )}
                        </div>
                        <div className={`px-2 py-1 text-[10px] font-semibold ${active ? 'bg-blue-600/25 text-white' : 'text-slate-300'}`}>
                          {lut.name}
                        </div>
                      </button>
                    );
                  })}
                </div>
              </div>

              <div className="space-y-1.5">
                <div className="text-[10px] font-bold uppercase tracking-wider text-slate-400">Dynamic Camera Zoom</div>
                <div className="grid grid-cols-2 gap-1.5">
                  {[
                    { id: 'none', name: 'Static Frame' },
                    { id: 'subtle', name: 'Subtle Push' },
                    { id: 'slow_push', name: 'Slow Cinema' },
                    { id: 'punch_in', name: 'Punch In' },
                    { id: 'zoom_out', name: 'Zoom Out' },
                  ].map((z) => (
                    <button
                      key={z.id}
                      disabled={!selectedClip}
                      onClick={() => onSelectClipPatch({ zoom_effect: z.id as any })}
                      className={`rounded-lg border px-2 py-1.5 text-left text-[10px] font-medium disabled:opacity-40 ${
                        selectedClip?.zoom_effect === z.id
                          ? 'border-blue-500 bg-blue-600/20 text-white'
                          : 'border-white/[0.07] bg-[#141923] text-slate-300'
                      }`}
                    >
                      {z.name}
                    </button>
                  ))}
                </div>
              </div>

              <div className="border-t border-white/[0.07] pt-2.5">
                <StudioButton variant="ai" size="sm" className="w-full" disabled={polishing} onClick={onProPolish}>
                  <Sparkles className="h-3.5 w-3.5" /> {polishing ? 'Applying Pro Polish...' : 'One-Click Pro Polish'}
                </StudioButton>
              </div>
            </div>
          )}

          {tab === 'templates' && (
            <div className="space-y-2">
              {styles.map((s) => (
                <div key={s.id} className="studio-well space-y-1.5 rounded-xl p-2.5">
                  <div className="text-[11px] font-semibold text-white">{s.name}</div>
                  <div className="text-[10px] text-slate-400">
                    {s.ai_profile.color_mood} • {s.ai_profile.zoom_pattern} • {s.ai_profile.subtitle_style}
                  </div>
                  <StudioButton variant="primary" size="xs" className="w-full" onClick={() => onApplyStyleProfile(s.id)}>
                    Apply Style Template
                  </StudioButton>
                </div>
              ))}
              {styles.length === 0 && (
                <div className="rounded-xl border border-dashed border-white/10 p-5 text-center text-[11px] text-slate-500">
                  Create creator templates in the Templates tab to apply 1-click styles here.
                </div>
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  );
};
