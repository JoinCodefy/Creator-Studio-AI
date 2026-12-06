"""Contextual internet logo & B-Roll photo fetcher with local cache and branded card framing."""
from __future__ import annotations

import hashlib
import io
import json
import re
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from PIL import Image, ImageDraw, ImageFilter, ImageOps

from ..config import DEFAULT_STORAGE_ROOT, ensure_storage_layout
from .motion_graphics import _load_font

_USER_AGENT = "CreatorStudioAI/1.0 (https://localhost; educational-video-editor)"

# Direct brand/company domain lookup for instant HD PNG logo retrieval
BRAND_DOMAINS: Dict[str, Tuple[str, str]] = {
    "google": ("Google", "google.com"),
    "youtube": ("YouTube", "youtube.com"),
    "instagram": ("Instagram", "instagram.com"),
    "facebook": ("Facebook", "facebook.com"),
    "meta": ("Meta", "meta.com"),
    "whatsapp": ("WhatsApp", "whatsapp.com"),
    "apple": ("Apple", "apple.com"),
    "iphone": ("Apple iPhone", "apple.com"),
    "macbook": ("Apple Mac", "apple.com"),
    "amazon": ("Amazon", "amazon.com"),
    "tesla": ("Tesla", "tesla.com"),
    "netflix": ("Netflix", "netflix.com"),
    "spotify": ("Spotify", "spotify.com"),
    "nvidia": ("NVIDIA", "nvidia.com"),
    "microsoft": ("Microsoft", "microsoft.com"),
    "openai": ("OpenAI", "openai.com"),
    "chatgpt": ("ChatGPT", "openai.com"),
    "gemini": ("Google Gemini", "gemini.google.com"),
    "claude": ("Claude AI", "anthropic.com"),
    "zerodha": ("Zerodha", "zerodha.com"),
    "groww": ("Groww", "groww.in"),
    "upstox": ("Upstox", "upstox.com"),
    "paytm": ("Paytm", "paytm.com"),
    "phonepe": ("PhonePe", "phonepe.com"),
    "hdfc": ("HDFC Bank", "hdfcbank.com"),
    "sbi": ("State Bank", "sbi.co.in"),
    "icici": ("ICICI Bank", "icicibank.com"),
    "axis": ("Axis Bank", "axisbank.com"),
    "kotak": ("Kotak Bank", "kotak.com"),
    "razorpay": ("Razorpay", "razorpay.com"),
    "nifty": ("Nifty 50", "nseindia.com"),
    "sensex": ("BSE Sensex", "bseindia.com"),
    "rbi": ("RBI", "rbi.org.in"),
    "sebi": ("SEBI", "sebi.gov.in"),
    "bitcoin": ("Bitcoin", "bitcoin.org"),
    "crypto": ("Crypto", "coinmarketcap.com"),
    "linkedin": ("LinkedIn", "linkedin.com"),
    "capcut": ("CapCut", "capcut.com"),
    "canva": ("Canva", "canva.com"),
    "adobe": ("Adobe", "adobe.com"),
    "premiere": ("Premiere Pro", "adobe.com"),
    "photoshop": ("Photoshop", "adobe.com"),
    "shopify": ("Shopify", "shopify.com"),
    "flipkart": ("Flipkart", "flipkart.com"),
    "zomato": ("Zomato", "zomato.com"),
    "swiggy": ("Swiggy", "swiggy.com"),
    "vercel": ("Vercel", "vercel.com"),
    "python": ("Python", "python.org"),
    "vscode": ("VS Code", "code.visualstudio.com"),
    "react": ("React", "react.dev"),
    "docker": ("Docker", "docker.com"),
    "github": ("GitHub", "github.com"),
    "tata": ("Tata Group", "tata.com"),
    "reliance": ("Reliance", "ril.com"),
    "jio": ("Jio", "jio.com"),
    "upi": ("UPI India", "npci.org.in"),
}

# Concept keywords -> clean Wikipedia article title for public visual B-Roll photos/diagrams
TOPIC_WIKI_MAP: Dict[str, Tuple[str, str]] = {
    "sip": ("SIP Investment", "Systematic_investment_plan"),
    "systematic investment": ("SIP Investment", "Systematic_investment_plan"),
    "mutual fund": ("Mutual Funds", "Mutual_fund"),
    "stock market": ("Stock Market", "Stock_market"),
    "share market": ("Share Market", "Stock_market"),
    "trading": ("Market Charts", "Stock_market"),
    "bank": ("Banking", "Bank"),
    "rupee": ("Indian Rupee", "Indian_rupee"),
    "rupees": ("Indian Rupee", "Indian_rupee"),
    "paisa": ("Wealth & Cash", "Indian_rupee"),
    "money": ("Money & Finance", "Banknote"),
    "cash": ("Cash Savings", "Banknote"),
    "wealth": ("Wealth Growth", "Compound_interest"),
    "compound": ("Compounding", "Compound_interest"),
    "tax": ("Income Tax", "Income_tax"),
    "gold": ("Gold Investment", "Gold_bullion"),
    "house": ("Real Estate", "House"),
    "home": ("Dream Home", "House"),
    "property": ("Property", "Real_estate"),
    "ghar": ("Dream Home", "House"),
    "car": ("Dream Car", "Automobile"),
    "gaadi": ("Dream Car", "Automobile"),
    "laptop": ("Tech Workspace", "Laptop"),
    "computer": ("Computer Tech", "Personal_computer"),
    "coding": ("Software Dev", "Computer_programming"),
    "ai": ("Artificial Intelligence", "Artificial_intelligence"),
    "artificial intelligence": ("Artificial Intelligence", "Artificial_intelligence"),
    "machine learning": ("Machine Learning", "Machine_learning"),
    "analytics": ("Analytics", "Data_analysis"),
    "challenge": ("7-Day Challenge", "Goal_setting"),
    "video": ("Video Studio", "Video_editing"),
    "edit": ("Pro Editing", "Video_editing"),
    "camera": ("Cinema Camera", "Digital_camera"),
    "microphone": ("Studio Mic", "Microphone"),
    "podcast": ("Podcast Studio", "Podcast"),
    "book": ("Knowledge", "Book"),
    "books": ("Knowledge", "Book"),
    "education": ("Education", "Graduation_ceremony"),
    "credit card": ("Credit Card", "Credit_card"),
    "salary": ("Monthly Salary", "Salary"),
    "saving": ("Smart Savings", "Piggy_bank"),
    "savings": ("Smart Savings", "Piggy_bank"),
    "retirement": ("Retirement Plan", "Retirement"),
    "future": ("Future Goal", "Growth_chart"),
    "business": ("Business Growth", "Small_business"),
    "startup": ("Startup", "Startup_company"),
}


def _http_get_bytes(url: str, timeout: float = 3.2, max_bytes: int = 3_500_000) -> Optional[bytes]:
    try:
        req = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status != 200:
                return None
            data = resp.read(max_bytes + 1)
            if len(data) > max_bytes or len(data) < 256:
                return None
            return data
    except Exception:
        return None


def _slugify(text: str) -> str:
    clean = re.sub(r"[^a-z0-9_-]+", "_", text.lower()).strip("_")
    h = hashlib.md5(text.encode("utf-8")).hexdigest()[:6]
    return f"{clean[:36]}_{h}"


def _fetch_brand_logo_bytes(domain: str) -> Optional[bytes]:
    # 1. Google HD favicon service (256px crisp PNG logos for almost any domain)
    url1 = f"https://www.google.com/s2/favicons?domain={urllib.parse.quote(domain)}&sz=256"
    raw = _http_get_bytes(url1, timeout=3.0)
    if raw:
        try:
            with Image.open(io.BytesIO(raw)) as im:
                if min(im.size) >= 32:
                    return raw
        except Exception:
            pass
    return None


def _is_usable_photo_bytes(raw: bytes) -> bool:
    """Reject transparent schematic diagrams or washed-out line art for photo B-Roll cards."""
    try:
        with Image.open(io.BytesIO(raw)) as im:
            if min(im.size) < 120:
                return False
            rgba = im.convert("RGBA")
            alpha_bytes = rgba.getchannel("A").tobytes()
            transparent_frac = sum(1 for a in alpha_bytes if a < 220) / max(len(alpha_bytes), 1)
            if transparent_frac > 0.20:
                return False
            # Reject flat monochrome/wireframe black-and-white charts with almost blank brightness variance
            rgb = rgba.convert("RGB")
            extrema = rgb.getextrema()
            if all((hi - lo) < 25 for lo, hi in extrema):
                return False
            return True
    except Exception:
        return False


def _fetch_pexels_photo_bytes(query: str, api_key: str) -> Optional[bytes]:
    if not api_key:
        return None
    try:
        clean_q = query.replace("_", " ")
        url = f"https://api.pexels.com/v1/search?query={urllib.parse.quote(clean_q)}&per_page=3"
        req = urllib.request.Request(url, headers={"Authorization": api_key, "User-Agent": _USER_AGENT})
        with urllib.request.urlopen(req, timeout=3.5) as resp:
            if resp.status != 200:
                return None
            data = json.loads(resp.read(250_000).decode("utf-8"))
        for ph in data.get("photos") or []:
            src = (ph.get("src") or {}).get("large") or (ph.get("src") or {}).get("medium")
            if src and src.startswith("https://"):
                raw = _http_get_bytes(src, timeout=3.5)
                if raw and _is_usable_photo_bytes(raw):
                    return raw
    except Exception:
        pass
    return None


def _fetch_wiki_image_bytes(query: str, pexels_api_key: Optional[str] = None) -> Optional[bytes]:
    if pexels_api_key:
        px = _fetch_pexels_photo_bytes(query, pexels_api_key)
        if px:
            return px
    # 1. Try Wikimedia Commons real JPEG/bitmap search first (gives genuine crisp photography instead of SVG diagrams)
    search_q = query.replace("_", " ")
    commons_url = (
        "https://commons.wikimedia.org/w/api.php?action=query&generator=search&gsrnamespace=6"
        f"&gsrlimit=8&gsrsearch={urllib.parse.quote(search_q + ' filetype:bitmap')}"
        "&prop=imageinfo&iiprop=url|mime&iiurlwidth=900&format=json"
    )
    c_raw = _http_get_bytes(commons_url, timeout=3.2, max_bytes=350_000)
    if c_raw:
        try:
            pages = list((json.loads(c_raw.decode("utf-8")).get("query", {}).get("pages", {})).values())
            # Prefer real photographs (JPEG) ahead of transparent PNG diagrams
            pages.sort(key=lambda p: 0 if "jpeg" in str((p.get("imageinfo") or [{}])[0].get("mime", "")) else 1)
            for page in pages:
                ii = (page.get("imageinfo") or [{}])[0]
                mime = str(ii.get("mime", ""))
                thumb_url = ii.get("thumburl") or ii.get("url")
                if thumb_url and thumb_url.startswith("https://") and ("jpeg" in mime or "png" in mime or "webp" in mime):
                    img_raw = _http_get_bytes(thumb_url, timeout=3.5)
                    if img_raw and _is_usable_photo_bytes(img_raw):
                        return img_raw
        except Exception:
            pass

    # 2. Fallback to Wikipedia lead pageimage if photographic
    api_url = (
        "https://en.wikipedia.org/w/api.php?action=query&prop=pageimages&piprop=thumbnail"
        f"&pithumbsize=900&redirects=1&format=json&titles={urllib.parse.quote(query)}"
    )
    meta_raw = _http_get_bytes(api_url, timeout=2.5, max_bytes=250_000)
    if meta_raw:
        try:
            pages = json.loads(meta_raw.decode("utf-8")).get("query", {}).get("pages", {})
            for page in pages.values():
                thumb = (page.get("thumbnail") or {}).get("source")
                if thumb and thumb.startswith("https://"):
                    img_raw = _http_get_bytes(thumb, timeout=3.2)
                    if img_raw and _is_usable_photo_bytes(img_raw):
                        return img_raw
        except Exception:
            pass
    return None


def _build_rounded_photo_card(img: Optional[Image.Image], label: str, w: int, h: int, is_logo: bool) -> Image.Image:
    """Wrap any downloaded logo/photo (or fallback glyph) inside a polished CapCut-style glass card."""
    pad = 16
    card_w, card_h = w - pad * 2, h - pad * 2
    canvas = Image.new("RGBA", (w, h), (0, 0, 0, 0))

    shadow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    sd = ImageDraw.Draw(shadow)
    sd.rounded_rectangle([pad, pad + 6, w - pad, h - pad + 6], radius=28, fill=(0, 0, 0, 145))
    shadow = shadow.filter(ImageFilter.GaussianBlur(radius=10))
    canvas = Image.alpha_composite(canvas, shadow)

    card = Image.new("RGBA", (card_w, card_h), (0, 0, 0, 0))
    cd = ImageDraw.Draw(card)
    if is_logo:
        cd.rounded_rectangle([0, 0, card_w - 1, card_h - 1], radius=26, fill=(248, 250, 252, 242), outline=(45, 212, 191, 235), width=4)
    else:
        cd.rounded_rectangle([0, 0, card_w - 1, card_h - 1], radius=26, fill=(15, 23, 42, 242), outline=(45, 212, 191, 225), width=4)

    pill_h = 46
    content_h = card_h - pill_h - 18

    if img is not None:
        try:
            rgba = img.convert("RGBA")
            if is_logo:
                # Upscale crisp logo cleanly inside centered square slot
                box = int(min(card_w - 44, content_h - 14))
                rgba.thumbnail((box, box), Image.Resampling.LANCZOS)
                if rgba.width < box * 0.65:
                    scale_up = min(4.0, (box * 0.85) / max(1, rgba.width))
                    rgba = rgba.resize((int(rgba.width * scale_up), int(rgba.height * scale_up)), Image.Resampling.LANCZOS)
                lx = (card_w - rgba.width) // 2
                ly = 12 + (content_h - rgba.height) // 2
                card.alpha_composite(rgba, (lx, ly))
            else:
                fit = ImageOps.fit(rgba, (card_w - 16, content_h), method=Image.Resampling.LANCZOS)
                mask = Image.new("L", fit.size, 0)
                md = ImageDraw.Draw(mask)
                md.rounded_rectangle([0, 0, fit.size[0] - 1, fit.size[1] - 1], radius=18, fill=255)
                fit.putalpha(mask)
                card.alpha_composite(fit, (8, 8))
        except Exception:
            img = None

    if img is None:
        # Clean synthetic rising bars & accent badge when offline or topic unindexed
        bx0 = int(card_w * 0.20)
        base_y = int(content_h * 0.82)
        for bi, bh in enumerate([0.28, 0.44, 0.36, 0.58, 0.72]):
            x0 = bx0 + bi * int(card_w * 0.13)
            bw = int(card_w * 0.085)
            top_y = base_y - int(content_h * 0.65 * bh)
            cd.rounded_rectangle([x0, top_y, x0 + bw, base_y], radius=8, fill=(45, 212, 191, 185))
        if is_logo:
            ic_r = min(card_w, content_h) // 3
            cx, cy = card_w // 2, 10 + content_h // 2
            cd.ellipse([cx - ic_r, cy - ic_r, cx + ic_r, cy + ic_r], fill=(20, 184, 166, 225), outline=(153, 246, 228, 255), width=4)
            glyph = label[:2].upper()
            f_ic = _load_font(max(26, ic_r), prefer_indic=False)
            gb = cd.textbbox((0, 0), glyph, font=f_ic)
            cd.text((cx - (gb[2] - gb[0]) // 2, cy - (gb[3] - gb[1]) // 2 - gb[1]), glyph, font=f_ic, fill=(255, 255, 255, 255))

    # Crisp label tag at bottom of card — auto-fit font so full label never clips
    clean_lbl = label.upper()[:28]
    font_sz = 24 if is_logo else 26
    font_lbl = _load_font(font_sz, prefer_indic=True)
    tb = cd.textbbox((0, 0), clean_lbl, font=font_lbl)
    tw = tb[2] - tb[0]
    while tw > (card_w - 46) and font_sz > 15:
        font_sz -= 2
        font_lbl = _load_font(font_sz, prefer_indic=True)
        tb = cd.textbbox((0, 0), clean_lbl, font=font_lbl)
        tw = tb[2] - tb[0]
    pw = min(card_w - 24, tw + 34)
    px0 = (card_w - pw) // 2
    py0 = card_h - pill_h - 8
    cd.rounded_rectangle([px0, py0, px0 + pw, py0 + pill_h - 4], radius=14, fill=(13, 148, 136, 245))
    cd.text((px0 + (pw - tw) // 2 - tb[0], py0 + max(6, (pill_h - 4 - (tb[3] - tb[1])) // 2) - tb[1]), clean_lbl, font=font_lbl, fill=(255, 255, 255, 255))

    canvas.alpha_composite(card, (pad, pad))
    return canvas


def extract_visual_cues(
    segments: List[Dict[str, Any]],
    fallback_title: str = "",
    clip_start: float = 0.0,
    clip_end: Optional[float] = None,
    max_cues: int = 4,
) -> List[Dict[str, Any]]:
    """Identify spoken brand logos & visual B-Roll concepts with timestamps."""
    cues: List[Dict[str, Any]] = []
    seen_keys: set[str] = set()

    def _scan_text(txt: str, t_rel: float) -> float:
        low = re.sub(r"[^\w\s]", " ", txt.lower())
        cur_t = t_rel
        # Priority 1: Specific company/app/brand logos
        for kw, (label, domain) in BRAND_DOMAINS.items():
            if re.search(rf"\b{re.escape(kw)}\b", low) and label not in seen_keys:
                seen_keys.add(label)
                cues.append({"kind": "logo", "label": label, "query": domain, "at_sec": round(cur_t, 2)})
                cur_t += 3.4
                if len(cues) >= max_cues:
                    return cur_t
        # Priority 2: Visual concepts / real photos
        for kw, (label, wiki_title) in TOPIC_WIKI_MAP.items():
            if re.search(rf"\b{re.escape(kw)}\b", low) and label not in seen_keys:
                seen_keys.add(label)
                cues.append({"kind": "photo", "label": label, "query": wiki_title, "at_sec": round(cur_t, 2)})
                cur_t += 3.4
                if len(cues) >= max_cues:
                    return cur_t
        return cur_t

    last_cue_t = -99.0
    for seg in segments:
        s0 = float(seg.get("start", 0.0))
        e0 = float(seg.get("end", s0 + 1.0))
        if clip_end is not None and (e0 < clip_start or s0 > clip_end):
            continue
        t_rel = max(0.8, s0 - clip_start)
        if t_rel - last_cue_t < 3.0:
            t_rel = last_cue_t + 3.2
        before_n = len(cues)
        next_t = _scan_text(str(seg.get("text", "")), t_rel)
        if len(cues) > before_n:
            last_cue_t = next_t - 3.4
        if len(cues) >= max_cues:
            break

    if not cues and fallback_title:
        _scan_text(fallback_title, 2.2)

    return cues[:max_cues]


def _resolve_single_cue(
    cue: Dict[str, Any], cache_dir: Path, card_w: int, card_h: int, pexels_api_key: Optional[str] = None
) -> Optional[Dict[str, Any]]:
    kind = cue["kind"]
    query = cue["query"]
    label = cue["label"]
    slug = _slugify(f"{kind}_{label}_{query}")
    raw_cache = cache_dir / f"raw_{slug}.bin"
    card_path = cache_dir / f"card_{slug}_{card_w}x{card_h}.png"

    if card_path.exists() and card_path.stat().st_size > 1000:
        return {**cue, "card_path": str(card_path), "width": card_w, "height": card_h}

    raw_bytes: Optional[bytes] = None
    if raw_cache.exists() and raw_cache.stat().st_size > 256:
        raw_bytes = raw_cache.read_bytes()
    else:
        raw_bytes = _fetch_brand_logo_bytes(query) if kind == "logo" else _fetch_wiki_image_bytes(query, pexels_api_key=pexels_api_key)
        if raw_bytes:
            try:
                raw_cache.write_bytes(raw_bytes)
            except OSError:
                pass

    pil_img: Optional[Image.Image] = None
    if raw_bytes:
        try:
            pil_img = Image.open(io.BytesIO(raw_bytes))
            pil_img.load()
        except Exception:
            pil_img = None

    framed = _build_rounded_photo_card(pil_img, label, w=card_w, h=card_h, is_logo=(kind == "logo"))
    framed.save(card_path, format="PNG")
    return {**cue, "card_path": str(card_path), "width": card_w, "height": card_h}


def prepare_broll_overlay_cards(
    segments: List[Dict[str, Any]],
    fallback_title: str = "",
    storage_root: Path = DEFAULT_STORAGE_ROOT,
    clip_start: float = 0.0,
    clip_end: Optional[float] = None,
    target_w: int = 1080,
    target_h: int = 1920,
    max_cues: int = 4,
    allow_network: bool = True,
    pexels_api_key: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Detect keywords/logos in speech, fetch cached/internet media in parallel, and frame PNG cards."""
    cues = extract_visual_cues(segments, fallback_title=fallback_title, clip_start=clip_start, clip_end=clip_end, max_cues=max_cues)
    if not cues:
        return []

    paths = ensure_storage_layout(storage_root)
    cache_dir = paths["Projects"] / "broll_cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    is_vert = target_h > target_w

    results: List[Dict[str, Any]] = []
    if not allow_network:
        for cue in cues:
            cw = int(round(target_w * (0.34 if cue["kind"] == "logo" else (0.76 if is_vert else 0.36))))
            ch = int(round(cw * (0.72 if cue["kind"] == "logo" else 0.66)))
            card_path = cache_dir / f"card_{_slugify(cue['label'])}_{cw}x{ch}.png"
            if not card_path.exists():
                _build_rounded_photo_card(None, cue["label"], w=cw, h=ch, is_logo=(cue["kind"] == "logo")).save(card_path, format="PNG")
            results.append({**cue, "card_path": str(card_path), "width": cw, "height": ch})
        return results

    t0 = time.monotonic()
    with ThreadPoolExecutor(max_workers=4) as pool:
        futs = []
        for cue in cues:
            cw = int(round(target_w * (0.34 if cue["kind"] == "logo" else (0.76 if is_vert else 0.36))))
            ch = int(round(cw * (0.72 if cue["kind"] == "logo" else 0.66)))
            futs.append(pool.submit(_resolve_single_cue, cue, cache_dir, cw, ch, pexels_api_key))
        for fut in as_completed(futs, timeout=7.0):
            if time.monotonic() - t0 > 7.5:
                break
            try:
                item = fut.result(timeout=4.0)
                if item:
                    results.append(item)
            except Exception:
                pass
    results.sort(key=lambda x: x["at_sec"])
    return results
