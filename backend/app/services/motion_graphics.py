"""Generate and cache local transparent PNG motion graphics packs matching Creator / FinTalks Shorts."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from ..config import DEFAULT_STORAGE_ROOT, ensure_storage_layout


def _load_font(size: int, prefer_indic: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates: List[str] = []
    if prefer_indic and os.name == "nt":
        candidates.extend([r"C:\Windows\Fonts\Nirmala.ttc", r"C:\Windows\Fonts\segoeuib.ttf"])
    if os.name == "nt":
        candidates.extend(
            [
                r"C:\Windows\Fonts\segoeuib.ttf",
                r"C:\Windows\Fonts\Nirmala.ttc",
                r"C:\Windows\Fonts\arialbd.ttf",
            ]
        )
    else:
        candidates.extend(
            [
                "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
                "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
            ]
        )
    for fp in candidates:
        if Path(fp).exists():
            try:
                return ImageFont.truetype(fp, size=size)
            except Exception:
                pass
    return ImageFont.load_default()


def _draw_rupee_sphere(path: Path, label: str, size: int = 210) -> None:
    """Create a glossy glowing emerald Rupee/value bubble matching FinTalks Shorts."""
    scale = 2
    W = H = size * scale
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))

    # Soft outer emerald neon glow
    glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    pad = int(W * 0.14)
    gd.ellipse([pad, pad, W - pad, H - pad], fill=(74, 222, 128, 175))
    glow = glow.filter(ImageFilter.GaussianBlur(radius=int(18 * scale)))
    img = Image.alpha_composite(img, glow)

    # Core translucent green glass sphere
    core = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    cd = ImageDraw.Draw(core)
    cd.ellipse([pad, pad, W - pad, H - pad], fill=(134, 239, 172, 215), outline=(220, 252, 231, 240), width=4 * scale)
    # Specular highlight arc
    cd.ellipse([pad + 18, pad + 12, W - pad - 18, H // 2 + 12], fill=(240, 253, 244, 95))
    img = Image.alpha_composite(img, core)

    # Crisp dark green currency label (uses Nirmala.ttc so ₹ glyph always renders crisply)
    td = ImageDraw.Draw(img)
    font_size = int((42 if len(label) <= 5 else 34) * scale)
    font = _load_font(font_size, prefer_indic=True)
    bbox = td.textbbox((0, 0), label, font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    tx = (W - tw) // 2 - bbox[0]
    ty = (H - th) // 2 - bbox[1]
    td.text((tx, ty), label, font=font, fill=(6, 78, 59, 245))

    img.resize((size, size), Image.Resampling.LANCZOS).save(path, format="PNG")


def _draw_finance_chart_hud(path: Path, width: int = 1080, height: int = 760) -> None:
    """Create a subtle rising green stock/SIP trend HUD with edge bars and upward arrow."""
    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))

    # Glowing layer
    glow = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)

    # Translucent vertical growth bars concentrated on left & right third edges (leaving center speaker clear)
    bars: List[Tuple[int, int, int]] = [
        (36, 540, 220),
        (96, 480, 280),
        (156, 430, 330),
        (216, 490, 270),
        (810, 440, 320),
        (870, 360, 400),
        (930, 290, 470),
        (990, 210, 550),
    ]
    for bx, top_y, bar_h in bars:
        gd.rounded_rectangle([bx, top_y, bx + 42, top_y + bar_h], radius=6, fill=(74, 222, 128, 72))

    # Rising glowing trend line + nodes
    pts = [(20, 560), (140, 450), (245, 495), (340, 415), (735, 375), (845, 295), (960, 220), (1048, 130)]
    gd.line(pts[:4], fill=(110, 231, 183, 145), width=8)
    gd.line(pts[4:], fill=(74, 222, 128, 175), width=9)
    # Arrowhead at upper-right peak
    gd.polygon([(1058, 122), (1022, 128), (1044, 158)], fill=(134, 239, 172, 200))
    for px, py in pts:
        gd.ellipse([px - 10, py - 10, px + 10, py + 10], fill=(187, 247, 208, 195))

    glow = glow.filter(ImageFilter.GaussianBlur(radius=4))
    img = Image.alpha_composite(img, glow)

    # Sharp crisp top line pass
    sd = ImageDraw.Draw(img)
    sd.line(pts[:4], fill=(167, 243, 208, 165), width=4)
    sd.line(pts[4:], fill=(134, 239, 172, 195), width=5)

    font = _load_font(28, prefer_indic=True)
    sd.rounded_rectangle([54, 150, 228, 204], radius=12, fill=(6, 78, 59, 135), outline=(74, 222, 128, 160), width=2)
    sd.text((76, 162), "+58.06%", font=font, fill=(134, 239, 172, 230))
    sd.rounded_rectangle([838, 92, 1028, 146], radius=12, fill=(6, 78, 59, 135), outline=(74, 222, 128, 160), width=2)
    sd.text((860, 104), "SIP +14.8%", font=font, fill=(134, 239, 172, 230))

    img.save(path, format="PNG")


def _draw_topic_cards_pair(path: Path, width: int = 1080, height: int = 340) -> None:
    """Create twin illustrated topic cards on left & right (center left completely clear for speaker)."""
    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    shadow = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    shd = ImageDraw.Draw(shadow)
    shd.rounded_rectangle([38, 36, 344, 306], radius=34, fill=(15, 23, 42, 110))
    shd.rounded_rectangle([736, 36, 1042, 306], radius=34, fill=(15, 23, 42, 110))
    shadow = shadow.filter(ImageFilter.GaussianBlur(radius=14))
    img = Image.alpha_composite(img, shadow)

    d = ImageDraw.Draw(img)
    # Left Card: Education / SIP Goal Books + Grad Cap aesthetic
    d.rounded_rectangle([38, 26, 344, 296], radius=34, fill=(248, 250, 252, 232), outline=(45, 212, 191, 220), width=4)
    # Vector book stack
    d.rounded_rectangle([92, 136, 286, 176], radius=10, fill=(239, 68, 68, 240))
    d.rounded_rectangle([84, 174, 294, 214], radius=10, fill=(16, 185, 129, 240))
    d.rounded_rectangle([104, 100, 274, 136], radius=10, fill=(245, 158, 11, 240))
    # Cap diamond
    d.polygon([(190, 50), (266, 78), (190, 104), (114, 78)], fill=(30, 41, 59, 245))
    f_tag = _load_font(26, prefer_indic=True)
    d.rounded_rectangle([86, 230, 294, 274], radius=14, fill=(15, 118, 110, 240))
    d.text((120, 238), "SMART GOAL", font=f_tag, fill=(255, 255, 255, 255))

    # Right Card: Briefcase + Rupee Coin Stack
    d.rounded_rectangle([736, 26, 1042, 296], radius=34, fill=(248, 250, 252, 232), outline=(74, 222, 128, 220), width=4)
    # Briefcase handle + body
    d.rounded_rectangle([848, 68, 932, 104], radius=10, outline=(120, 53, 15, 240), width=7)
    d.rounded_rectangle([796, 94, 984, 210], radius=18, fill=(146, 64, 14, 245))
    d.rectangle([796, 132, 984, 146], fill=(180, 83, 9, 245))
    # Gold Rupee Coin badge
    d.ellipse([764, 152, 836, 224], fill=(250, 204, 21, 250), outline=(217, 119, 6, 255), width=4)
    f_coin = _load_font(34, prefer_indic=True)
    d.text((787, 165), "₹", font=f_coin, fill=(120, 53, 15, 255))
    d.rounded_rectangle([786, 230, 994, 274], radius=14, fill=(21, 128, 61, 240))
    d.text((826, 238), "WEALTH +₹", font=f_tag, fill=(255, 255, 255, 255))

    img.save(path, format="PNG")


def _draw_subscribe_cta_pill(path: Path, width: int = 860, height: int = 140) -> None:
    """Create crisp animated white pill YouTube Like / Subscribe / Bell CTA widget."""
    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    shadow = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    sd = ImageDraw.Draw(shadow)
    sd.rounded_rectangle([24, 20, width - 24, height - 18], radius=34, fill=(0, 0, 0, 125))
    shadow = shadow.filter(ImageFilter.GaussianBlur(radius=12))
    img = Image.alpha_composite(img, shadow)

    d = ImageDraw.Draw(img)
    d.rounded_rectangle([24, 14, width - 24, height - 24], radius=34, fill=(248, 250, 252, 248))

    # Left Like Blue Circle + Thumb shape
    d.ellipse([66, 36, 124, 94], fill=(37, 99, 235, 245))
    d.rounded_rectangle([84, 58, 108, 80], radius=4, fill=(255, 255, 255, 255))
    d.rectangle([92, 46, 102, 62], fill=(255, 255, 255, 255))
    # Progress underline
    d.line([(66, 102), (168, 102)], fill=(37, 99, 235, 235), width=5)

    # Dislike neutral circle + divider
    d.ellipse([186, 36, 244, 94], fill=(226, 232, 240, 255))
    d.rounded_rectangle([204, 50, 228, 72], radius=4, fill=(51, 65, 85, 235))
    d.line([(286, 32), (286, 98)], fill=(203, 213, 225, 255), width=3)

    # Red Subscribe Pill
    d.rounded_rectangle([326, 30, 686, 98], radius=24, fill=(239, 68, 68, 255))
    font_sub = _load_font(38, prefer_indic=False)
    tb = d.textbbox((0, 0), "Subscribe", font=font_sub)
    d.text((326 + (360 - (tb[2] - tb[0])) // 2, 40), "Subscribe", font=font_sub, fill=(255, 255, 255, 255))

    # Bell Icon right side
    d.ellipse([732, 42, 774, 84], outline=(30, 41, 59, 245), width=4)
    d.rectangle([724, 78, 782, 86], fill=(30, 41, 59, 245))
    d.ellipse([746, 86, 760, 96], fill=(30, 41, 59, 245))

    # Crisp click cursor hovering Subscribe
    d.polygon([(526, 78), (526, 120), (542, 108), (558, 126), (566, 120), (550, 102), (568, 98)], fill=(255, 255, 255, 255), outline=(15, 23, 42, 255))

    img.save(path, format="PNG")


def ensure_fintalks_motion_pack(storage_root: Path = DEFAULT_STORAGE_ROOT) -> Dict[str, Path]:
    """Build or load cached FinTalks signature motion graphic transparent PNGs."""
    paths = ensure_storage_layout(storage_root)
    pack_dir = paths["Style-Profiles"] / "motion_packs" / "fintalks_v1"
    pack_dir.mkdir(parents=True, exist_ok=True)

    assets = {
        "fin_chart_hud": pack_dir / "fin_chart_hud.png",
        "coin_bubble_left": pack_dir / "coin_bubble_left.png",
        "coin_bubble_right": pack_dir / "coin_bubble_right.png",
        "topic_cards_pair": pack_dir / "topic_cards_pair.png",
        "subscribe_cta_pill": pack_dir / "subscribe_cta_pill.png",
    }

    if not assets["fin_chart_hud"].exists():
        _draw_finance_chart_hud(assets["fin_chart_hud"])
    if not assets["coin_bubble_left"].exists():
        _draw_rupee_sphere(assets["coin_bubble_left"], "₹500", size=205)
    if not assets["coin_bubble_right"].exists():
        _draw_rupee_sphere(assets["coin_bubble_right"], "₹1000", size=225)
    if not assets["topic_cards_pair"].exists():
        _draw_topic_cards_pair(assets["topic_cards_pair"])
    if not assets["subscribe_cta_pill"].exists():
        _draw_subscribe_cta_pill(assets["subscribe_cta_pill"])

    return assets


def _parse_hex_rgba(hx: str, alpha: int = 240) -> Tuple[int, int, int, int]:
    s = (hx or "#F59E0B").strip().lstrip("#")
    if len(s) == 3:
        s = "".join(c * 2 for c in s)
    if len(s) != 6:
        return (245, 158, 11, alpha)
    try:
        return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16), alpha)
    except ValueError:
        return (245, 158, 11, alpha)


def render_explainer_graphic(spec: Any, out_path: Path) -> Path:
    """Render an editable transparent RGBA explainer graphic card (bar/pie/timeline/map/process/counter/comparison/stat)."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tpl = str(getattr(spec, "template", "stat_highlight_card"))
    title = str(getattr(spec, "title", "Key Insight"))[:48]
    subtitle = str(getattr(spec, "subtitle", ""))[:64]
    raw_items = list(getattr(spec, "items", []) or [])
    items = [
        {
            "label": str(getattr(it, "label", it.get("label", "Item") if isinstance(it, dict) else "Item"))[:22],
            "value": float(getattr(it, "value", it.get("value", 0.0) if isinstance(it, dict) else 0.0)),
            "sublabel": str(getattr(it, "sublabel", it.get("sublabel", "") if isinstance(it, dict) else ""))[:28],
        }
        for it in raw_items
    ]
    accent = _parse_hex_rgba(str(getattr(spec, "accent_color", "#F59E0B")), 245)
    accent_soft = (accent[0], accent[1], accent[2], 70)

    W, H = 820, 480
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    # Dark frosted studio backdrop card with rounded corners + accent border
    d.rounded_rectangle([12, 12, W - 12, H - 12], radius=28, fill=(11, 16, 30, 232), outline=(accent[0], accent[1], accent[2], 200), width=4)

    f_title = _load_font(30, prefer_indic=True)
    f_sub = _load_font(18, prefer_indic=True)
    f_lbl = _load_font(20, prefer_indic=True)
    f_big = _load_font(56, prefer_indic=True)

    d.text((36, 30), title, font=f_title, fill=(248, 250, 252, 255))
    if subtitle:
        d.text((36, 68), subtitle, font=f_sub, fill=(148, 163, 184, 240))
    d.line([(36, 102), (W - 36, 102)], fill=(255, 255, 255, 45), width=2)

    if tpl == "bar_chart":
        use_items = items[:5] or [{"label": "Point A", "value": 45, "sublabel": ""}, {"label": "Point B", "value": 82, "sublabel": ""}]
        max_v = max([abs(it["value"]) for it in use_items] or [1.0]) or 1.0
        chart_bottom = H - 72
        chart_top = 135
        bar_area_w = (W - 96) // max(len(use_items), 1)
        bw = min(92, max(44, bar_area_w - 28))
        for idx, it in enumerate(use_items):
            bx = 52 + idx * bar_area_w
            h_px = int((abs(it["value"]) / max_v) * (chart_bottom - chart_top))
            top_y = max(chart_top, chart_bottom - h_px)
            d.rounded_rectangle([bx, top_y, bx + bw, chart_bottom], radius=10, fill=accent if idx % 2 == 0 else (56, 189, 248, 240))
            d.text((bx, max(112, top_y - 26)), f"{it['value']:g}", font=f_lbl, fill=(255, 255, 255, 255))
            d.text((bx, chart_bottom + 10), it["label"][:12], font=f_sub, fill=(226, 232, 240, 245))

    elif tpl == "pie_chart":
        use_items = items[:5] or [{"label": "Part A", "value": 60, "sublabel": ""}, {"label": "Part B", "value": 40, "sublabel": ""}]
        total = sum(max(0.1, abs(it["value"])) for it in use_items)
        palette = [accent, (56, 189, 248, 245), (52, 211, 153, 245), (168, 85, 247, 245), (244, 63, 94, 245)]
        start_deg = -90.0
        bbox = [64, 130, 344, 410]
        for idx, it in enumerate(use_items):
            span = (max(0.1, abs(it["value"])) / total) * 360.0
            col = palette[idx % len(palette)]
            d.pieslice(bbox, start=start_deg, end=start_deg + span, fill=col, outline=(11, 16, 30, 255), width=3)
            ly = 148 + idx * 52
            d.rounded_rectangle([395, ly, 419, ly + 24], radius=5, fill=col)
            pct = round((max(0.1, abs(it["value"])) / total) * 100)
            d.text((432, ly), f"{it['label']} — {it['value']:g} ({pct}%)", font=f_lbl, fill=(241, 245, 249, 255))
            start_deg += span
        d.ellipse([142, 208, 266, 332], fill=(11, 16, 30, 245))

    elif tpl in ("timeline_steps", "process_diagram", "location_route_map"):
        use_items = items[:4] or [{"label": "Step 1", "value": 1, "sublabel": "Analyze"}, {"label": "Step 2", "value": 2, "sublabel": "Execute"}]
        n = max(1, len(use_items))
        step_x = (W - 140) // max(1, n - 1) if n > 1 else 0
        line_y = 248
        if n > 1:
            d.line([(80, line_y), (80 + step_x * (n - 1), line_y)], fill=accent, width=6)
        for idx, it in enumerate(use_items):
            cx = 80 + idx * step_x if n > 1 else W // 2
            d.ellipse([cx - 26, line_y - 26, cx + 26, line_y + 26], fill=accent, outline=(255, 255, 255, 245), width=3)
            d.text((cx - 8, line_y - 14), str(idx + 1), font=f_lbl, fill=(15, 23, 42, 255))
            d.rounded_rectangle([cx - 82, line_y + 44, cx + 82, line_y + 132], radius=14, fill=accent_soft, outline=accent, width=2)
            d.text((cx - 72, line_y + 56), it["label"][:14], font=f_lbl, fill=(255, 255, 255, 255))
            if it["sublabel"]:
                d.text((cx - 72, line_y + 88), it["sublabel"][:18], font=f_sub, fill=(203, 213, 225, 235))

    elif tpl == "comparison_card":
        left = items[0] if len(items) >= 1 else {"label": "Option A", "value": 0, "sublabel": "Baseline"}
        right = items[1] if len(items) >= 2 else {"label": "Option B", "value": 0, "sublabel": "Upgraded"}
        d.rounded_rectangle([38, 132, 390, H - 36], radius=20, fill=(30, 41, 59, 225), outline=(148, 163, 184, 170), width=2)
        d.rounded_rectangle([430, 132, W - 38, H - 36], radius=20, fill=accent_soft, outline=accent, width=3)
        d.text((62, 160), left["label"], font=f_title, fill=(226, 232, 240, 255))
        d.text((62, 226), f"{left['value']:g}" if left["value"] else left["sublabel"], font=f_big if left["value"] else f_lbl, fill=(248, 250, 252, 255))
        d.text((454, 160), right["label"], font=f_title, fill=(255, 255, 255, 255))
        d.text((454, 226), f"{right['value']:g}" if right["value"] else right["sublabel"], font=f_big if right["value"] else f_lbl, fill=accent)

    else:
        # number_counter or stat_highlight_card
        main_it = items[0] if items else {"label": "Verified Value", "value": 100, "sublabel": subtitle or "From Transcript"}
        d.rounded_rectangle([40, 136, W - 40, H - 40], radius=22, fill=accent_soft, outline=accent, width=2)
        val_str = f"{main_it['value']:g}" if main_it["value"] else main_it["label"]
        d.text((76, 178), val_str, font=f_big, fill=accent)
        d.text((76, 266), main_it["label"], font=f_title, fill=(255, 255, 255, 255))
        if main_it.get("sublabel"):
            d.text((76, 318), main_it["sublabel"], font=f_sub, fill=(226, 232, 240, 235))

    img.save(out_path, format="PNG")
    return out_path


def suggest_explainer_graphics_from_transcript(segments: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Suggest editable explainer graphic cards strictly grounded in transcript numbers/comparisons/steps (never fabricates data)."""
    import re

    suggestions: List[Dict[str, Any]] = []
    num_re = re.compile(r"(?:₹|\$)?([0-9]+(?:\.[0-9]+)?)\s*(%|percent|k|lakh|crore|million|year|years|x)?", re.IGNORECASE)
    for seg in segments:
        txt = str(seg.get("text") or "").strip()
        if not txt:
            continue
        t0 = float(seg.get("start") or 0.0)
        low = txt.lower()
        nums = num_re.findall(txt)
        if nums and len(suggestions) < 6:
            parsed_items = []
            for raw_n, unit in nums[:3]:
                try:
                    val = float(raw_n)
                    parsed_items.append({"label": f"{raw_n}{(' ' + unit) if unit else ''}", "value": val, "sublabel": txt[:24]})
                except ValueError:
                    continue
            if parsed_items:
                tpl = "comparison_card" if (len(parsed_items) >= 2 and ("vs" in low or "compare" in low or "better" in low)) else ("bar_chart" if len(parsed_items) >= 2 else "stat_highlight_card")
                suggestions.append({
                    "template": tpl,
                    "title": txt[:42],
                    "subtitle": f"Spoken @ {t0:.1f}s (editable data)",
                    "items": parsed_items,
                    "accent_color": "#F59E0B",
                    "start_time": round(t0, 2),
                    "duration": 3.8,
                    "x": 0.62,
                    "y": 0.1,
                    "scale": 0.34,
                })
        elif any(k in low for k in ("step ", "first ", "second ", "phase ", "process ", "workflow ")) and len(suggestions) < 6:
            suggestions.append({
                "template": "process_diagram",
                "title": txt[:42],
                "subtitle": f"Process cue @ {t0:.1f}s",
                "items": [{"label": "Step 1", "value": 1, "sublabel": txt[:20]}, {"label": "Step 2", "value": 2, "sublabel": "Edit label"}],
                "accent_color": "#38BDF8",
                "start_time": round(t0, 2),
                "duration": 4.0,
                "x": 0.58,
                "y": 0.1,
                "scale": 0.38,
            })
    return suggestions
