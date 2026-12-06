import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  Check,
  Download,
  Edit3,
  Eye,
  FileText,
  Film,
  Layers,
  Plus,
  Redo2,
  Save,
  Sparkles,
  Undo2,
  Wand2,
} from 'lucide-react';
import { CustomAssetRecord, JobRecord, ProjectRecord, StyleProfile, TimelineClip, TimelineState, TimelineTrack, VideoRecord } from '../types';
import { api, apiUrl, browserSupportsMp4Codec } from '../api/client';
import { JobProgressBanner } from '../components/JobProgressBanner';
import { StudioProcessModal } from '../components/StudioProcessModal';
import { TranscriptEditorModal } from '../components/TranscriptEditorModal';
import { EditorAutoPilotModal } from '../components/editor/EditorAutoPilotModal';
import { StatusPill, StudioButton } from '../components/ui/StudioUI';
import { clipDuration, computeClipLiveStyle } from '../utils/previewEffects';
import { ActiveCanvasOverlay, CanvasOverlayStage, TranscriptSegment } from '../components/editor/CanvasOverlayStage';
import { ExternalDragPayload, TimelineDock } from '../components/editor/TimelineDock';
import { EditorLeftBin } from '../components/editor/EditorLeftBin';
import { EditorInspectorPanel, RightInspectorTab } from '../components/editor/EditorInspectorPanel';

interface TimelineEditorPageProps {
  videos: VideoRecord[];
  initialVideo?: VideoRecord | null;
  initialProjectId?: string | null;
  onOpenNewWizard?: () => void;
  onGoExport: (projectId: string) => void;
  onProjectsChanged?: () => void;
  onNotify: (msg: string, type?: 'ok' | 'err') => void;
}

export const TimelineEditorPage: React.FC<TimelineEditorPageProps> = ({
  videos,
  initialVideo,
  initialProjectId,
  onOpenNewWizard,
  onGoExport,
  onProjectsChanged,
  onNotify,
}) => {
  const [projects, setProjects] = useState<ProjectRecord[]>([]);
  const [styles, setStyles] = useState<StyleProfile[]>([]);
  const [project, setProject] = useState<ProjectRecord | null>(null);
  const [timeline, setTimeline] = useState<TimelineState | null>(null);
  const [selectedClipId, setSelectedClipId] = useState<string | null>(null);

  const [renamingProj, setRenamingProj] = useState(false);
  const [renameDraft, setRenameDraft] = useState('');
  const [newProjName, setNewProjName] = useState('');
  const [sourceVidId, setSourceVidId] = useState(initialVideo?.id || '');

  const [playhead, setPlayhead] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [zoomPxPerSec, setZoomPxPerSec] = useState(32);
  const [toolMode, setToolMode] = useState<'select' | 'razor'>('select');
  const [rightTab, setRightTab] = useState<RightInspectorTab>('clip');
  const [saveState, setSaveState] = useState<'saved' | 'saving'>('saved');

  const [showAutoPilotModal, setShowAutoPilotModal] = useState(false);
  const [beforeAfterRaw, setBeforeAfterRaw] = useState(false);
  const [snapEnabled, setSnapEnabled] = useState(true);
  const [rippleMode, setRippleMode] = useState(true);
  const [leftWidthPx, setLeftWidthPx] = useState(306);
  const [timelineHeightPx, setTimelineHeightPx] = useState(235);
  const [hiddenTracks, setHiddenTracks] = useState<Record<string, boolean>>({});
  const [directorAssets, setDirectorAssets] = useState<CustomAssetRecord[]>([]);
  const [subtitleSegments, setSubtitleSegments] = useState<TranscriptSegment[]>([]);
  const [draggingExternalAsset, setDraggingExternalAsset] = useState<ExternalDragPayload>(null);

  const [monitorMode, setMonitorMode] = useState<'live' | 'rendered'>('live');
  const [renderedPreviewUrl, setRenderedPreviewUrl] = useState<string | null>(null);
  const [renderingPreview, setRenderingPreview] = useState(false);
  const [exportResolution, setExportResolution] = useState<'1080p' | '2k' | 'shorts_1080p' | 'shorts_2k'>('1080p');
  const [renderJob, setRenderJob] = useState<JobRecord | null>(null);
  const [showProcessModal, setShowProcessModal] = useState(false);
  const [polishing, setPolishing] = useState(false);
  const [showSafeZone, setShowSafeZone] = useState(false);
  const [showTranscriptEditor, setShowTranscriptEditor] = useState(false);
  const [sfxItems, setSfxItems] = useState<Array<{ id: string; label: string; filename: string; role: string; path: string }>>([]);

  const [useWebmProxy, setUseWebmProxy] = useState(false);
  const [proxyBucketOffset, setProxyBucketOffset] = useState(0);
  const [loadingProxy, setLoadingProxy] = useState(false);
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const brollVideoRef = useRef<HTMLVideoElement | null>(null);
  const pendingSeekSourceRef = useRef<number | null>(null);
  const resumePlayAfterLoadRef = useRef(false);
  const prevAudioPlayheadRef = useRef<number>(-1);
  const firedSfxIdsRef = useRef<Set<string>>(new Set());
  const bgmAudioRef = useRef<HTMLAudioElement | null>(null);
  const bgmSrcRef = useRef<string>('');

  const loadProjects = async () => {
    const [res, sRes, sfxRes] = await Promise.all([
      api.listProjects(),
      api.listStyles().catch(() => ({ styles: [] })),
      api.sfxPack().catch(() => ({ sfx: [] })),
    ]);
    setProjects(res.projects);
    setStyles(sRes.styles || []);
    setSfxItems(sfxRes.sfx || []);
    if (initialProjectId) {
      const explicitProj = res.projects.find((p: ProjectRecord) => p.id === initialProjectId);
      if (explicitProj) {
        setProject(explicitProj);
        setTimeline(explicitProj.timeline);
        setSelectedClipId(explicitProj.timeline?.clips?.[0]?.id || null);
        return;
      }
    }
    if (initialVideo) {
      const existing = res.projects.find((p: ProjectRecord) => p.source_video_id === initialVideo.id);
      if (existing) {
        setProject(existing);
        setTimeline(existing.timeline);
        setSelectedClipId(existing.timeline?.clips?.[0]?.id || null);
        return;
      }
      const created = await api.createProject({
        name: `${initialVideo.title} Edit`,
        mode: 'manual',
        source_video_id: initialVideo.id,
      });
      setProjects([created, ...res.projects]);
      setProject(created);
      setTimeline(created.timeline);
      setSelectedClipId(created.timeline?.clips?.[0]?.id || null);
      return;
    }
    if (!project && res.projects.length > 0) {
      setProject(res.projects[0]);
      setTimeline(res.projects[0].timeline);
      setSelectedClipId(res.projects[0].timeline?.clips?.[0]?.id || null);
    }
  };

  useEffect(() => {
    loadProjects();
  }, [initialVideo?.id, initialProjectId]);

  useEffect(() => {
    if (initialVideo) setSourceVidId(initialVideo.id);
  }, [initialVideo]);

  useEffect(() => {
    if (!project?.id) return;
    api.directorListAssets({ project_id: project.id }).then((r) => setDirectorAssets(r.assets || [])).catch(() => {});
  }, [project?.id]);

  const selectedClip = timeline?.clips.find((c) => c.id === selectedClipId) || null;

  const orderedVideoClips = useMemo(() => {
    if (!timeline) return [];
    return timeline.clips
      .filter((c) => c.track_id === 'v1' || c.clip_type === 'video')
      .slice()
      .sort((a, b) => a.timeline_start - b.timeline_start);
  }, [timeline]);

  const orderedBrollClips = useMemo(() => {
    if (!timeline) return [];
    const v2Track = timeline.tracks.find((t) => t.id === 'v2');
    if (v2Track?.muted) return [];
    return timeline.clips
      .filter((c) => c.track_id === 'v2' || c.clip_type === 'broll')
      .slice()
      .sort((a, b) => a.timeline_start - b.timeline_start);
  }, [timeline]);

  const orderedTextClips = useMemo(() => {
    if (!timeline) return [];
    const subTrack = timeline.tracks.find((t) => t.id === 's1');
    if (subTrack?.muted) return [];
    return timeline.clips.filter((c) => c.clip_type === 'text');
  }, [timeline]);

  const activeVideoClip = useMemo(() => {
    if (orderedVideoClips.length === 0) return null;
    // Prefer latest overlapping transition clip only after prior clip ends cleanly at playhead
    const exactMatch =
      orderedVideoClips
        .slice()
        .reverse()
        .find((c) => playhead >= c.timeline_start && playhead < c.timeline_start + clipDuration(c) - 0.001) ||
      orderedVideoClips.find((c) => playhead <= c.timeline_start + clipDuration(c));
    return (
      exactMatch ||
      (selectedClip && (selectedClip.track_id === 'v1' || selectedClip.clip_type === 'video') ? selectedClip : orderedVideoClips[0] || null)
    );
  }, [orderedVideoClips, playhead, selectedClip]);

  const previewClip = activeVideoClip || (selectedClip?.clip_type === 'video' ? selectedClip : orderedVideoClips[0] || selectedClip);
  const previewVideoObj = useMemo(() => {
    const candId = previewClip?.video_id || project?.source_video_id;
    const byId = candId ? videos.find((v) => v.id === candId) : undefined;
    if (byId) return byId;
    if (previewClip?.source_path) {
      const fname = previewClip.source_path.split(/[\\/]/).pop()?.toLowerCase();
      return (
        videos.find((v) => v.file_path === previewClip.source_path) ||
        (fname ? videos.find((v) => v.file_path.split(/[\\/]/).pop()?.toLowerCase() === fname) : undefined) ||
        videos[0]
      );
    }
    return videos[0];
  }, [previewClip?.video_id, previewClip?.source_path, project?.source_video_id, videos]);
  const previewVideoId = previewVideoObj?.id;

  // Load real Whisper transcript segments for Live Captions preview & Inline Captions tab
  useEffect(() => {
    const vidId = project?.source_video_id || previewVideoId;
    if (!vidId) {
      setSubtitleSegments([]);
      return;
    }
    api
      .getTranscript(vidId)
      .then((res) => setSubtitleSegments(res.segments || []))
      .catch(() => setSubtitleSegments([]));
  }, [project?.source_video_id, previewVideoId, showTranscriptEditor]);

  const totalTimelineDuration = useMemo(
    () => Math.max(12, ...(timeline?.clips.map((c) => c.timeline_start + clipDuration(c)) || [12])),
    [timeline]
  );

  const commitTimeline = async (nextTl: TimelineState) => {
    if (!project) return;
    setTimeline(nextTl);
    setSaveState('saving');
    try {
      const updated = await api.updateTimeline(project.id, nextTl);
      setProject(updated);
      setTimeline(updated.timeline);
      setSaveState('saved');
    } catch (e: any) {
      setSaveState('saved');
      onNotify(e.message, 'err');
    }
  };

  const handleUndo = async () => {
    if (!project) return;
    const res = await api.undoTimeline(project.id);
    setProject(res);
    setTimeline(res.timeline);
  };

  const handleRedo = async () => {
    if (!project) return;
    const res = await api.redoTimeline(project.id);
    setProject(res);
    setTimeline(res.timeline);
  };

  const updateClipLocalOrCommit = (clipId: string, patch: Partial<TimelineClip>, commit = true) => {
    if (!timeline) return;
    const nextTl: TimelineState = {
      ...timeline,
      clips: timeline.clips.map((c) => (c.id === clipId ? { ...c, ...patch } : c)),
    };
    if (commit) commitTimeline(nextTl);
    else setTimeline(nextTl);
  };

  const activeTitles = useMemo(() => {
    if (!timeline) return [];
    const mutedIds = new Set(timeline.tracks.filter((t) => t.muted).map((t) => t.id));
    return timeline.clips.filter(
      (c) =>
        !mutedIds.has(c.track_id) &&
        c.clip_type === 'text' &&
        playhead >= c.timeline_start &&
        playhead <= c.timeline_start + clipDuration(c)
    );
  }, [timeline, playhead]);

  const activeOverlays = useMemo<ActiveCanvasOverlay[]>(() => {
    if (!timeline) return [];
    const mutedIds = new Set(timeline.tracks.filter((t) => t.muted).map((t) => t.id));
    const trackIdx = new Map(timeline.tracks.map((t, idx) => [t.id, idx]));
    const matches = timeline.clips
      .filter(
        (c) =>
          !mutedIds.has(c.track_id) &&
          (c.track_id !== 'v1' &&
            (['broll', 'pip', 'overlay', 'sticker', 'logo', 'motion_gfx'].includes(c.clip_type) ||
              (c.clip_type === 'video' && c.track_id !== 'v1'))) &&
          playhead >= c.timeline_start &&
          playhead <= c.timeline_start + clipDuration(c)
      )
      .sort((a, b) => (trackIdx.get(a.track_id) ?? 99) - (trackIdx.get(b.track_id) ?? 99));

    return matches.map((c) => {
      const ovVid = c.video_id ? videos.find((v) => v.id === c.video_id) : undefined;
      const useProxy = ovVid ? !browserSupportsMp4Codec(ovVid.codec || 'h264') : false;
      const isImage = Boolean(c.source_path && /\.(png|jpe?g|webp|svg)$/i.test(c.source_path));
      const src = c.video_id
        ? apiUrl(`/api/library/videos/${c.video_id}/${useProxy ? 'preview-webm' : 'stream'}`)
        : c.source_path
          ? api.brollAssetUrl(c.source_path)
          : '';
      return { clip: c, src, isImage };
    });
  }, [timeline, playhead, videos]);

  const activeBroll = activeOverlays.length ? activeOverlays[activeOverlays.length - 1].clip : null;

  // Live SFX & BGM audio playback synchronized to NLE playhead in Live Monitor mode
  useEffect(() => {
    const stopBgm = () => {
      if (bgmAudioRef.current) {
        bgmAudioRef.current.pause();
      }
    };

    if (!playing || monitorMode !== 'live' || !timeline || beforeAfterRaw) {
      stopBgm();
      if (!playing) {
        prevAudioPlayheadRef.current = playhead;
        firedSfxIdsRef.current.clear();
      }
      return;
    }

    const mutedIds = new Set(timeline.tracks.filter((t) => t.muted).map((t) => t.id));
    const audioClips = timeline.clips.filter(
      (c) => (c.clip_type === 'audio' || c.clip_type === 'voiceover') && !mutedIds.has(c.track_id) && c.source_path
    );
    const prevT = prevAudioPlayheadRef.current;
    prevAudioPlayheadRef.current = playhead;
    if (prevT < 0 || Math.abs(playhead - prevT) > 0.75) {
      firedSfxIdsRef.current.clear();
    }

    const isBgmClip = (c: TimelineClip) =>
      Boolean(
        c.audio_fx?.category === 'bgm' ||
          c.track_id.startsWith('a3') ||
          c.source_end - c.source_start >= 6.0 ||
          /bgm|ambient|pad|music|bed/i.test(c.label || '')
      );

    // 1. Background music loop
    const activeBgm = audioClips.find((c) => isBgmClip(c) && playhead >= c.timeline_start - 0.05);
    if (activeBgm) {
      const srcUrl = activeBgm.video_id
        ? apiUrl(`/api/library/videos/${activeBgm.video_id}/stream`)
        : api.brollAssetUrl(activeBgm.source_path);
      if (!bgmAudioRef.current || bgmSrcRef.current !== srcUrl) {
        stopBgm();
        const aud = new Audio(srcUrl);
        aud.loop = true;
        bgmAudioRef.current = aud;
        bgmSrcRef.current = srcUrl;
      }
      const bgmEl = bgmAudioRef.current;
      bgmEl.volume = Math.max(0.02, Math.min(0.55, Number(activeBgm.volume ?? 0.22)));
      if (bgmEl.paused) bgmEl.play().catch(() => {});
    } else {
      stopBgm();
    }

    // 2. Discrete transition / hook SFX triggers
    for (const sfxClip of audioClips) {
      if (isBgmClip(sfxClip)) continue;
      const tHit = Math.max(0, sfxClip.timeline_start);
      const justStarted = playhead >= tHit - 0.03 && playhead <= tHit + 0.28 && !firedSfxIdsRef.current.has(sfxClip.id);
      if (justStarted) {
        firedSfxIdsRef.current.add(sfxClip.id);
        const sfxUrl = sfxClip.video_id
          ? apiUrl(`/api/library/videos/${sfxClip.video_id}/stream`)
          : api.brollAssetUrl(sfxClip.source_path);
        const sfxEl = new Audio(sfxUrl);
        sfxEl.volume = Math.max(0.05, Math.min(1.0, Number(sfxClip.volume ?? 0.8)));
        if (sfxClip.source_start > 0.02) sfxEl.currentTime = sfxClip.source_start;
        sfxEl.play().catch(() => {});
      }
    }
  }, [playing, playhead, monitorMode, timeline, beforeAfterRaw]);

  useEffect(() => {
    return () => {
      if (bgmAudioRef.current) {
        bgmAudioRef.current.pause();
        bgmAudioRef.current = null;
      }
    };
  }, []);

  useEffect(() => {
    if (timeline?.aspect_ratio === '9:16') {
      setExportResolution((prev) => (prev.startsWith('shorts_') ? prev : 'shorts_1080p'));
    } else if (timeline?.aspect_ratio === '16:9') {
      setExportResolution((prev) => (prev.startsWith('shorts_') ? '1080p' : prev));
    }
  }, [timeline?.aspect_ratio]);

  useEffect(() => {
    if (!previewVideoId) return;
    const vid = document.createElement('video');
    const codec = (previewVideoObj?.codec || '').toLowerCase();
    const h264Ok = Boolean(vid.canPlayType('video/mp4; codecs="avc1.42E01E"'));
    const hevcOk = Boolean(
      vid.canPlayType('video/mp4; codecs="hvc1.1.6.L93.B0"') || vid.canPlayType('video/mp4; codecs="hev1.1.6.L93.B0"')
    );
    const nativeOk = h264Ok && (!codec.includes('hevc') && !codec.includes('h265') ? true : hevcOk);
    setUseWebmProxy(!nativeOk);
    setLoadingProxy(!nativeOk);
  }, [previewVideoId, previewVideoObj?.codec]);

  const isLongWebmProxy = useWebmProxy && (previewVideoObj?.duration || 0) > 80;
  const computeBucketForSource = (srcTime: number): number => (!isLongWebmProxy ? 0 : Math.floor(Math.max(0, srcTime) / 60) * 60);

  useEffect(() => {
    const firstClip = orderedVideoClips[0];
    if (!firstClip) {
      setProxyBucketOffset(0);
      pendingSeekSourceRef.current = null;
      return;
    }
    const initSrc = firstClip.source_start || 0;
    pendingSeekSourceRef.current = initSrc;
    setProxyBucketOffset(isLongWebmProxy ? Math.floor(Math.max(0, initSrc) / 60) * 60 : 0);
  }, [project?.id, isLongWebmProxy]);

  const liveVideoSrc = previewVideoId
    ? apiUrl(
        useWebmProxy
          ? proxyBucketOffset > 0
            ? `/api/library/videos/${previewVideoId}/preview-webm?start=${proxyBucketOffset}`
            : `/api/library/videos/${previewVideoId}/preview-webm`
          : `/api/library/videos/${previewVideoId}/stream`
      )
    : '';

  const monitorSrc = monitorMode === 'rendered' && renderedPreviewUrl ? renderedPreviewUrl : liveVideoSrc;

  const liveVideoStyle = useMemo<React.CSSProperties>(() => {
    if (monitorMode === 'rendered' || !previewClip) return {};
    return computeClipLiveStyle(previewClip, playhead);
  }, [monitorMode, previewClip, playhead]);

  useEffect(() => {
    const v = videoRef.current;
    if (!v || monitorMode !== 'live' || !previewClip || playing || v.readyState < 1) return;
    const expectedSourceT = previewClip.source_start + Math.max(0, playhead - previewClip.timeline_start) * Math.max(previewClip.speed || 1, 0.25);
    if (isLongWebmProxy && (expectedSourceT < proxyBucketOffset || expectedSourceT >= proxyBucketOffset + 59.0)) {
      pendingSeekSourceRef.current = expectedSourceT;
      setProxyBucketOffset(computeBucketForSource(expectedSourceT));
      return;
    }
    const localTarget = Math.max(0, expectedSourceT - proxyBucketOffset);
    if (Math.abs(v.currentTime - localTarget) > 0.28) v.currentTime = localTarget;
  }, [monitorMode, previewClip?.id, previewClip?.source_start, proxyBucketOffset, isLongWebmProxy, playing]);

  useEffect(() => {
    const bv = brollVideoRef.current;
    if (!bv || !activeBroll || monitorMode !== 'live') return;
    const target = activeBroll.source_start + Math.max(0, playhead - activeBroll.timeline_start) * Math.max(activeBroll.speed || 1, 0.25);
    if (bv.readyState >= 1 && Math.abs(bv.currentTime - target) > 0.35) bv.currentTime = Math.max(0, target);
    if (playing && bv.paused) bv.play().catch(() => {});
    else if (!playing && !bv.paused) bv.pause();
  }, [activeBroll?.id, playhead, playing, monitorMode]);

  const seekPlayhead = (targetTime: number) => {
    const clamped = Math.max(0, Math.min(totalTimelineDuration, targetTime));
    setPlayhead(clamped);
    const v = videoRef.current;
    if (!v) return;
    if (monitorMode === 'rendered') {
      v.currentTime = clamped;
      return;
    }
    const hit = orderedVideoClips.find((c) => clamped >= c.timeline_start && clamped <= c.timeline_start + clipDuration(c)) || orderedVideoClips[0];
    const targetSrcTime = hit ? hit.source_start + Math.max(0, clamped - hit.timeline_start) * Math.max(hit.speed || 1, 0.25) : clamped;
    if (isLongWebmProxy && (targetSrcTime < proxyBucketOffset || targetSrcTime >= proxyBucketOffset + 59.0)) {
      pendingSeekSourceRef.current = targetSrcTime;
      resumePlayAfterLoadRef.current = !v.paused;
      setProxyBucketOffset(computeBucketForSource(targetSrcTime));
      return;
    }
    v.currentTime = Math.max(0, targetSrcTime - proxyBucketOffset);
  };

  const seekPlayheadFromSourceTime = (sourceSec: number) => {
    const match = orderedVideoClips.find((c) => sourceSec >= c.source_start - 0.1 && sourceSec <= c.source_end + 0.1);
    if (match) {
      const tlTime = match.timeline_start + Math.max(0, sourceSec - match.source_start) / Math.max(0.25, match.speed || 1);
      seekPlayhead(tlTime);
    } else {
      seekPlayhead(sourceSec);
    }
  };

  const stepFrame = (delta: number) => {
    const v = videoRef.current;
    if (!v) return;
    v.pause();
    setPlaying(false);
    const step = 1 / Math.max(timeline?.fps || 30, 1);
    seekPlayhead(Math.max(0, playhead + delta * step));
  };

  const splitClipAtTime = (clipId: string, timelineSec: number) => {
    if (!timeline) return;
    const target = timeline.clips.find((c) => c.id === clipId);
    if (!target) return;
    const dur = clipDuration(target);
    const localOffset = timelineSec - target.timeline_start;
    if (localOffset <= 0.18 || localOffset >= dur - 0.18) {
      onNotify('Click/place playhead inside clip (at least 0.2s from edges) to split.', 'err');
      return;
    }
    const splitSrcTime = target.source_start + localOffset * target.speed;
    const left: TimelineClip = { ...target, source_end: Number(splitSrcTime.toFixed(3)) };
    const right: TimelineClip = {
      ...target,
      id: `clip_${Math.random().toString(16).slice(2, 10)}`,
      label: `${target.label} (Part 2)`,
      source_start: Number(splitSrcTime.toFixed(3)),
      timeline_start: Number((target.timeline_start + localOffset).toFixed(3)),
    };
    commitTimeline({ ...timeline, clips: timeline.clips.flatMap((c) => (c.id === clipId ? [left, right] : [c])) });
    onNotify('Split clip cleanly.');
  };

  const deleteClipById = (clipId: string) => {
    if (!timeline) return;
    const target = timeline.clips.find((c) => c.id === clipId);
    if (!target) return;
    const removedDur = clipDuration(target);
    const nextClips = timeline.clips
      .filter((c) => c.id !== clipId)
      .map((c) =>
        rippleMode && c.track_id === target.track_id && c.timeline_start > target.timeline_start
          ? { ...c, timeline_start: Math.max(0, Number((c.timeline_start - removedDur).toFixed(3))) }
          : c
      );
    commitTimeline({ ...timeline, clips: nextClips });
    setSelectedClipId(nextClips[0]?.id || null);
    onNotify(rippleMode ? 'Ripple-deleted clip & closed gap.' : 'Deleted clip.');
  };

  const duplicateClip = (orig: TimelineClip) => {
    if (!timeline) return;
    const dup: TimelineClip = {
      ...orig,
      id: `dup_${Math.random().toString(16).slice(2, 9)}`,
      label: `${orig.label} (Copy)`,
      timeline_start: Number((orig.timeline_start + clipDuration(orig)).toFixed(2)),
    };
    commitTimeline({ ...timeline, clips: [...timeline.clips, dup] });
    setSelectedClipId(dup.id);
    onNotify(`Duplicated "${orig.label}".`);
  };

  const trimSelectedEdgeToPlayhead = (edge: 'in' | 'out') => {
    if (!selectedClip) return;
    const speed = Math.max(0.25, selectedClip.speed || 1);
    const delta = playhead - selectedClip.timeline_start;
    if (edge === 'in') {
      if (delta <= 0.1 || delta >= clipDuration(selectedClip) - 0.25) return;
      const nextSrcStart = Number((selectedClip.source_start + delta * speed).toFixed(2));
      updateClipLocalOrCommit(selectedClip.id, { source_start: nextSrcStart, timeline_start: Number(playhead.toFixed(2)) }, true);
      onNotify('Trimmed clip In edge to playhead.');
    } else {
      if (delta <= 0.25 || delta >= clipDuration(selectedClip) - 0.05) return;
      const nextSrcEnd = Number((selectedClip.source_start + delta * speed).toFixed(2));
      updateClipLocalOrCommit(selectedClip.id, { source_end: nextSrcEnd }, true);
      onNotify('Trimmed clip Out edge to playhead.');
    }
  };

  const mergeWithNext = () => {
    if (!timeline || !selectedClip) return;
    const sameTrack = timeline.clips.filter((c) => c.track_id === selectedClip.track_id).sort((a, b) => a.timeline_start - b.timeline_start);
    const idx = sameTrack.findIndex((c) => c.id === selectedClip.id);
    if (idx < 0 || idx === sameTrack.length - 1) return onNotify('Select a clip followed by another on the same track.', 'err');
    const nextClip = sameTrack[idx + 1];
    if (nextClip.source_path !== selectedClip.source_path) return onNotify('Merge works on adjacent clips from same source.', 'err');
    const merged: TimelineClip = { ...selectedClip, source_end: Math.max(selectedClip.source_end, nextClip.source_end) };
    commitTimeline({
      ...timeline,
      clips: timeline.clips.filter((c) => c.id !== nextClip.id).map((c) => (c.id === selectedClip.id ? merged : c)),
    });
    onNotify('Merged adjacent clips.');
  };

  // Global desktop NLE keyboard shortcuts
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement | null)?.tagName;
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return;
      if (e.code === 'Space' || ((e.key === 'k' || e.key === 'K') && !e.ctrlKey && !e.metaKey)) {
        e.preventDefault();
        const v = videoRef.current;
        if (v) {
          if (v.paused) v.play().catch(() => {});
          else v.pause();
        }
      } else if ((e.key === 'j' || e.key === 'J') && !e.ctrlKey && !e.metaKey) {
        const v = videoRef.current;
        if (v) v.playbackRate = Math.max(0.5, Number((v.playbackRate - 0.25).toFixed(2)));
      } else if ((e.key === 'l' || e.key === 'L') && !e.ctrlKey && !e.metaKey) {
        const v = videoRef.current;
        if (v) v.playbackRate = Math.min(2.0, Number((v.playbackRate + 0.25).toFixed(2)));
      } else if ((e.key === 'v' || e.key === 'V') && !e.ctrlKey && !e.metaKey) {
        setToolMode('select');
      } else if ((e.key === 'c' || e.key === 'C') && !e.ctrlKey && !e.metaKey) {
        setToolMode('razor');
      } else if (e.key === 'ArrowLeft') {
        e.preventDefault();
        stepFrame(-1);
      } else if (e.key === 'ArrowRight') {
        e.preventDefault();
        stepFrame(1);
      } else if ((e.key === 's' || e.key === 'S') && !e.ctrlKey && !e.metaKey && selectedClip) {
        e.preventDefault();
        splitClipAtTime(selectedClip.id, playhead);
      } else if ((e.key === 'i' || e.key === 'I') && !e.ctrlKey && !e.metaKey && selectedClip) {
        e.preventDefault();
        trimSelectedEdgeToPlayhead('in');
      } else if ((e.key === 'o' || e.key === 'O') && !e.ctrlKey && !e.metaKey && selectedClip) {
        e.preventDefault();
        trimSelectedEdgeToPlayhead('out');
      } else if ((e.key === 'g' || e.key === 'G') && !e.ctrlKey && !e.metaKey) {
        setShowSafeZone((s) => !s);
      } else if ((e.key === 'b' || e.key === 'B') && !e.ctrlKey && !e.metaKey) {
        setBeforeAfterRaw((b) => !b);
      } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'd' && selectedClip) {
        e.preventDefault();
        duplicateClip(selectedClip);
      } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'z') {
        e.preventDefault();
        if (e.shiftKey) handleRedo();
        else handleUndo();
      } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'y') {
        e.preventDefault();
        handleRedo();
      } else if (e.key === 'Delete' && selectedClipId) {
        e.preventDefault();
        deleteClipById(selectedClipId);
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  });

  const handleCreateProject = async () => {
    const name = newProjName.trim() || (initialVideo ? `${initialVideo.title} Edit` : `Project ${projects.length + 1}`);
    try {
      const created = await api.createProject({ name, mode: 'manual', source_video_id: sourceVidId || null });
      setProjects((prev) => [created, ...prev]);
      setProject(created);
      setTimeline(created.timeline);
      setSelectedClipId(created.timeline?.clips?.[0]?.id || null);
      setRenderedPreviewUrl(null);
      setMonitorMode('live');
      setNewProjName('');
      onProjectsChanged?.();
      onNotify(`Created timeline project '${created.name}'.`);
    } catch (e: any) {
      onNotify(e.message, 'err');
    }
  };

  const handleCommitRename = async () => {
    if (!project || !renameDraft.trim()) {
      setRenamingProj(false);
      return;
    }
    try {
      const updated = await api.renameProject(project.id, renameDraft.trim());
      setProject(updated);
      setProjects((prev) => prev.map((p) => (p.id === updated.id ? updated : p)));
      setRenamingProj(false);
      onProjectsChanged?.();
      onNotify(`Renamed project to "${updated.name}".`);
    } catch (e: any) {
      onNotify(e.message, 'err');
    }
  };

  const setAspectRatio = (aspect: '16:9' | '9:16' | '1:1' | '4:5') => {
    if (!timeline) return;
    const dims =
      aspect === '9:16'
        ? { width: 1080, height: 1920 }
        : aspect === '1:1'
          ? { width: 1080, height: 1080 }
          : aspect === '4:5'
            ? { width: 1080, height: 1350 }
            : { width: 1920, height: 1080 };
    const nextTargetDur =
      aspect === '9:16'
        ? ([15, 30, 40, 60].includes(Number(timeline.target_duration_sec)) ? Number(timeline.target_duration_sec) : 30)
        : null;
    commitTimeline({ ...timeline, aspect_ratio: aspect, ...dims, target_duration_sec: nextTargetDur });
    setExportResolution(aspect === '9:16' ? 'shorts_1080p' : '1080p');
    if (aspect === '9:16' && totalTimelineDuration > 60.5) {
      onNotify(`Switched to 9:16 Short (${nextTargetDur}s, max 60s). Click "Cap ${nextTargetDur}s" or run AI AutoPilot to pick the best highlight.`);
    }
  };

  const capTimelineToShortLimit = (maxSec: 15 | 30 | 40 | 60) => {
    if (!timeline) return;
    const v1Clips = timeline.clips
      .filter((c) => c.track_id === 'v1')
      .sort((a, b) => a.timeline_start - b.timeline_start);
    let acc = 0;
    const keptV1: TimelineClip[] = [];
    for (const c of v1Clips) {
      if (acc >= maxSec - 0.05) break;
      const spd = Math.max(0.25, c.speed || 1);
      const dur = clipDuration(c);
      const rem = maxSec - acc;
      if (dur > rem + 0.05) {
        keptV1.push({ ...c, timeline_start: Number(acc.toFixed(3)), source_end: Number((c.source_start + rem * spd).toFixed(3)) });
        acc += rem;
        break;
      }
      keptV1.push({ ...c, timeline_start: Number(acc.toFixed(3)) });
      acc += dur;
    }
    const nonV1 = timeline.clips.filter((c) => c.track_id !== 'v1' && c.timeline_start < maxSec - 0.1).map((c) => {
      const endPos = c.timeline_start + clipDuration(c);
      if (endPos <= maxSec) return c;
      const spd = Math.max(0.25, c.speed || 1);
      return { ...c, source_end: Number((c.source_start + Math.max(0.3, (maxSec - c.timeline_start) * spd)).toFixed(3)) };
    });
    commitTimeline({ ...timeline, target_duration_sec: maxSec, clips: [...keptV1, ...nonV1] });
    onNotify(`Capped 9:16 Short timeline to ${maxSec}s cleanly!`);
  };

  const addClipFromLibrary = (vidId: string, trackId = 'v1', atSec?: number) => {
    if (!timeline) return;
    const v = videos.find((x) => x.id === vidId);
    if (!v) return;
    const trackClips = timeline.clips.filter((c) => c.track_id === trackId);
    const endTime = atSec ?? trackClips.reduce((acc, c) => Math.max(acc, c.timeline_start + clipDuration(c)), 0);
    const cType = trackId === 'v2' ? 'broll' : trackId.startsWith('a') ? 'audio' : trackId.includes('pip') ? 'pip' : 'video';
    const newClip: TimelineClip = {
      id: `clip_${Math.random().toString(16).slice(2, 10)}`,
      track_id: trackId,
      source_path: v.file_path,
      video_id: v.id,
      label: v.title,
      clip_type: cType,
      source_start: 0,
      source_end: Math.max(1, Number((v.duration || 5).toFixed(3))),
      timeline_start: Number(endTime.toFixed(3)),
      speed: 1,
      volume: trackId.startsWith('a') ? 0.25 : 1,
      transition_in: trackId === 'v1' && trackClips.length > 0 ? 'crossfade' : 'none',
      transition_duration: 0.4,
      color: { brightness: 0, contrast: 1, saturation: 1, gamma: 1, blur: 0, glow: 0 },
      lut_preset: 'none',
      keyframes: [],
      zoom_effect: 'none',
    };
    commitTimeline({ ...timeline, clips: [...timeline.clips, newClip] });
    setSelectedClipId(newClip.id);
    onNotify(`Added '${v.title}' to ${trackId.toUpperCase()}.`);
  };

  const addCustomAssetToTimeline = (asset: CustomAssetRecord, preferredTrack?: string, atSec?: number) => {
    if (!timeline) return;
    const isAudio = asset.mime_type.startsWith('audio/') || asset.category === 'sound_effect' || asset.category === 'bgm';
    const isImage = asset.mime_type.startsWith('image/');
    const targetTrack =
      preferredTrack ||
      (isAudio ? (asset.category === 'bgm' ? 'a3_bgm' : 'a2') : asset.category === 'pip_media' || asset.category === 'logo_brand' ? 'v3_pip_img' : 'v2');
    const cType =
      asset.category === 'sound_effect' || asset.category === 'bgm'
        ? 'audio'
        : asset.category === 'overlay_sticker'
          ? 'sticker'
          : asset.category === 'logo_brand'
            ? 'logo'
            : asset.category === 'pip_media'
              ? 'pip'
              : 'broll';
    const dur = Math.max(0.8, isImage ? 4.0 : Math.min(12.0, asset.duration || 4.0));
    const startT = Number(Math.max(0, atSec ?? playhead).toFixed(2));
    const nextTracks = timeline.tracks.some((t) => t.id === targetTrack)
      ? timeline.tracks
      : [
          ...timeline.tracks,
          { id: targetTrack, name: targetTrack.toUpperCase(), kind: isAudio ? 'audio' : 'overlay', muted: false, locked: false } as TimelineTrack,
        ];

    const newClip: TimelineClip = {
      id: `ca_${Math.random().toString(16).slice(2, 10)}`,
      track_id: targetTrack,
      source_path: asset.file_path,
      label: asset.name,
      clip_type: cType,
      source_start: 0,
      source_end: dur,
      timeline_start: startT,
      speed: 1,
      volume: cType === 'audio' ? (asset.category === 'bgm' ? 0.18 : 0.65) : 1,
      transition_in: 'fade',
      transition_duration: 0.25,
      color: { brightness: 0, contrast: 1, saturation: 1, gamma: 1, blur: 0, glow: 0 },
      lut_preset: 'none',
      keyframes: [],
      zoom_effect: 'none',
      overlay_style:
        cType !== 'audio'
          ? {
              x: cType === 'logo' ? 0.8 : 0.66,
              y: 0.08,
              scale: cType === 'logo' ? 0.16 : 0.3,
              opacity: 1,
              border_radius: 12,
              pip_layout: cType === 'broll' ? 'fullscreen' : 'pip',
            }
          : undefined,
    };
    commitTimeline({ ...timeline, tracks: nextTracks, clips: [...timeline.clips, newClip] });
    setSelectedClipId(newClip.id);
    onNotify(`Added "${asset.name}" to ${targetTrack.toUpperCase()} @ ${startT}s`);
  };

  const handleUploadBinAsset = async (category: string, files: FileList | null) => {
    if (!project || !files || files.length === 0) return;
    try {
      await api.directorUploadAssets(Array.from(files), {
        category,
        storage_mode: 'temporary',
        project_id: project.id,
      });
      const fresh = await api.directorListAssets({ project_id: project.id });
      setDirectorAssets(fresh.assets || []);
      onNotify(`Added ${files.length} asset(s) to project.`);
    } catch (e: any) {
      onNotify(e.message, 'err');
    }
  };

  const handleAiAutoPlaceAssets = async () => {
    if (!project) return;
    const vidId = project.source_video_id || timeline?.clips.find((c) => c.video_id)?.video_id;
    if (!vidId) return onNotify('Add a main video first so AI can align assets.', 'err');
    try {
      const start = await api.directorStartPlan({
        project_id: project.id,
        video_id: vidId,
        controls: { mode: 'full_auto', max_overlay_count: 6 },
      });
      const deadline = Date.now() + 25000;
      while (Date.now() < deadline) {
        const j = await api.getJob(start.job.id);
        if (j.job.status === 'completed') {
          const pRes = await api.directorGetPlan(project.id);
          if (pRes.plan?.id) {
            await api.directorApproveAll(pRes.plan.id, true);
            await api.directorApplyPlan(pRes.plan.id, { project_id: project.id, apply_approved_only: true });
            const freshProj = await api.getProject(project.id);
            setProject(freshProj);
            setTimeline(freshProj.timeline);
            onNotify('AI Smart Media Director placed custom assets on timeline!');
            return;
          }
          break;
        }
        if (j.job.status === 'failed') throw new Error(j.job.error_text || 'Auto-place failed');
        await new Promise((r) => setTimeout(r, 450));
      }
    } catch (e: any) {
      onNotify(e.message, 'err');
    }
  };

  const handleAddSfxClip = (sfx: { id: string; label: string; role?: string; path: string }, targetTrack?: string, atSec?: number) => {
    if (!timeline) return;
    const role = sfx.role || 'sfx';
    const dur = role === 'bgm' ? 8.0 : sfx.id === 'boom_hit' ? 0.6 : sfx.id === 'flash_riser' ? 0.42 : sfx.id === 'whip' ? 0.24 : sfx.id === 'pop' ? 0.14 : 0.38;
    const sfxClip: TimelineClip = {
      id: `${role === 'bgm' ? 'bgm' : 'sfx'}_${Date.now().toString(36)}`,
      track_id: targetTrack || 'a2',
      source_path: sfx.path,
      label: role === 'bgm' ? 'Studio Ambient BGM' : sfx.label,
      clip_type: 'audio',
      source_start: 0,
      source_end: dur,
      timeline_start: Number((atSec ?? (role === 'bgm' ? 0 : playhead)).toFixed(2)),
      speed: 1,
      volume: role === 'bgm' ? 0.22 : 0.7,
      transition_in: 'none',
      transition_duration: 0,
      color: { brightness: 0, contrast: 1, saturation: 1, gamma: 1, blur: 0, glow: 0 },
      lut_preset: 'none',
      keyframes: [],
      zoom_effect: 'none',
    };
    commitTimeline({ ...timeline, clips: [...timeline.clips, sfxClip] });
    setSelectedClipId(sfxClip.id);
    onNotify(`Added '${sfx.label}' to Track ${(targetTrack || 'a2').toUpperCase()} @ ${sfxClip.timeline_start}s`);
  };

  const handleApplyStyleProfile = async (styleId: string) => {
    if (!project) return;
    try {
      const updated = await api.applyStyleToProject(project.id, styleId);
      setProject(updated);
      setTimeline(updated.timeline);
      onNotify(`Applied cloned style '${updated.applied_style}' to timeline!`);
    } catch (e: any) {
      onNotify(e.message, 'err');
    }
  };

  const handleProPolish = async () => {
    if (!project) return;
    setPolishing(true);
    try {
      const updated = await api.proPolishProject(project.id);
      setProject(updated);
      setTimeline(updated.timeline);
      setSelectedClipId(updated.timeline?.clips?.[0]?.id || null);
      setRenderedPreviewUrl(null);
      setMonitorMode('live');
      onNotify('Applied Pro Retention Polish: beats, transitions, SFX, auto-ducked BGM & Hook title!');
    } catch (e: any) {
      onNotify(e.message, 'err');
    } finally {
      setPolishing(false);
    }
  };

  const handleRenderQuickPreview = async () => {
    if (!project) return;
    setRenderingPreview(true);
    setRenderJob(null);
    setShowProcessModal(true);
    try {
      const res = await api.previewProject(project.id);
      setRenderedPreviewUrl(apiUrl(`${res.preview_url}?t=${Date.now()}`));
      setMonitorMode('rendered');
      onNotify(`Rendered ${res.duration_seconds}s FFmpeg preview in ${res.elapsed_seconds}s.`);
    } catch (e: any) {
      onNotify(e.message, 'err');
    } finally {
      setRenderingPreview(false);
    }
  };

  const estExportSeconds = useMemo(
    () => Math.max(4, Math.round(totalTimelineDuration * (exportResolution.includes('2k') ? 0.65 : 0.35))),
    [totalTimelineDuration, exportResolution]
  );

  return (
    <div className="flex h-full flex-col gap-2 bg-[#07090D] p-2.5">
      {/* Compact Top NLE Studio Header Bar */}
      <div className="studio-card flex shrink-0 flex-wrap items-center justify-between gap-2 rounded-xl px-3 py-1.5">
        <div className="flex flex-wrap items-center gap-2">
          <select
            value={project?.id || ''}
            onChange={(e) => {
              const p = projects.find((x) => x.id === e.target.value) || null;
              setProject(p);
              setTimeline(p?.timeline || null);
              setSelectedClipId(p?.timeline?.clips?.[0]?.id || null);
              setRenderedPreviewUrl(null);
              setMonitorMode('live');
            }}
            className="studio-input max-w-[200px] rounded-lg px-2.5 py-1 text-xs font-semibold"
          >
            {projects.length === 0 && <option value="">No projects yet</option>}
            {projects.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name} ({p.timeline?.aspect_ratio || '16:9'})
              </option>
            ))}
          </select>

          {project && (
            renamingProj ? (
              <div className="flex items-center gap-1">
                <input
                  value={renameDraft}
                  onChange={(e) => setRenameDraft(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter') handleCommitRename();
                    if (e.key === 'Escape') setRenamingProj(false);
                  }}
                  autoFocus
                  className="studio-input w-40 rounded-md px-2 py-0.5 text-xs"
                />
                <button onClick={handleCommitRename} className="rounded bg-emerald-600 p-1 text-white">
                  <Check className="h-3 w-3" />
                </button>
              </div>
            ) : (
              <button
                onClick={() => {
                  setRenameDraft(project.name);
                  setRenamingProj(true);
                }}
                className="rounded-md p-1 text-slate-400 hover:bg-white/5 hover:text-white"
                title="Rename Project"
              >
                <Edit3 className="h-3.5 w-3.5" />
              </button>
            )
          )}

          {onOpenNewWizard ? (
            <StudioButton variant="secondary" size="xs" onClick={onOpenNewWizard}>
              <Plus className="h-3 w-3" /> New
            </StudioButton>
          ) : (
            <div className="flex items-center gap-1">
              <input value={newProjName} onChange={(e) => setNewProjName(e.target.value)} placeholder="Project..." className="studio-input w-28 rounded px-2 py-0.5 text-xs" />
              <StudioButton variant="secondary" size="xs" onClick={handleCreateProject}>
                <Plus className="h-3 w-3" />
              </StudioButton>
            </div>
          )}

          {project && (
            <StatusPill tone={saveState === 'saving' ? 'warn' : 'ok'}>
              {saveState === 'saving' ? 'Saving...' : 'Synced'}
            </StatusPill>
          )}
        </div>

        {project && timeline && (
          <div className="flex flex-wrap items-center gap-1.5">
            <button onClick={handleUndo} className="rounded-lg border border-white/[0.08] bg-[#141923] p-1.5 text-slate-300 hover:bg-[#1E2534] hover:text-white" title="Undo (Ctrl+Z)">
              <Undo2 className="h-3.5 w-3.5" />
            </button>
            <button onClick={handleRedo} className="rounded-lg border border-white/[0.08] bg-[#141923] p-1.5 text-slate-300 hover:bg-[#1E2534] hover:text-white" title="Redo (Ctrl+Y)">
              <Redo2 className="h-3.5 w-3.5" />
            </button>
            <StudioButton variant="secondary" size="xs" onClick={() => commitTimeline(timeline)}>
              <Save className="h-3 w-3" /> Save
            </StudioButton>
            <StudioButton
              variant="secondary"
              size="xs"
              disabled={!(project.source_video_id || previewVideoId)}
              onClick={() => setShowTranscriptEditor(true)}
            >
              <FileText className="h-3 w-3 text-cyan-400" /> Transcript
            </StudioButton>
            <StudioButton variant="ai" size="xs" onClick={() => setShowAutoPilotModal(true)}>
              <Wand2 className="h-3 w-3" /> AI AutoPilot
            </StudioButton>
            <StudioButton
              variant={rightTab === 'assistant' ? 'primary' : 'secondary'}
              size="xs"
              onClick={() => setRightTab((t) => (t === 'assistant' ? 'clip' : 'assistant'))}
            >
              <Sparkles className="h-3 w-3 text-violet-300" /> AI Assist
            </StudioButton>
            <StudioButton variant="secondary" size="xs" disabled={renderingPreview} onClick={handleRenderQuickPreview}>
              <Eye className="h-3 w-3 text-amber-400" /> {renderingPreview ? 'Rendering...' : 'Render Preview'}
            </StudioButton>

            {timeline.aspect_ratio === '9:16' && (() => {
              const td = Number(timeline.target_duration_sec || 30);
              const shortTarget = ([15, 30, 40, 60].includes(td) ? td : 30) as 15 | 30 | 40 | 60;
              return (
                <div className="flex items-center gap-1 rounded-lg border border-pink-500/35 bg-pink-500/10 p-0.5 pl-2">
                  <span className="text-[10px] font-bold text-pink-200">Short</span>
                  <select
                    value={shortTarget}
                    onChange={(e) => {
                      const nextSec = Number(e.target.value) as 15 | 30 | 40 | 60;
                      commitTimeline({ ...timeline, target_duration_sec: nextSec });
                    }}
                    className="bg-transparent text-[10px] font-semibold text-pink-100 outline-none"
                    title="Target Short length (max 60s)"
                  >
                    <option value={15} className="bg-[#0B0E15]">15s</option>
                    <option value={30} className="bg-[#0B0E15]">30s</option>
                    <option value={40} className="bg-[#0B0E15]">40s</option>
                    <option value={60} className="bg-[#0B0E15]">60s Max</option>
                  </select>
                  {totalTimelineDuration > shortTarget + 1.5 && (
                    <button
                      onClick={() => capTimelineToShortLimit(shortTarget)}
                      className="rounded bg-pink-600 px-1.5 py-0.5 text-[10px] font-bold text-white hover:bg-pink-500"
                      title={`Trim timeline cleanly to ${shortTarget}s (max 60s)`}
                    >
                      Cap {shortTarget}s
                    </button>
                  )}
                </div>
              );
            })()}

            <div className="flex items-center gap-1 rounded-lg border border-emerald-500/35 bg-emerald-500/10 p-0.5 pl-2">
              <select
                value={exportResolution}
                onChange={(e) => setExportResolution(e.target.value as any)}
                className="bg-transparent text-[10px] font-semibold text-emerald-200 outline-none"
              >
                <option value="1080p" className="bg-[#0B0E15]">1080p</option>
                <option value="2k" className="bg-[#0B0E15]">2K</option>
                <option value="shorts_1080p" className="bg-[#0B0E15]">9:16</option>
                <option value="shorts_2k" className="bg-[#0B0E15]">2K 9:16</option>
              </select>
              <button
                onClick={() => onGoExport(project.id)}
                className="inline-flex items-center gap-1 rounded-md bg-emerald-600 px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-emerald-500"
              >
                <Download className="h-3 w-3" /> Export
              </button>
            </div>
          </div>
        )}
      </div>

      {renderJob && (
        <JobProgressBanner job={renderJob} fallbackEtaSec={estExportSeconds} accent="emerald" onCancel={() => api.cancelJob(renderJob.id)} />
      )}

      {!timeline || !project ? (
        <div className="studio-card flex flex-1 flex-col items-center justify-center rounded-2xl border-dashed border-white/10 p-12 text-center">
          <div className="mb-3 rounded-2xl border border-indigo-500/30 bg-indigo-500/10 p-4 text-indigo-400">
            <Film className="h-8 w-8" />
          </div>
          <h2 className="text-base font-bold text-white">No Active Timeline Project</h2>
          <p className="mt-1 max-w-md text-xs text-slate-400">
            Create or select a project to unlock the 5-zone Pro AI Video Editor with direct canvas drag, live captions, razor split &amp; multi-track compositing.
          </p>
          {onOpenNewWizard && (
            <StudioButton variant="ai" size="md" className="mt-4" onClick={onOpenNewWizard}>
              <Layers className="h-4 w-4" /> Open Project Wizard
            </StudioButton>
          )}
        </div>
      ) : (
        <div className="flex min-h-0 flex-1 flex-col gap-2">
          {/* UPPER WORKSPACE ROW: Left Bin + Center Canvas Monitor + Right Inspector */}
          <div className="flex min-h-0 flex-1 flex-col gap-2 lg:flex-row">
            <EditorLeftBin
              project={project}
              timeline={timeline}
              videos={videos}
              directorAssets={directorAssets}
              styles={styles}
              sfxItems={sfxItems}
              selectedClip={selectedClip}
              previewVideoObj={previewVideoObj}
              playhead={playhead}
              widthPx={leftWidthPx}
              polishing={polishing}
              onSelectClipPatch={(patch) => selectedClip && updateClipLocalOrCommit(selectedClip.id, patch, true)}
              onCommitTimeline={commitTimeline}
              onAddVideoClip={addClipFromLibrary}
              onAddCustomAsset={addCustomAssetToTimeline}
              onUploadBinAsset={handleUploadBinAsset}
              onAiAutoPlace={handleAiAutoPlaceAssets}
              onAddSfxClip={handleAddSfxClip}
              onApplyStyleProfile={handleApplyStyleProfile}
              onProPolish={handleProPolish}
              onProjectReloaded={(p) => {
                setProject(p);
                setTimeline(p.timeline);
              }}
              onSetDraggingExternalAsset={setDraggingExternalAsset}
              onOpenTranscriptEditor={() => setShowTranscriptEditor(true)}
              onNotify={onNotify}
            />

            {/* Resizable Left Splitter */}
            <div
              className="hidden w-1 cursor-col-resize rounded bg-white/[0.04] hover:bg-indigo-500/60 lg:block"
              onMouseDown={(e) => {
                e.preventDefault();
                const startX = e.clientX;
                const startW = leftWidthPx;
                const onMove = (ev: MouseEvent) => setLeftWidthPx(Math.max(255, Math.min(460, startW + (ev.clientX - startX))));
                const onUp = () => {
                  window.removeEventListener('mousemove', onMove);
                  window.removeEventListener('mouseup', onUp);
                };
                window.addEventListener('mousemove', onMove);
                window.addEventListener('mouseup', onUp);
              }}
              title="Drag to resize Asset Bin width"
            />

            <CanvasOverlayStage
              timeline={timeline}
              playhead={playhead}
              playing={playing}
              totalDuration={totalTimelineDuration}
              selectedClip={selectedClip}
              previewClip={previewClip}
              previewVideoObj={previewVideoObj}
              previewVideoId={previewVideoId}
              monitorMode={monitorMode}
              renderedPreviewUrl={renderedPreviewUrl}
              monitorSrc={monitorSrc}
              liveVideoStyle={liveVideoStyle}
              activeOverlays={activeOverlays}
              activeTitles={activeTitles}
              orderedVideoClips={orderedVideoClips}
              subtitleSegments={subtitleSegments}
              beforeAfterRaw={beforeAfterRaw}
              showSafeZone={showSafeZone}
              loadingProxy={loadingProxy}
              renderingPreview={renderingPreview}
              proxyBucketOffset={proxyBucketOffset}
              isLongWebmProxy={isLongWebmProxy}
              videoRef={videoRef}
              brollVideoRef={brollVideoRef}
              onSetMonitorMode={setMonitorMode}
              onToggleBeforeAfter={() => setBeforeAfterRaw((b) => !b)}
              onToggleSafeZone={() => setShowSafeZone((s) => !s)}
              onSetAspectRatio={setAspectRatio}
              onSeekPlayhead={seekPlayhead}
              onStepFrame={stepFrame}
              onSelectClip={setSelectedClipId}
              onUpdateClipLocal={updateClipLocalOrCommit}
              onSplitAtPlayhead={() => selectedClip && splitClipAtTime(selectedClip.id, playhead)}
              onDuplicateSelected={() => selectedClip && duplicateClip(selectedClip)}
              onDeleteSelected={() => selectedClip && deleteClipById(selectedClip.id)}
              onTrimEdgeToPlayhead={trimSelectedEdgeToPlayhead}
              onOpenPopout={() => setShowProcessModal(true)}
              onVideoLoadedData={(e) => {
                setLoadingProxy(false);
                const v = e.currentTarget;
                if (monitorMode !== 'live' || !previewClip) return;
                const targetSourceT =
                  pendingSeekSourceRef.current !== null
                    ? pendingSeekSourceRef.current
                    : previewClip.source_start + Math.max(0, playhead - previewClip.timeline_start) * Math.max(previewClip.speed || 1, 0.25);
                pendingSeekSourceRef.current = null;
                const localTarget = Math.max(0, targetSourceT - proxyBucketOffset);
                if (Math.abs(v.currentTime - localTarget) > 0.18) v.currentTime = localTarget;
                v.playbackRate = Math.max(0.25, Math.min(4.0, previewClip.speed || 1));
                if (resumePlayAfterLoadRef.current) {
                  resumePlayAfterLoadRef.current = false;
                  v.play().catch(() => {});
                }
              }}
              onVideoCanPlay={() => setLoadingProxy(false)}
              onVideoError={() => {
                if (monitorMode === 'live' && !useWebmProxy) {
                  setUseWebmProxy(true);
                  setLoadingProxy(true);
                } else {
                  setLoadingProxy(false);
                }
              }}
              onVideoTimeUpdate={(e) => {
                const v = e.currentTarget;
                const vidT = v.currentTime + (monitorMode === 'live' ? proxyBucketOffset : 0);
                if (monitorMode === 'rendered') {
                  setPlayhead(v.currentTime);
                  return;
                }
                if (!previewClip) {
                  setPlayhead(vidT);
                  return;
                }
                if (!v.paused && vidT < previewClip.source_start - 0.18) {
                  if (isLongWebmProxy && (previewClip.source_start < proxyBucketOffset || previewClip.source_start >= proxyBucketOffset + 59.0)) {
                    pendingSeekSourceRef.current = previewClip.source_start;
                    resumePlayAfterLoadRef.current = true;
                    setProxyBucketOffset(computeBucketForSource(previewClip.source_start));
                  } else {
                    v.currentTime = Math.max(0, previewClip.source_start - proxyBucketOffset);
                  }
                  return;
                }
                if (!v.paused && vidT >= previewClip.source_end - 0.05) {
                  const curIdx = orderedVideoClips.findIndex((c) => c.id === previewClip.id);
                  const nextClip = curIdx >= 0 ? orderedVideoClips[curIdx + 1] : undefined;
                  if (nextClip) {
                    const prevEndTl = previewClip.timeline_start + clipDuration(previewClip);
                    const nextTlPos = Math.max(nextClip.timeline_start, prevEndTl + 0.002);
                    const nextSpd = Math.max(0.25, nextClip.speed || 1);
                    const nextSrc = Math.min(
                      Math.max(nextClip.source_start, nextClip.source_end - 0.15),
                      nextClip.source_start + Math.max(0, nextTlPos - nextClip.timeline_start) * nextSpd
                    );
                    setPlayhead(nextTlPos);
                    const nextBucket = computeBucketForSource(nextSrc);
                    if (nextClip.video_id === previewClip.video_id && nextBucket === proxyBucketOffset) {
                      v.playbackRate = Math.max(0.25, Math.min(4.0, nextSpd));
                      v.currentTime = Math.max(0, nextSrc - proxyBucketOffset);
                    } else {
                      pendingSeekSourceRef.current = nextSrc;
                      resumePlayAfterLoadRef.current = true;
                      if (nextClip.video_id === previewClip.video_id) setProxyBucketOffset(nextBucket);
                    }
                  } else {
                    v.pause();
                    setPlayhead(previewClip.timeline_start + clipDuration(previewClip));
                  }
                  return;
                }
                if (!v.paused && isLongWebmProxy && v.currentTime >= 59.0) {
                  const nextStart = proxyBucketOffset + 60;
                  pendingSeekSourceRef.current = nextStart;
                  resumePlayAfterLoadRef.current = true;
                  setProxyBucketOffset(nextStart);
                  return;
                }
                const rel = Math.max(0, (vidT - previewClip.source_start) / Math.max(previewClip.speed || 1, 0.25));
                setPlayhead(Math.min(previewClip.timeline_start + clipDuration(previewClip), previewClip.timeline_start + rel));
              }}
              onVideoPlay={() => {
                const v = videoRef.current;
                if (v && monitorMode === 'live' && previewClip) {
                  const curVidT = v.currentTime + proxyBucketOffset;
                  if (curVidT < previewClip.source_start - 0.15 || curVidT >= previewClip.source_end - 0.05) {
                    const targetSrc = previewClip.source_start;
                    if (isLongWebmProxy && (targetSrc < proxyBucketOffset || targetSrc >= proxyBucketOffset + 59.0)) {
                      pendingSeekSourceRef.current = targetSrc;
                      resumePlayAfterLoadRef.current = true;
                      setProxyBucketOffset(computeBucketForSource(targetSrc));
                    } else {
                      v.currentTime = Math.max(0, targetSrc - proxyBucketOffset);
                    }
                  }
                }
                setPlaying(true);
              }}
              onVideoPause={() => setPlaying(false)}
            />

            <EditorInspectorPanel
              project={project}
              timeline={timeline}
              selectedClip={selectedClip}
              playhead={playhead}
              playing={playing}
              activeRightTab={rightTab}
              sourceVideoId={project.source_video_id || previewVideoId || undefined}
              subtitleSegments={subtitleSegments}
              onSetRightTab={setRightTab}
              onUpdateSelectedClip={(patch) => selectedClip && updateClipLocalOrCommit(selectedClip.id, patch, true)}
              onCommitTimeline={commitTimeline}
              onToggleTrackProp={(trackId, prop) => {
                const nextTracks = timeline.tracks.map((t) => (t.id === trackId ? { ...t, [prop]: !t[prop] } : t));
                commitTimeline({ ...timeline, tracks: nextTracks });
              }}
              onAddKeyframe={() => {
                if (!selectedClip) return;
                const kf = { time: Number(Math.max(0, playhead - selectedClip.timeline_start).toFixed(2)), property: 'scale' as const, value: 1.12 };
                updateClipLocalOrCommit(selectedClip.id, { keyframes: [...(selectedClip.keyframes || []), kf] }, true);
              }}
              onSeekPlayheadFromSource={seekPlayheadFromSourceTime}
              onTranscriptUpdated={setSubtitleSegments}
              onTimelineUpdated={(upd) => {
                const p = (upd as any).project || upd;
                setProject(p);
                setTimeline(p.timeline);
              }}
              onTriggerPreview={handleRenderQuickPreview}
              onNotify={onNotify}
            />
          </div>

          {/* Vertical Resize Handle for Timeline Height */}
          <div
            className="h-1 shrink-0 cursor-row-resize rounded bg-white/[0.04] hover:bg-indigo-500/60"
            onMouseDown={(e) => {
              e.preventDefault();
              const startY = e.clientY;
              const startH = timelineHeightPx;
              const onMove = (ev: MouseEvent) => setTimelineHeightPx(Math.max(150, Math.min(430, startH - (ev.clientY - startY))));
              const onUp = () => {
                window.removeEventListener('mousemove', onMove);
                window.removeEventListener('mouseup', onUp);
              };
              window.addEventListener('mousemove', onMove);
              window.addEventListener('mouseup', onUp);
            }}
            title="Drag to resize timeline height"
          />

          {/* BOTTOM INTERACTIVE NLE TIMELINE */}
          <TimelineDock
            timeline={timeline}
            videos={videos}
            playhead={playhead}
            totalDuration={totalTimelineDuration}
            selectedClipId={selectedClipId}
            zoomPxPerSec={zoomPxPerSec}
            snapEnabled={snapEnabled}
            rippleMode={rippleMode}
            toolMode={toolMode}
            timelineHeightPx={timelineHeightPx}
            hiddenTracks={hiddenTracks}
            draggingExternalAsset={draggingExternalAsset}
            onSetToolMode={setToolMode}
            onSetZoomPxPerSec={setZoomPxPerSec}
            onToggleSnap={() => setSnapEnabled((v) => !v)}
            onToggleRipple={() => setRippleMode((v) => !v)}
            onSeekPlayhead={seekPlayhead}
            onSelectClip={setSelectedClipId}
            onToggleHiddenTrack={(tid) => setHiddenTracks((p) => ({ ...p, [tid]: !p[tid] }))}
            onToggleTrackProp={(trackId, prop) => {
              const nextTracks = timeline.tracks.map((t) => (t.id === trackId ? { ...t, [prop]: !t[prop] } : t));
              commitTimeline({ ...timeline, tracks: nextTracks });
            }}
            onAddTrack={(track) => {
              commitTimeline({ ...timeline, tracks: [...timeline.tracks, track] });
              onNotify(`Added track "${track.name}".`);
            }}
            onRemoveTrack={(trackId) => {
              if (trackId === 'v1') return onNotify('Main Video (V1) cannot be removed.', 'err');
              const removedName = timeline.tracks.find((t) => t.id === trackId)?.name || trackId;
              const nextTracks = timeline.tracks.filter((t) => t.id !== trackId);
              const nextClips = timeline.clips.filter((c) => c.track_id !== trackId);
              commitTimeline({ ...timeline, tracks: nextTracks, clips: nextClips });
              onNotify(`Removed track "${removedName}" (Undo available).`);
            }}
            onMoveTrack={(trackId, dir) => {
              if (trackId === 'v1') return;
              const idx = timeline.tracks.findIndex((t) => t.id === trackId);
              const nextIdx = idx + dir;
              if (idx < 0 || nextIdx < 0 || nextIdx >= timeline.tracks.length) return;
              if (timeline.tracks[nextIdx].id === 'v1') return;
              const copy = [...timeline.tracks];
              const [moved] = copy.splice(idx, 1);
              copy.splice(nextIdx, 0, moved);
              commitTimeline({ ...timeline, tracks: copy });
            }}
            onCommitTimeline={commitTimeline}
            onPreviewClipMoveOrTrim={setTimeline}
            onSplitClipAtTime={splitClipAtTime}
            onDuplicateClip={duplicateClip}
            onResetClipEffects={(cid) =>
              updateClipLocalOrCommit(
                cid,
                {
                  lut_preset: 'none',
                  zoom_effect: 'none',
                  transition_in: 'none',
                  transition_duration: 0,
                  color: { brightness: 0, contrast: 1, saturation: 1, gamma: 1, blur: 0, glow: 0 },
                },
                true
              )
            }
            onDeleteClip={deleteClipById}
            onMergeWithNext={mergeWithNext}
            onDropExternalAsset={(payload, trackId, dropTime) => {
              if (!payload) return;
              if (payload.kind === 'video') addClipFromLibrary(payload.videoId, trackId, dropTime);
              else if (payload.kind === 'custom') addCustomAssetToTimeline(payload.asset, trackId, dropTime);
              else if (payload.kind === 'sfx') handleAddSfxClip(payload.sfx, trackId.startsWith('a') ? trackId : 'a2', dropTime);
            }}
            onClearExternalDrag={() => setDraggingExternalAsset(null)}
            onNotify={onNotify}
          />
        </div>
      )}

      <EditorAutoPilotModal
        open={showAutoPilotModal}
        project={project}
        videos={videos}
        styles={styles}
        onClose={() => setShowAutoPilotModal(false)}
        onProjectUpdated={(p) => {
          setProject(p);
          setTimeline(p.timeline);
        }}
        onNotify={onNotify}
      />

      <StudioProcessModal
        open={showProcessModal}
        title={renderJob ? `Exporting ${project?.name || 'Timeline'}` : `${project?.name || 'Timeline'} — Live Editing Preview`}
        subtitle={
          renderJob
            ? 'FFmpeg Multi-Track Render & Quality Control'
            : 'Real-time preview with LUT, color grading, zoom motion & animated title overlays'
        }
        job={renderJob}
        isSyncBusy={renderingPreview}
        syncStage={renderingPreview ? 'Rendering quick FFmpeg WebM preview...' : undefined}
        sourceVideo={previewVideoObj || null}
        previewVideoUrl={monitorMode === 'rendered' ? renderedPreviewUrl : null}
        timelineClips={orderedVideoClips}
        brollClips={orderedBrollClips}
        textClips={orderedTextClips}
        videosList={videos}
        initialPlayhead={playhead}
        liveCssFilter={String(liveVideoStyle.filter || '')}
        liveTitleText={activeTitles[0]?.text_overlay?.text || activeTitles[0]?.label}
        aspectRatio={timeline?.aspect_ratio || '16:9'}
        fallbackEtaSec={estExportSeconds}
        accent={renderJob ? 'emerald' : 'indigo'}
        stages={['Pre-render Quality Control', 'Apply LUT, Grading & Zooms', 'FFmpeg Hardware Encode', 'Post-render QC & Library Index']}
        specs={[
          { label: 'Project', value: project?.name || 'Timeline' },
          { label: 'Target Preset', value: exportResolution.toUpperCase(), highlight: true },
          { label: 'Aspect Ratio', value: timeline?.aspect_ratio || '16:9' },
          { label: 'Clips Count', value: `${timeline?.clips.length || 0} item(s)` },
          { label: 'LUT / Style', value: previewClip?.lut_preset || 'none' },
          { label: 'Subtitles', value: timeline?.subtitle_style || 'highlight' },
          { label: 'Audio Master', value: timeline?.normalize_audio ? '-14 LUFS Norm' : 'Original' },
        ]}
        onCancel={renderJob ? () => api.cancelJob(renderJob.id) : undefined}
        primaryDoneLabel="Open Export Center"
        onPrimaryDone={() => {
          setShowProcessModal(false);
          if (project) onGoExport(project.id);
        }}
        onClose={() => setShowProcessModal(false)}
      />

      <TranscriptEditorModal
        open={showTranscriptEditor}
        videoId={project?.source_video_id || previewVideoId || null}
        projectId={project?.id || null}
        videoTitle={previewVideoObj?.title || project?.name}
        onNotify={onNotify}
        onClose={() => setShowTranscriptEditor(false)}
      />
    </div>
  );
};
