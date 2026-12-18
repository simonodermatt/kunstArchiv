"""Nightly scan preparation engine & Morning Review queue for kunstArchiv.

Runs automatically every evening (default 22:00 Europe/Zurich) or on demand:
  1. Scans `/mnt/music/Kunst/Scans_Eingang` non-destructively.
  2. Detects scanner-bed borders and proposes lossless 48-bit crop coordinates.
  3. Searches the local CLIP photo index (`Foto_Referenz`) for creation date & reference photos.
  4. Extracts dominant color mood, format label, price_chf, and shipping_category from pricing.json.
  5. Writes both `state/review_queue.json` (for the web UI) and `/mnt/music/Kunst/Morgen_Review.md`
     (for quick chat review).

On morning approval:
  - Optionally applies lossless 48-bit rotation & crop via libvips (`vips`).
  - Archives the work via `KunstArchive.process_scan(...)`.
  - Optionally publishes as draft (`is_published=False`) to amZeichnen.ch (Supabase).
"""

from __future__ import annotations

import colorsys
import json
import math
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from PIL import Image, ImageDraw, ImageOps

from .metadata import IMAGE_EXTENSIONS, extract_file_metadata, generate_thumbnail

LOCAL_TZ = ZoneInfo("Europe/Zurich")
DEFAULT_SCHEDULE_TIME = "22:00"
MORNING_REPORT_FILENAME = "Morgen_Review.md"


def infer_dpi(file_meta: dict[str, Any]) -> int:
    """Return DPI from image metadata, or infer from filename (e.g. `_600dpi_`), defaulting to 600."""
    dpi = file_meta.get("dpi")
    if isinstance(dpi, (int, float)) and dpi > 0:
        return int(round(dpi))
    fname = str(file_meta.get("filename", ""))
    m = re.search(r"(\d{3,4})dpi", fname, flags=re.IGNORECASE)
    if m:
        val = int(m.group(1))
        if 72 <= val <= 4800:
            return val
    return 600


def px_to_mm(width_px: int, height_px: int, dpi: int) -> tuple[float, float]:
    if dpi <= 0:
        dpi = 600
    return (width_px / float(dpi) * 25.4, height_px / float(dpi) * 25.4)


def infer_format_label(w_mm: float, h_mm: float) -> str:
    """Derive a clean human-readable format label (A6, A5, A4, A3, Quadrat, Panorama, Original)."""
    long_mm = max(w_mm, h_mm)
    short_mm = min(w_mm, h_mm)
    if short_mm <= 0:
        return "Original"
    ratio = long_mm / short_mm

    din_targets = [
        ("A6", 148.0, 105.0),
        ("A5", 210.0, 148.0),
        ("A4", 297.0, 210.0),
        ("A3", 420.0, 297.0),
        ("A2", 594.0, 420.0),
    ]
    for label, d_long, d_short in din_targets:
        if abs(long_mm - d_long) <= 18.0 and abs(short_mm - d_short) <= 18.0:
            return label

    if ratio <= 1.12:
        side_cm = int(round((long_mm + short_mm) / 20.0))
        return f"Quadrat {side_cm}x{side_cm}"
    if ratio >= 1.85:
        return f"Panorama {int(round(long_mm / 10.0))}x{int(round(short_mm / 10.0))}"
    return f"{int(round(w_mm / 10.0))}x{int(round(h_mm / 10.0))} cm"


def load_pricing_config(pricing_path: Path) -> dict[str, Any]:
    if pricing_path.is_file():
        return json.loads(pricing_path.read_text(encoding="utf-8"))
    return {
        "rounding_step_chf": 5,
        "anchor": {"width_mm": 297, "height_mm": 420, "artist_factor": 1.5, "price_chf": 535.0},
        "artist_factor": 1.5,
        "category_multipliers": {
            "relief_3d": 1.2,
            "drawing": 1.0,
            "mixed_media": 0.8,
            "cyanotype": 0.6,
            "pinhole": 0.6,
            "solargraphy": 0.6,
            "print": 0.3,
        },
        "presentation_multipliers": {
            "unframed": {"label": "Ohne Rahmen", "multiplier": 1.0},
            "wood_mounted": {"label": "Auf Holzpanel montiert", "multiplier": 1.1},
            "framed_no_glass": {"label": "Gerahmt (ohne Glas)", "multiplier": 1.15},
            "wood_and_framed": {"label": "Auf Holzpanel montiert & gerahmt (ohne Glas)", "multiplier": 1.2},
        },
    }


def _presentation_key_from_framing(framing_status: str) -> str:
    txt = (framing_status or "").strip().lower()
    has_wood = any(k in txt for k in ("holz", "panel", "wood"))
    has_frame = ("gerahmt" in txt or "rahmen" in txt) and "ohne rahmen" not in txt
    if has_wood and has_frame:
        return "wood_and_framed"
    if has_frame:
        return "framed_no_glass"
    if has_wood:
        return "wood_mounted"
    return "unframed"


def calculate_price_and_shipping(
    w_mm: float,
    h_mm: float,
    category: str,
    framing_status: str,
    pricing_cfg: dict[str, Any],
) -> dict[str, Any]:
    """Derive CHF price (sqrt_area model anchored on PEN A3 = 535) and shipping_category."""
    anchor = pricing_cfg.get("anchor", {})
    a_w = float(anchor.get("width_mm", 297.0)) / 10.0
    a_h = float(anchor.get("height_mm", 420.0)) / 10.0
    a_price = float(anchor.get("price_chf", 535.0))
    a_factor = float(anchor.get("artist_factor", 1.5)) or 1.5
    cur_factor = float(pricing_cfg.get("artist_factor", a_factor))
    step = float(pricing_cfg.get("rounding_step_chf", 5.0)) or 5.0

    cat_mults = pricing_cfg.get("category_multipliers", {})
    cat_mult = float(cat_mults.get(category, 1.0))

    pres_key = _presentation_key_from_framing(framing_status)
    pres_map = pricing_cfg.get("presentation_multipliers", {})
    pres_mult = float((pres_map.get(pres_key) or {}).get("multiplier", 1.0))

    a_geo = math.sqrt(max(1.0, a_w * a_h))
    w_cm = max(1.0, w_mm / 10.0)
    h_cm = max(1.0, h_mm / 10.0)
    geo = math.sqrt(w_cm * h_cm)

    raw_price = a_price * (geo / a_geo) * cat_mult * pres_mult * (cur_factor / a_factor)
    rounded_price = float(int(round(raw_price / step) * step))

    # Shipping category rules
    long_mm = max(w_mm, h_mm)
    short_mm = min(w_mm, h_mm)
    if category == "relief_3d":
        ship = "pickup_only" if long_mm > 800 else "wood_crate"
    elif pres_key in ("framed_no_glass", "wood_and_framed"):
        ship = "pickup_only" if long_mm > 800 else "wood_crate"
    elif pres_key == "wood_mounted":
        if long_mm > 800:
            ship = "pickup_only"
        elif long_mm <= 310 and short_mm <= 220:
            ship = "flat_a3"
        else:
            ship = "wood_crate"
    else:
        if long_mm <= 220 and short_mm <= 155:
            ship = "flat_a5"
        elif long_mm <= 430 and short_mm <= 310:
            ship = "flat_a3"
        else:
            ship = "tube_oversize"

    return {
        "price_chf": rounded_price,
        "shipping_category": ship,
        "format_label": infer_format_label(w_mm, h_mm),
        "presentation_key": pres_key,
    }


def detect_scanner_crop(image_path: Path, thumb_cache_dir: Path, dpi: int) -> dict[str, Any]:
    """Detect flat scanner-bed margins (gray/white lid or shadow line) on all 4 edges.

    Conservative by design: only proposes a crop when a clear scanner-bed strip (> 1.5 mm)
    is detected, never aggressively slicing into painted artwork.
    """
    thumb = generate_thumbnail(image_path, thumb_cache_dir, max_size=900)
    src = thumb if (thumb and thumb.is_file()) else image_path

    with Image.open(src) as im:
        im = ImageOps.exif_transpose(im).convert("RGB")
        w, h = im.size
        gray = im.convert("L")
        g_bytes = gray.tobytes()

    def col_stats(x: int) -> tuple[float, float]:
        # Sample interior 80% vertically to avoid corner artifacts
        y0, y1 = int(h * 0.1), int(h * 0.9)
        vals = [g_bytes[y * w + x] for y in range(y0, y1, 2)]
        if not vals:
            return 255.0, 0.0
        mean = sum(vals) / len(vals)
        var = sum((v - mean) ** 2 for v in vals) / len(vals)
        return mean, math.sqrt(var)

    def row_stats(y: int) -> tuple[float, float]:
        x0, x1 = int(w * 0.1), int(w * 0.9)
        vals = [g_bytes[y * w + x] for x in range(x0, x1, 2)]
        if not vals:
            return 255.0, 0.0
        mean = sum(vals) / len(vals)
        var = sum((v - mean) ** 2 for v in vals) / len(vals)
        return mean, math.sqrt(var)

    def is_scanner_lid(mean: float, std: float) -> bool:
        # Flat gray/white scanner lid OR dark edge shadow strip (very low texture variance)
        if std < 5.5 and (mean >= 188.0 or mean <= 115.0):
            return True
        if std < 3.2 and mean >= 170.0:
            return True
        return False

    def scan_inward(length: int, stats_fn, reverse: bool) -> int:
        max_trim = int(length * 0.35)
        indices = range(length - 1, length - 1 - max_trim, -1) if reverse else range(0, max_trim)
        trimmed = 0
        saw_lid = False
        for step, idx in enumerate(indices):
            mean, std = stats_fn(idx)
            if is_scanner_lid(mean, std):
                saw_lid = True
                trimmed = step + 1
            elif saw_lid:
                # Check if we hit the paper-edge shadow/bevel transition (2-5 px dark or bright dip)
                # Look ahead up to 6 px to skip the paper edge shadow itself
                shadow_skip = 0
                for look in range(1, 7):
                    nxt_step = step + look
                    if nxt_step >= max_trim:
                        break
                    nxt_idx = (length - 1 - nxt_step) if reverse else nxt_step
                    m2, s2 = stats_fn(nxt_idx)
                    # A paper-edge shadow dips sharply below 175 or spikes bright > 235
                    if (mean < 185 and m2 > mean + 15) or (mean > 232 and m2 < mean - 10):
                        shadow_skip = look
                        break
                trimmed = step + shadow_skip
                break
            else:
                break
        # Add 1 px safety margin if a lid was detected so no hairline shadow remains
        if trimmed > 0:
            trimmed = min(max_trim, trimmed + 1)
        return trimmed

    left_px = scan_inward(w, col_stats, reverse=False)
    right_px = scan_inward(w, col_stats, reverse=True)
    top_px = scan_inward(h, row_stats, reverse=False)
    bottom_px = scan_inward(h, row_stats, reverse=True)

    # Ignore tiny sub-1.5mm trims to avoid unnecessary re-encoding
    with Image.open(image_path) as full_im:
        full_w, full_h = full_im.size
    full_w_mm, full_h_mm = px_to_mm(full_w, full_h, dpi)

    def keep_if_meaningful(trim_px: int, thumb_dim: int, full_mm: float) -> float:
        frac = trim_px / float(thumb_dim)
        if frac * full_mm < 1.5:
            return 0.0
        return round(frac, 4)

    fx_l = keep_if_meaningful(left_px, w, full_w_mm)
    fx_r = keep_if_meaningful(right_px, w, full_w_mm)
    fy_t = keep_if_meaningful(top_px, h, full_h_mm)
    fy_b = keep_if_meaningful(bottom_px, h, full_h_mm)

    crop_x = fx_l
    crop_y = fy_t
    crop_w = round(max(0.2, 1.0 - fx_l - fx_r), 4)
    crop_h = round(max(0.2, 1.0 - fy_t - fy_b), 4)
    needs_crop = (crop_x > 0.0 or crop_y > 0.0 or crop_w < 1.0 or crop_h < 1.0)

    return {
        "needs_crop": needs_crop,
        "crop_x": crop_x,
        "crop_y": crop_y,
        "crop_w": crop_w,
        "crop_h": crop_h,
        "trimmed_mm": {
            "left": round(fx_l * full_w_mm, 1),
            "right": round(fx_r * full_w_mm, 1),
            "top": round(fy_t * full_h_mm, 1),
            "bottom": round(fy_b * full_h_mm, 1),
        },
        "orig_w_mm": round(full_w_mm, 1),
        "orig_h_mm": round(full_h_mm, 1),
        "net_w_mm": round(crop_w * full_w_mm, 1),
        "net_h_mm": round(crop_h * full_h_mm, 1),
    }


def analyze_color_mood(image_path: Path, thumb_cache_dir: Path, crop: dict[str, Any] | None = None) -> str:
    """Derive a concise German color_mood description from dominant HSV hues & contrast."""
    thumb = generate_thumbnail(image_path, thumb_cache_dir, max_size=400)
    src = thumb if (thumb and thumb.is_file()) else image_path

    with Image.open(src) as im:
        im = ImageOps.exif_transpose(im).convert("RGB")
        w, h = im.size
        if crop and crop.get("needs_crop"):
            x0 = int(w * crop["crop_x"])
            y0 = int(h * crop["crop_y"])
            x1 = max(x0 + 4, int(w * (crop["crop_x"] + crop["crop_w"])))
            y1 = max(y0 + 4, int(h * (crop["crop_y"] + crop["crop_h"])))
            im = im.crop((x0, y0, x1, y1))
        im = im.resize((96, 96), Image.Resampling.BILINEAR)
        pixels = list(im.tobytes())

    buckets: dict[str, int] = {}
    dark_count = 0
    vivid_count = 0
    total_paint = 0

    for i in range(0, len(pixels), 3):
        r, g, b = pixels[i] / 255.0, pixels[i + 1] / 255.0, pixels[i + 2] / 255.0
        hue, sat, val = colorsys.rgb_to_hsv(r, g, b)
        # Skip white/near-white paper margins
        if sat < 0.12 and val > 0.78:
            continue
        total_paint += 1
        if val < 0.22:
            dark_count += 1
            buckets["Tiefschwarz/Anthrazit"] = buckets.get("Tiefschwarz/Anthrazit", 0) + 1
            continue
        if sat < 0.16:
            buckets["Graphit/Grau"] = buckets.get("Graphit/Grau", 0) + 1
            continue
        if sat > 0.52 and val > 0.38:
            vivid_count += 1

        deg = hue * 360.0
        if deg < 16 or deg >= 342:
            name = "Rot"
        elif deg < 42:
            name = "Orange/Ocker"
        elif deg < 68:
            name = "Goldgelb"
        elif deg < 155:
            name = "Grün"
        elif deg < 195:
            name = "Türkis/Petrol"
        elif deg < 252:
            name = "Blau"
        elif deg < 296:
            name = "Violett"
        else:
            name = "Magenta/Pink"
        buckets[name] = buckets.get(name, 0) + 1

    if total_paint == 0:
        return "Hell, reduziert"

    top_colors = [name for name, cnt in sorted(buckets.items(), key=lambda kv: kv[1], reverse=True) if cnt / total_paint >= 0.06][:5]
    if not top_colors:
        top_colors = [name for name, _ in sorted(buckets.items(), key=lambda kv: kv[1], reverse=True)[:3]]

    dark_ratio = dark_count / total_paint
    vivid_ratio = vivid_count / total_paint

    if dark_ratio >= 0.35 and vivid_ratio >= 0.25:
        mood = "Tief, kontrastreich und leuchtend"
    elif dark_ratio >= 0.45:
        mood = "Tief, dunkel und atmosphärisch"
    elif vivid_ratio >= 0.45 and len(top_colors) >= 3:
        mood = "Lebendig, farbenfroh und kräftig"
    elif vivid_ratio >= 0.35:
        mood = "Satt, klar und ausdrucksstark"
    else:
        mood = "Weich, harmonisch und nuanciert"

    return f"{mood} ({', '.join(top_colors)})"


def apply_lossless_edit_48bit(
    src_path: Path,
    rot90: int = 0,
    crop_x: float = 0.0,
    crop_y: float = 0.0,
    crop_w: float = 1.0,
    crop_h: float = 1.0,
    tmp_dir: Path | None = None,
) -> dict[str, Any]:
    """Apply lossless 48-bit rotation and/or crop in-place using libvips (`vips`).

    Order matches scanStudio: rotate first, then crop on rotated coordinates.
    """
    rot = int(rot90 or 0) % 360
    if rot not in (0, 90, 180, 270):
        raise ValueError(f"Ungültige 90°-Drehung: {rot90}")

    cx = max(0.0, min(0.95, float(crop_x)))
    cy = max(0.0, min(0.95, float(crop_y)))
    cw = max(0.05, min(1.0 - cx, float(crop_w)))
    ch = max(0.05, min(1.0 - cy, float(crop_h)))
    need_crop = (cx > 0.001 or cy > 0.001 or cw < 0.999 or ch < 0.999)

    if rot == 0 and not need_crop:
        return {"edited": False}

    vips_bin = shutil.which("vips")
    if not vips_bin:
        raise RuntimeError("libvips (vips) ist im Container nicht installiert.")

    work_tmp = tmp_dir or src_path.parent
    work_tmp.mkdir(parents=True, exist_ok=True)
    tmp_files: list[Path] = []
    cur = src_path
    ext = src_path.suffix.lower()

    try:
        if rot in (90, 180, 270):
            nxt = work_tmp / f".review_edit_{uuid.uuid4().hex[:8]}_rot.v"
            tmp_files.append(nxt)
            subprocess.run([vips_bin, "rot", str(cur), str(nxt), f"d{rot}"], check=True, timeout=300)
            cur = nxt

        if need_crop:
            vipsheader_bin = shutil.which("vipsheader")
            if not vipsheader_bin:
                raise RuntimeError("libvips (vipsheader) ist im Container nicht installiert.")
            w_out = subprocess.check_output([vipsheader_bin, "-f", "width", str(cur)], text=True).strip()
            h_out = subprocess.check_output([vipsheader_bin, "-f", "height", str(cur)], text=True).strip()
            w, h = int(w_out), int(h_out)
            left = max(0, min(w - 10, int(round(cx * w))))
            top = max(0, min(h - 10, int(round(cy * h))))
            cw_px = max(10, min(w - left, int(round(cw * w))))
            ch_px = max(10, min(h - top, int(round(ch * h))))
            nxt = work_tmp / f".review_edit_{uuid.uuid4().hex[:8]}_crop.v"
            tmp_files.append(nxt)
            subprocess.run(
                [vips_bin, "crop", str(cur), str(nxt), str(left), str(top), str(cw_px), str(ch_px)],
                check=True,
                timeout=300,
            )
            cur = nxt

        tmp_out = src_path.parent / f".review_out_{uuid.uuid4().hex[:8]}{ext}"
        tmp_files.append(tmp_out)

        if ext in (".tif", ".tiff"):
            subprocess.run([vips_bin, "tiffsave", str(cur), str(tmp_out)], check=True, timeout=300)
        elif ext == ".png":
            subprocess.run([vips_bin, "pngsave", str(cur), str(tmp_out), "--compression", "3"], check=True, timeout=300)
        elif ext in (".jpg", ".jpeg"):
            subprocess.run([vips_bin, "jpegsave", str(cur), str(tmp_out), "--Q", "95"], check=True, timeout=300)
        else:
            subprocess.run([vips_bin, "copy", str(cur), str(tmp_out)], check=True, timeout=300)

        os.replace(tmp_out, src_path)
        if tmp_out in tmp_files:
            tmp_files.remove(tmp_out)

        new_meta = extract_file_metadata(src_path)
        return {
            "edited": True,
            "width_px": new_meta.get("width_px"),
            "height_px": new_meta.get("height_px"),
            "file_size_bytes": new_meta.get("file_size_bytes"),
        }
    finally:
        for p in tmp_files:
            try:
                if p.exists():
                    p.unlink()
            except OSError:
                pass


def render_crop_overlay_jpeg(
    source_path: Path,
    thumb_cache_dir: Path,
    crop: dict[str, Any] | None,
    max_size: int = 900,
) -> bytes:
    """Render a JPEG preview with the proposed scanner-crop box visually highlighted."""
    thumb = generate_thumbnail(source_path, thumb_cache_dir, max_size=max_size)
    src = thumb if (thumb and thumb.is_file()) else source_path

    with Image.open(src) as im:
        img = ImageOps.exif_transpose(im).convert("RGBA")
        w, h = img.size
        if crop and crop.get("needs_crop"):
            x0 = int(round(w * float(crop["crop_x"])))
            y0 = int(round(h * float(crop["crop_y"])))
            x1 = min(w - 1, int(round(w * (float(crop["crop_x"]) + float(crop["crop_w"])))))
            y1 = min(h - 1, int(round(h * (float(crop["crop_y"]) + float(crop["crop_h"])))))

            overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
            draw = ImageDraw.Draw(overlay)
            # Dim the trimmed scanner-lid bands outside the crop box
            dim = (220, 50, 30, 85)
            if y0 > 0:
                draw.rectangle([0, 0, w, y0], fill=dim)
            if y1 < h - 1:
                draw.rectangle([0, y1, w, h], fill=dim)
            if x0 > 0:
                draw.rectangle([0, y0, x0, y1], fill=dim)
            if x1 < w - 1:
                draw.rectangle([x1, y0, w, y1], fill=dim)
            draw.rectangle([x0, y0, x1, y1], outline=(255, 92, 53, 255), width=3)
            img = Image.alpha_composite(img, overlay)

        import io

        buf = io.BytesIO()
        img.convert("RGB").save(buf, format="JPEG", quality=85, optimize=True)
        return buf.getvalue()


class NightlyReviewManager:
    """Manages nightly scan analysis (22:00 Europe/Zurich), queue persistence, and Morgen_Review.md."""

    def __init__(self, archive: Any, pricing_path: Path, schedule_time: str = DEFAULT_SCHEDULE_TIME) -> None:
        self.archive = archive
        self.pricing_path = pricing_path.resolve()
        self.schedule_time = (schedule_time or DEFAULT_SCHEDULE_TIME).strip()
        self.state_path = self.archive.state_dir / "review_queue.json"
        self.report_path = self.archive.kunst_root / MORNING_REPORT_FILENAME
        self._lock = threading.Lock()
        self._running = False
        self._last_run_at: str | None = None
        self._last_run_date: str | None = None
        self._last_error: str | None = None
        self._stop_event = threading.Event()
        self._scheduler_thread: threading.Thread | None = None

        saved = self._load_state()
        self._last_run_at = saved.get("last_run_at")
        self._last_run_date = saved.get("last_run_date")

    def _load_state(self) -> dict[str, Any]:
        if not self.state_path.is_file():
            return {"items": [], "skipped": [], "last_run_at": None, "last_run_date": None}
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data.setdefault("items", [])
                data.setdefault("skipped", [])
                return data
        except Exception:
            pass
        return {"items": [], "skipped": [], "last_run_at": None, "last_run_date": None}

    def _save_state(self, state: dict[str, Any]) -> None:
        tmp = self.state_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, self.state_path)

    def _write_morning_report(self, items: list[dict[str, Any]], run_at_local: str) -> None:
        lines = [
            "# Morgen-Review · Scans_Eingang",
            "",
            f"- **Stand:** {run_at_local} (Europe/Zurich)",
            f"- **Zeitplan:** Täglich um **{self.schedule_time} Uhr** (non-destruktiv – Zuschnitt erst bei Freigabe)",
            f"- **Bereit zur Prüfung:** **{len(items)}** Scan(s)",
            "- **Web-Freigabe:** `kunstArchiv` → Tab **04 · Freigabe**",
            "",
        ]
        if not items:
            lines.append("_Keine wartenden Scans in `Scans_Eingang`._\n")
        else:
            lines.extend(
                [
                    "| # | Datei | Maße (Netto) | Rand-Vorschlag | Foto-Index (Datum) | Preis `PEN` / `MIX` | Versand |",
                    "|---|---|---|---|---|---:|---|",
                ]
            )
            for idx, it in enumerate(items, 1):
                crop = it.get("crop_proposal") or {}
                net_dims = f"{round(crop.get('net_w_mm', it['width_mm']))} × {round(crop.get('net_h_mm', it['height_mm']))} mm"
                if crop.get("needs_crop"):
                    tm = crop.get("trimmed_mm", {})
                    parts = [f"{k[0].upper()} {v} mm" for k, v in tm.items() if v and v > 0]
                    crop_txt = "✂️ " + ", ".join(parts)
                else:
                    crop_txt = "Sauber"
                top_m = (it.get("photo_matches") or [None])[0]
                if top_m:
                    match_txt = f"{top_m['taken_date']} ({top_m['similarity_pct']} %)"
                else:
                    match_txt = "–"
                prices = it.get("price_suggestions") or {}
                pen_p = int(round(prices.get("drawing", {}).get("price_chf", 0)))
                mix_p = int(round(prices.get("mixed_media", {}).get("price_chf", 0)))
                ship = prices.get("drawing", {}).get("shipping_category", "flat_a5")
                lines.append(
                    f"| {idx} | `{it['filename']}` | {net_dims} ({it.get('format_label', '')}) | {crop_txt} | {match_txt} | CHF {pen_p} / {mix_p} | `{ship}` |"
                )

            lines.append("")
            lines.append("## Details pro Scan")
            lines.append("")
            for idx, it in enumerate(items, 1):
                crop = it.get("crop_proposal") or {}
                lines.append(f"### {idx}. `{it['filename']}`")
                lines.append(f"- **Pfad:** `{it['rel_path']}` ({it['width_px']} × {it['height_px']} px @ {it['dpi']} DPI)")
                lines.append(
                    f"- **Maße:** {round(it['width_mm'])} × {round(it['height_mm'])} mm → Netto nach Zuschnitt: **{round(crop.get('net_w_mm', it['width_mm']))} × {round(crop.get('net_h_mm', it['height_mm']))} mm** (`{it.get('format_label', '')}`)"
                )
                lines.append(f"- **Farbstimmung (Entwurf):** {it.get('color_mood', '')}")
                if it.get("suggested_date"):
                    lines.append(f"- **Datum-Vorschlag:** `{it['suggested_date']}` ({it.get('suggested_date_reason', '')})")
                matches = it.get("photo_matches") or []
                if matches:
                    lines.append("- **Foto-Index-Treffer:**")
                    for m in matches[:3]:
                        lines.append(f"  - **{m['similarity_pct']} %** · `{m['taken_date']}` ({m['date_source']}) · `{m['rel_path']}`")
                lines.append("")

        tmp = self.report_path.with_suffix(".md.tmp")
        tmp.write_text("\n".join(lines), encoding="utf-8")
        os.replace(tmp, self.report_path)

    def _analyze_scan(self, scan_info: dict[str, Any], pricing_cfg: dict[str, Any]) -> dict[str, Any]:
        rel_path = scan_info["rel_path"]
        abs_path = self.archive.resolve_safe_file(rel_path)
        st = abs_path.stat()
        dpi = infer_dpi(scan_info)
        w_px = int(scan_info.get("width_px") or 0)
        h_px = int(scan_info.get("height_px") or 0)
        w_mm, h_mm = px_to_mm(w_px, h_px, dpi)

        crop = detect_scanner_crop(abs_path, self.archive.thumb_cache_dir, dpi=dpi)
        net_w = float(crop.get("net_w_mm", w_mm))
        net_h = float(crop.get("net_h_mm", h_mm))
        color_mood = analyze_color_mood(abs_path, self.archive.thumb_cache_dir, crop=crop)

        matches: list[dict[str, Any]] = []
        try:
            search_res = self.archive.photo_matcher.search_similar(abs_path, top_k=3)
            matches = search_res.get("matches", []) if isinstance(search_res, dict) else []
        except Exception:
            matches = []

        suggested_date = ""
        suggested_date_reason = ""
        if matches and int(matches[0].get("similarity_pct", 0)) >= 88 and matches[0].get("taken_date"):
            suggested_date = str(matches[0]["taken_date"])
            suggested_date_reason = f"Foto-Index {matches[0]['similarity_pct']} % ({matches[0]['filename']})"
        elif scan_info.get("exif_date"):
            suggested_date = str(scan_info["exif_date"])
            suggested_date_reason = "EXIF"

        price_suggestions: dict[str, Any] = {}
        for cat_slug in ("drawing", "mixed_media", "cyanotype", "pinhole", "solargraphy", "relief_3d", "print"):
            price_suggestions[cat_slug] = calculate_price_and_shipping(
                net_w, net_h, cat_slug, "Ohne Rahmen", pricing_cfg
            )

        return {
            "rel_path": rel_path,
            "filename": scan_info["filename"],
            "mtime_ns": st.st_mtime_ns,
            "size_bytes": st.st_size,
            "width_px": w_px,
            "height_px": h_px,
            "dpi": dpi,
            "width_mm": round(w_mm, 1),
            "height_mm": round(h_mm, 1),
            "format_label": infer_format_label(net_w, net_h),
            "crop_proposal": crop,
            "color_mood": color_mood,
            "photo_matches": matches,
            "suggested_date": suggested_date,
            "suggested_date_reason": suggested_date_reason,
            "suggested_category": "drawing",
            "price_suggestions": price_suggestions,
            "analyzed_at": datetime.now(LOCAL_TZ).strftime("%Y-%m-%d %H:%M:%S"),
        }

    def run_review_sync(self, force: bool = False) -> dict[str, Any]:
        """Analyze all waiting scans in Scans_Eingang, reusing cached entries for unchanged files."""
        with self._lock:
            self._running = True
            self._last_error = None
            try:
                scans = [s for s in self.archive.list_scans() if s.get("is_image")]
                # Chronological order (oldest scan first)
                scans.sort(key=lambda s: s.get("filename", ""))
                pricing_cfg = load_pricing_config(self.pricing_path)

                old_state = self._load_state()
                skipped_set = set(old_state.get("skipped", []))
                old_by_key = {
                    (it["rel_path"], it.get("mtime_ns"), it.get("size_bytes")): it
                    for it in old_state.get("items", [])
                    if isinstance(it, dict) and it.get("rel_path")
                }

                items: list[dict[str, Any]] = []
                active_rels = set()
                for s in scans:
                    rel = s["rel_path"]
                    active_rels.add(rel)
                    if rel in skipped_set and not force:
                        continue
                    try:
                        abs_p = self.archive.resolve_safe_file(rel)
                        st = abs_p.stat()
                        key = (rel, st.st_mtime_ns, st.st_size)
                        if not force and key in old_by_key:
                            items.append(old_by_key[key])
                        else:
                            items.append(self._analyze_scan(s, pricing_cfg))
                    except Exception as exc:
                        self._last_error = f"{s.get('filename')}: {exc}"

                # Prune skipped entries that are no longer in Scans_Eingang
                clean_skipped = sorted(r for r in skipped_set if r in active_rels)
                now_local = datetime.now(LOCAL_TZ)
                run_at_str = now_local.strftime("%Y-%m-%d %H:%M:%S")
                run_date_str = now_local.strftime("%Y-%m-%d")

                new_state = {
                    "items": items,
                    "skipped": clean_skipped,
                    "last_run_at": run_at_str,
                    "last_run_date": run_date_str,
                    "schedule_time": self.schedule_time,
                }
                self._save_state(new_state)
                self._write_morning_report(items, run_at_str)
                self._last_run_at = run_at_str
                self._last_run_date = run_date_str
                return self.get_queue()
            except Exception as exc:
                self._last_error = str(exc)
                raise
            finally:
                self._running = False

    def start_review_background(self, force: bool = False) -> dict[str, Any]:
        if self._running:
            return self.get_queue()
        t = threading.Thread(target=self.run_review_sync, kwargs={"force": force}, daemon=True)
        t.start()
        return self.get_queue()

    def get_queue(self) -> dict[str, Any]:
        """Return currently prepared morning review items (auto-pruning already-processed scans)."""
        state = self._load_state()
        scans_dir = self.archive.kunst_root / "Scans_Eingang"
        existing_rels = set()
        if scans_dir.is_dir():
            for p in scans_dir.iterdir():
                if p.is_file() and not p.name.startswith(".") and p.suffix.lower() in IMAGE_EXTENSIONS:
                    existing_rels.add(p.relative_to(self.archive.kunst_root).as_posix())

        live_items = [it for it in state.get("items", []) if it.get("rel_path") in existing_rels]
        skipped = [r for r in state.get("skipped", []) if r in existing_rels]
        unprepared_count = len([r for r in existing_rels if r not in {it["rel_path"] for it in live_items} and r not in skipped])

        return {
            "running": self._running,
            "schedule_time": self.schedule_time,
            "timezone": "Europe/Zurich",
            "last_run_at": self._last_run_at or state.get("last_run_at"),
            "last_error": self._last_error,
            "report_path": MORNING_REPORT_FILENAME,
            "total_inbox_scans": len(existing_rels),
            "unprepared_count": unprepared_count,
            "items": live_items,
        }

    def skip_item(self, rel_path: str) -> dict[str, Any]:
        with self._lock:
            state = self._load_state()
            skipped = set(state.get("skipped", []))
            skipped.add(rel_path)
            state["skipped"] = sorted(skipped)
            state["items"] = [it for it in state.get("items", []) if it.get("rel_path") != rel_path]
            self._save_state(state)
            self._write_morning_report(state["items"], datetime.now(LOCAL_TZ).strftime("%Y-%m-%d %H:%M:%S"))
        return self.get_queue()

    def approve_item(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Execute optional lossless 48-bit rotate/crop, archive scan, and optionally publish Endless draft."""
        rel_path = str(payload.get("rel_path", "")).strip()
        if not rel_path:
            raise ValueError("rel_path fehlt.")

        src_file = self.archive.resolve_safe_file(rel_path)
        state = self._load_state()
        queue_item = next((it for it in state.get("items", []) if it.get("rel_path") == rel_path), None)

        rot90 = int(payload.get("rot90", 0) or 0) % 360
        apply_crop = bool(payload.get("apply_crop", False))
        crop = payload.get("crop") or (queue_item.get("crop_proposal") if queue_item else None) or {}

        edit_info: dict[str, Any] = {"edited": False}
        if rot90 != 0 or (apply_crop and crop.get("needs_crop")):
            # If rotating AND applying a crop detected on the unrotated image:
            # apply crop FIRST on unrotated coords, then rotate, OR map coords!
            # Doing crop first (if apply_crop) then rot90 guarantees the unrotated crop box matches 100%.
            if apply_crop and crop.get("needs_crop"):
                edit_info = apply_lossless_edit_48bit(
                    src_file,
                    rot90=0,
                    crop_x=float(crop.get("crop_x", 0.0)),
                    crop_y=float(crop.get("crop_y", 0.0)),
                    crop_w=float(crop.get("crop_w", 1.0)),
                    crop_h=float(crop.get("crop_h", 1.0)),
                    tmp_dir=self.archive.state_dir,
                )
            if rot90 != 0:
                edit_info = apply_lossless_edit_48bit(
                    src_file,
                    rot90=rot90,
                    tmp_dir=self.archive.state_dir,
                )

        # Re-read exact post-edit dimensions
        final_meta = extract_file_metadata(src_file)
        dpi = infer_dpi(final_meta)
        w_mm, h_mm = px_to_mm(int(final_meta.get("width_px") or 0), int(final_meta.get("height_px") or 0), dpi)
        dims_str = str(payload.get("dimensions_mm") or "").strip() or f"{int(round(w_mm))} x {int(round(h_mm))} mm"

        category = str(payload.get("category") or "drawing").strip()
        framing_status = str(payload.get("framing_status") or "Ohne Rahmen").strip()
        pricing_cfg = load_pricing_config(self.pricing_path)
        derived = calculate_price_and_shipping(w_mm, h_mm, category, framing_status, pricing_cfg)

        process_payload = {
            "rel_path": rel_path,
            "category": category,
            "created_date": str(payload.get("created_date", "")).strip(),
            "title_de": str(payload.get("title_de", "")).strip(),
            "material_spec": str(payload.get("material_spec", "")).strip(),
            "medium": str(payload.get("medium", "")).strip(),
            "framing_status": framing_status,
            "dimensions_mm": dims_str,
            "format_label": str(payload.get("format_label") or derived["format_label"]).strip(),
            "color_mood": str(payload.get("color_mood") or (queue_item.get("color_mood") if queue_item else "")).strip(),
            "description_de": str(payload.get("description_de", "")).strip(),
            "price_chf": payload.get("price_chf") if payload.get("price_chf") not in (None, "") else derived["price_chf"],
            "shipping_category": str(payload.get("shipping_category") or derived["shipping_category"]).strip(),
        }

        artwork = self.archive.process_scan(process_payload)

        publish_endless = bool(payload.get("publish_endless", True))
        endless_res: dict[str, Any] | None = None
        endless_error: str | None = None
        if publish_endless:
            try:
                pub = self.archive.publish_to_endless(
                    rel_dir=artwork["rel_dir"],
                    is_published=False,
                    title_de=process_payload["title_de"] or None,
                )
                artwork = pub
                endless_res = pub.get("endless")
            except Exception as exc:
                endless_error = str(exc)

        # Remove approved item from queue & refresh Morgen_Review.md
        with self._lock:
            cur_state = self._load_state()
            cur_state["items"] = [it for it in cur_state.get("items", []) if it.get("rel_path") != rel_path]
            self._save_state(cur_state)
            self._write_morning_report(cur_state["items"], datetime.now(LOCAL_TZ).strftime("%Y-%m-%d %H:%M:%S"))

        return {
            "artwork": artwork,
            "edit": edit_info,
            "endless": endless_res,
            "endless_error": endless_error,
            "queue": self.get_queue(),
        }

    def start_nightly_scheduler(self) -> None:
        """Start the lightweight background daemon that triggers daily at schedule_time (Europe/Zurich)."""
        if self._scheduler_thread and self._scheduler_thread.is_alive():
            return

        def _loop() -> None:
            while not self._stop_event.wait(timeout=30.0):
                try:
                    now = datetime.now(LOCAL_TZ)
                    hhmm = now.strftime("%H:%M")
                    today = now.strftime("%Y-%m-%d")
                    if hhmm >= self.schedule_time and self._last_run_date != today and not self._running:
                        scans = [s for s in self.archive.list_scans() if s.get("is_image")]
                        if scans:
                            print(f"[kunstArchiv] Abend-Job ({self.schedule_time}): bereite {len(scans)} Scan(s) vor...", flush=True)
                            self.run_review_sync(force=False)
                            print("[kunstArchiv] Abend-Job abgeschlossen -> Morgen_Review.md aktualisiert.", flush=True)
                        else:
                            # Mark today as checked so empty inbox doesn't re-trigger every 30s
                            self._last_run_date = today
                except Exception as exc:
                    print(f"[kunstArchiv] Abend-Job Fehler: {exc}", flush=True)

        self._scheduler_thread = threading.Thread(target=_loop, name="nightly-review-scheduler", daemon=True)
        self._scheduler_thread.start()

    def stop_nightly_scheduler(self) -> None:
        self._stop_event.set()
