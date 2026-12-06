import React, { useEffect, useState } from 'react';
import { Check, Layers, Palette, Plus, Trash2 } from 'lucide-react';
import { ProjectRecord } from '../types';
import { api } from '../api/client';
import { EmptyState, StudioButton } from '../components/ui/StudioUI';

interface BrandKitStudioPageProps {
  projects: ProjectRecord[];
  onRefreshProjects: () => Promise<void>;
  onNotify: (msg: string, type?: 'ok' | 'err') => void;
}

export const BrandKitStudioPage: React.FC<BrandKitStudioPageProps> = ({
  projects,
  onRefreshProjects,
  onNotify,
}) => {
  const [kits, setKits] = useState<any[]>([]);
  const [name, setName] = useState('');
  const [primaryColor, setPrimaryColor] = useState('#3B82F6');
  const [accentColor, setAccentColor] = useState('#FACC15');
  const [fontName, setFontName] = useState('Inter');
  const [watermarkText, setWatermarkText] = useState('');
  const [targetProjectId, setTargetProjectId] = useState(projects[0]?.id || '');

  const loadKits = async () => {
    try {
      const res = await api.studioListBrandKits();
      setKits(res.brand_kits || []);
    } catch (e: any) {
      onNotify(e.message, 'err');
    }
  };

  useEffect(() => {
    loadKits();
  }, []);

  useEffect(() => {
    if (!targetProjectId && projects.length > 0) setTargetProjectId(projects[0].id);
  }, [projects]);

  const handleSave = async () => {
    if (!name.trim()) return onNotify('Enter a Brand Kit name first.', 'err');
    try {
      await api.studioSaveBrandKit({
        name: name.trim(),
        primary_color: primaryColor,
        accent_color: accentColor,
        font_family: fontName,
        watermark_text: watermarkText.trim(),
      });
      setName('');
      setWatermarkText('');
      await loadKits();
      onNotify('Saved Brand Kit.');
    } catch (e: any) {
      onNotify(e.message, 'err');
    }
  };

  const handleApply = async (kitId: string) => {
    if (!targetProjectId) return onNotify('Select a project first to apply Brand Kit.', 'err');
    try {
      await api.studioApplyBrandKit(kitId, targetProjectId);
      await onRefreshProjects();
      onNotify('Applied Brand Kit colors and font styling to project.');
    } catch (e: any) {
      onNotify(e.message, 'err');
    }
  };

  const handleDelete = async (id: string) => {
    try {
      await api.studioDeleteBrandKit(id);
      await loadKits();
      onNotify('Deleted Brand Kit.');
    } catch (e: any) {
      onNotify(e.message, 'err');
    }
  };

  return (
    <div className="space-y-5">
      <div className="studio-card flex flex-wrap items-center justify-between gap-3 rounded-xl p-5">
        <div>
          <h1 className="text-lg font-bold text-white">Brand Kit</h1>
          <p className="text-xs text-slate-400">
            Save channel colors, caption fonts, and watermarks cleanly and apply them across projects in 1 click.
          </p>
        </div>
        <label className="flex items-center gap-2 text-xs text-slate-300">
          <span>Target Project:</span>
          <select
            value={targetProjectId}
            onChange={(e) => setTargetProjectId(e.target.value)}
            className="studio-input rounded-lg px-2.5 py-1.5"
          >
            <option value="">Choose project...</option>
            {projects.map((p) => (
              <option key={p.id} value={p.id}>{p.name}</option>
            ))}
          </select>
        </label>
      </div>

      <div className="grid gap-5 lg:grid-cols-12">
        <div className="studio-card space-y-3 rounded-xl p-5 text-xs lg:col-span-4">
          <h2 className="flex items-center gap-1.5 text-sm font-semibold text-white">
            <Plus className="h-4 w-4 text-blue-400" /> Create Brand Kit
          </h2>
          <label className="block space-y-1">
            <span className="text-slate-300">Kit Name</span>
            <input value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g., Main Channel Blue/Gold" className="studio-input w-full rounded-lg px-2.5 py-2" />
          </label>
          <div className="grid grid-cols-2 gap-3">
            <label className="space-y-1">
              <span className="text-slate-300">Primary Color</span>
              <input type="color" value={primaryColor} onChange={(e) => setPrimaryColor(e.target.value)} className="h-9 w-full rounded bg-[#090B10] p-1" />
            </label>
            <label className="space-y-1">
              <span className="text-slate-300">Accent Color</span>
              <input type="color" value={accentColor} onChange={(e) => setAccentColor(e.target.value)} className="h-9 w-full rounded bg-[#090B10] p-1" />
            </label>
          </div>
          <label className="block space-y-1">
            <span className="text-slate-300">Caption Font Family</span>
            <select value={fontName} onChange={(e) => setFontName(e.target.value)} className="studio-input w-full rounded-lg px-2.5 py-2">
              <option value="Inter">Inter</option>
              <option value="Montserrat">Montserrat</option>
              <option value="Roboto">Roboto</option>
              <option value="Poppins">Poppins</option>
            </select>
          </label>
          <label className="block space-y-1">
            <span className="text-slate-300">Channel Watermark / Handle (Optional)</span>
            <input value={watermarkText} onChange={(e) => setWatermarkText(e.target.value)} placeholder="@yourhandle" className="studio-input w-full rounded-lg px-2.5 py-2" />
          </label>
          <StudioButton variant="primary" className="w-full" onClick={handleSave}>
            Save Brand Kit
          </StudioButton>
        </div>

        <div className="studio-card space-y-3 rounded-xl p-5 text-xs lg:col-span-8">
          <h2 className="flex items-center gap-1.5 text-sm font-semibold text-white">
            <Palette className="h-4 w-4 text-blue-400" /> Saved Brand Kits ({kits.length})
          </h2>
          {kits.length === 0 ? (
            <EmptyState
              icon={Layers}
              title="No Brand Kits created yet"
              description="Create a Brand Kit on the left with your colors, font and channel handle to standardize your videos."
            />
          ) : (
            <div className="grid gap-3 sm:grid-cols-2">
              {kits.map((k) => (
                <div key={k.id} className="studio-well flex flex-col justify-between gap-3 rounded-lg p-3.5">
                  <div>
                    <div className="flex items-center justify-between">
                      <span className="text-sm font-semibold text-white">{k.name}</span>
                      <div className="flex items-center gap-1.5">
                        <span className="h-4 w-4 rounded-full border border-white/20" style={{ backgroundColor: k.primary_color || '#3B82F6' }} />
                        <span className="h-4 w-4 rounded-full border border-white/20" style={{ backgroundColor: k.accent_color || '#FACC15' }} />
                      </div>
                    </div>
                    <div className="mt-1 text-[11px] text-slate-400">
                      Font: {k.font_family || 'Inter'} {k.watermark_text ? `• ${k.watermark_text}` : ''}
                    </div>
                  </div>
                  <div className="flex items-center justify-between gap-2 border-t border-white/[0.06] pt-2.5">
                    <StudioButton variant="primary" size="xs" onClick={() => handleApply(k.id)}>
                      <Check className="h-3 w-3" /> Apply to Project
                    </StudioButton>
                    <StudioButton variant="danger" size="xs" onClick={() => handleDelete(k.id)}>
                      <Trash2 className="h-3 w-3" />
                    </StudioButton>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  );
};
