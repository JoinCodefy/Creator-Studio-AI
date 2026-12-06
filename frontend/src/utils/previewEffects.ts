import React from 'react';
import { ProTransitionType, TimelineClip } from '../types';

export const LUT_CSS: Record<string, string> = {
  none: '',
  cinematic_warm: 'sepia(0.18) saturate(1.12) contrast(1.06)',
  teal_orange: 'contrast(1.12) saturate(1.18) hue-rotate(-6deg)',
  vibrant_creator: 'saturate(1.25) contrast(1.08) brightness(1.03)',
  bw_dramatic: 'grayscale(1) contrast(1.25) brightness(0.98)',
};

export const PRO_TRANSITIONS: Array<{ id: ProTransitionType; name: string }> = [
  { id: 'none', name: 'Hard Cut' },
  { id: 'crossfade', name: 'Cross Dissolve' },
  { id: 'fade', name: 'Fade Black' },
  { id: 'zoom', name: 'Zoom Burst' },
  { id: 'whip_left', name: 'Whip Left' },
  { id: 'whip_right', name: 'Whip Right' },
  { id: 'slide_up', name: 'Slide Up' },
  { id: 'flash_white', name: 'White Flash' },
  { id: 'radial', name: 'Radial Spin' },
  { id: 'motion_blur', name: 'Motion Blur' },
  { id: 'pixelize', name: 'Pixelize' },
  { id: 'dissolve', name: 'Dissolve' },
];

export const clipDuration = (c: TimelineClip): number =>
  Math.max(0.1, (c.source_end - c.source_start) / Math.max(c.speed || 1, 0.25));

export function computeClipLiveStyle(clip: TimelineClip | null | undefined, playhead: number): React.CSSProperties {
  if (!clip) return {};
  const c = clip.color || { brightness: 0, contrast: 1, saturation: 1, gamma: 1, blur: 0, glow: 0 };
  const bright = Math.max(0.3, 1 + (c.brightness || 0));
  const lutCss = LUT_CSS[clip.lut_preset || 'none'] || '';
  const sharpenContrastBoost = (c.sharpen || 0) > 0.1 ? 1 + (c.sharpen || 0) * 0.08 : 1;

  const filters: string[] = [
    `brightness(${bright.toFixed(2)})`,
    `contrast(${((c.contrast ?? 1) * sharpenContrastBoost).toFixed(2)})`,
    `saturate(${(c.saturation ?? 1).toFixed(2)})`,
    c.blur > 0 ? `blur(${Math.min(10, c.blur).toFixed(1)}px)` : '',
    c.glow > 0 ? `drop-shadow(0 0 ${Math.round(c.glow * 12)}px rgba(255,255,255,0.45))` : '',
    lutCss,
  ];

  let scale = 1.0;
  const localElapsed = Math.max(0, playhead - clip.timeline_start);
  const localProgress = Math.max(0, Math.min(1, localElapsed / clipDuration(clip)));
  if (clip.zoom_effect === 'subtle') scale = 1.0 + 0.1 * localProgress;
  else if (clip.zoom_effect === 'slow_push') scale = 1.0 + 0.18 * localProgress;
  else if (clip.zoom_effect === 'punch_in') scale = 1.0 + 0.24 * Math.min(1, localElapsed / 0.26) + 0.04 * localProgress;
  else if (clip.zoom_effect === 'zoom_out') scale = 1.26 - 0.26 * Math.min(1, localElapsed / 0.28);

  const kfScale = (clip.keyframes || []).find(
    (k) => k.property === 'scale' && Math.abs(k.time - (playhead - clip.timeline_start)) < 0.8
  );
  if (kfScale) scale = kfScale.value;

  let opacity = Number(clip.overlay_style?.opacity ?? 1.0);
  let tx = 0;
  let ty = 0;
  let rot = Number(clip.overlay_style?.rotation ?? 0);

  if ((c.shake || 0) > 0.08) {
    tx += Math.sin(playhead * 18) * ((c.shake || 0) * 5);
    ty += Math.cos(playhead * 21) * ((c.shake || 0) * 4);
  }

  const relT = playhead - clip.timeline_start;
  const td = clip.transition_duration || 0.35;
  if (clip.transition_in && clip.transition_in !== 'none' && relT >= 0 && relT < td) {
    const p = Math.max(0, Math.min(1, relT / Math.max(td, 0.05)));
    const inv = 1 - p;
    switch (clip.transition_in) {
      case 'fade':
      case 'crossfade':
      case 'dissolve':
        opacity = 0.25 + 0.75 * p;
        break;
      case 'zoom':
        scale *= 1.2 - 0.2 * p;
        break;
      case 'whip_left':
        tx += 26 * inv;
        filters.push(`blur(${(inv * 2.5).toFixed(1)}px)`);
        break;
      case 'whip_right':
        tx -= 26 * inv;
        filters.push(`blur(${(inv * 2.5).toFixed(1)}px)`);
        break;
      case 'slide_up':
        ty += 26 * inv;
        break;
      case 'flash_white':
        filters.push(`brightness(${(1 + inv * 1.3).toFixed(2)})`);
        break;
      case 'radial':
        rot = inv * 10;
        scale *= 1.12 - 0.12 * p;
        break;
      case 'motion_blur':
      case 'pixelize':
        filters.push(`blur(${(inv * 3.5).toFixed(1)}px)`);
        opacity = 0.45 + 0.55 * p;
        break;
    }
  }

  const filterStr = filters.filter(Boolean).join(' ');
  const transforms: string[] = [];
  if (tx || ty) transforms.push(`translate(${tx.toFixed(1)}%, ${ty.toFixed(1)}%)`);
  if (rot) transforms.push(`rotate(${rot.toFixed(1)}deg)`);
  transforms.push(`scale(${scale.toFixed(3)})`);

  return {
    filter: filterStr || undefined,
    opacity,
    transform: transforms.join(' '),
    transition: 'transform 110ms linear, filter 80ms linear, opacity 80ms linear',
  };
}
