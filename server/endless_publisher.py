"""Publish artworks from kunstArchiv directly to amZeichnen.ch (endless / Supabase).

Generates web assets locally in 03_export/:
  - endless_dither_384.png  (384px 1-bit Apple Macintosh Atkinson error diffusion)
  - endless_color_800.webp  (800px WebP color feed image)
  - endless_hd_2000.webp    (2000px WebP HD lightbox image)

Uploads the assets to Supabase Storage (`public-artworks`) and upserts the
artwork record into `public.artworks` (`on_conflict=artwork_code`).
Defaults to `is_published=False` so visibility on the live roll is controlled in /admin.
"""

from __future__ import annotations

import json
import os
import re
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps

Image.MAX_IMAGE_PIXELS = 600_000_000

DEFAULT_SUPABASE_URL = "https://ewnwdmhyiwununfwukko.supabase.co"
DEFAULT_STORAGE_BUCKET = "public-artworks"
ALLOWED_ENDLESS_STATUSES = {"available", "reserved", "sold", "not_for_sale", "draft"}
ALLOWED_SHIPPING_CATEGORIES = {"flat_a5", "flat_a3", "tube_oversize", "wood_crate", "pickup_only"}
ALLOWED_EDITION_TYPES = {"original", "limited_edition", "open_print", "drop_bundle"}


def _read_supabase_key() -> str:
    return (
        os.environ.get("SUPABASE_SECRET_KEY", "").strip()
        or os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "").strip()
    )


def _supabase_auth_headers(api_key: str) -> dict[str, str]:
    """Build headers supporting both new `sb_secret_...` keys (apikey-only) and legacy JWT `service_role` keys."""
    headers = {"apikey": api_key}
    if not api_key.startswith("sb_secret_"):
        headers["Authorization"] = f"Bearer {api_key}"
    return headers


def get_supabase_config() -> dict[str, Any]:
    """Return Supabase connection config from environment (never exposes the key itself)."""
    url = os.environ.get("SUPABASE_URL", DEFAULT_SUPABASE_URL).strip().rstrip("/")
    key = _read_supabase_key()
    bucket = os.environ.get("SUPABASE_STORAGE_BUCKET", DEFAULT_STORAGE_BUCKET).strip() or DEFAULT_STORAGE_BUCKET
    key_format = "sb_secret" if key.startswith("sb_secret_") else ("legacy_jwt" if key else "none")
    return {
        "supabase_url": url,
        "storage_bucket": bucket,
        "configured": bool(url and key),
        "key_format": key_format,
    }


def _slugify_endless(code: str, title_de: str) -> str:
    """Build a URL-safe slug matching endless/index.html."""
    raw = code if (not title_de or title_de.strip().upper() == code.strip().upper()) else f"{code}-{title_de}"
    replacements = {
        "ä": "ae",
        "ö": "oe",
        "ü": "ue",
        "Ä": "ae",
        "Ö": "oe",
        "Ü": "ue",
        "ß": "ss",
    }
    text = raw.strip()
    for src, dst in replacements.items():
        text = text.replace(src, dst)
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii").lower()
    text = re.sub(r"[^a-z0-9]+", "-", text).strip("-")
    return text or code.lower()


def _load_rgb_image(source_path: Path) -> Image.Image:
    """Load an 8-bit or 16-bit/48-bit image safely as an 8-bit RGB Pillow Image."""
    try:
        import cv2
        import numpy as np

        raw = cv2.imread(str(source_path), cv2.IMREAD_UNCHANGED)
        if raw is not None:
            if raw.ndim == 2:
                rgb = cv2.cvtColor(raw, cv2.COLOR_GRAY2RGB)
            elif raw.shape[2] == 4:
                rgb = cv2.cvtColor(raw, cv2.COLOR_BGRA2RGB)
            else:
                rgb = cv2.cvtColor(raw, cv2.COLOR_BGR2RGB)
            if rgb.dtype == np.uint16:
                rgb = (rgb >> 8).astype(np.uint8)
            elif rgb.dtype != np.uint8:
                rgb = np.clip(rgb, 0, 255).astype(np.uint8)
            return Image.fromarray(rgb, mode="RGB")
    except Exception:
        pass

    with Image.open(source_path) as raw_img:
        img = ImageOps.exif_transpose(raw_img)
        if img.mode.startswith("I;16") or img.mode == "I":
            img = img.convert("I").point(lambda p: p * (1.0 / 256.0)).convert("L").convert("RGB")
        elif img.mode != "RGB":
            img = img.convert("RGB")
        return img.copy()


def _resize_to_width(img: Image.Image, max_width: int, min_height: int = 1) -> Image.Image:
    w, h = img.size
    if w <= 0 or h <= 0:
        raise ValueError("Ungültige Bilddimensionen.")
    scale = min(1.0, max_width / float(w)) if max_width > 384 else (max_width / float(w))
    new_w = max(1, int(round(w * scale)))
    new_h = max(min_height, int(round(h * scale)))
    if (new_w, new_h) == (w, h):
        return img.copy()
    return img.resize((new_w, new_h), Image.Resampling.LANCZOS)


def generate_atkinson_dither(
    rgb_img: Image.Image,
    target_width: int = 384,
    contrast: float = 1.15,
    threshold: int = 128,
) -> Image.Image:
    """Create a 384px 1-bit Atkinson dithered image matching endless/index.html (pure Pillow)."""
    resized = _resize_to_width(rgb_img, target_width, min_height=120)
    gray = resized.convert("L")
    w, h = gray.size
    raw_pixels = gray.tobytes()

    # Apply contrast boost around midpoint 128 (matches endless/index.html)
    c = float(contrast)
    buf = [
        [max(0.0, min(255.0, (raw_pixels[y * w + x] - 128.0) * c + 128.0)) for x in range(w)]
        for y in range(h)
    ]
    out_bytes = bytearray(w * h)
    thresh = float(threshold)

    for y in range(h):
        row = buf[y]
        row_p1 = buf[y + 1] if y + 1 < h else None
        row_p2 = buf[y + 2] if y + 2 < h else None
        row_off = y * w
        for x in range(w):
            old_val = row[x]
            if old_val < thresh:
                new_val = 0.0
                out_bytes[row_off + x] = 0
            else:
                new_val = 255.0
                out_bytes[row_off + x] = 255
            step = (old_val - new_val) * 0.125  # Atkinson 1/8 error diffusion
            if x + 1 < w:
                row[x + 1] += step
            if x + 2 < w:
                row[x + 2] += step
            if row_p1 is not None:
                if x > 0:
                    row_p1[x - 1] += step
                row_p1[x] += step
                if x + 1 < w:
                    row_p1[x + 1] += step
            if row_p2 is not None:
                row_p2[x] += step

    return Image.frombytes("L", (w, h), bytes(out_bytes)).convert("1", dither=Image.Dither.NONE)


def generate_endless_web_assets(source_path: Path, export_dir: Path) -> dict[str, Path]:
    """Generate 384px 1-bit Atkinson PNG, 800px WebP, and 2000px HD WebP in 03_export/."""
    if not source_path.is_file():
        raise FileNotFoundError(f"Quelldatei nicht gefunden: {source_path.name}")

    export_dir.mkdir(parents=True, exist_ok=True)
    rgb = _load_rgb_image(source_path)

    dither_path = export_dir / "endless_dither_384.png"
    color_path = export_dir / "endless_color_800.webp"
    hd_path = export_dir / "endless_hd_2000.webp"

    dither_img = generate_atkinson_dither(rgb, target_width=384, contrast=1.15, threshold=128)
    dither_img.save(dither_path, format="PNG", optimize=True)

    color_img = _resize_to_width(rgb, max_width=800)
    color_img.save(color_path, format="WEBP", quality=85, method=4)

    hd_img = _resize_to_width(rgb, max_width=2000)
    hd_img.save(hd_path, format="WEBP", quality=88, method=4)

    return {
        "dither": dither_path,
        "color": color_path,
        "hd": hd_path,
    }


def build_endless_payload(
    meta: dict[str, Any],
    description_de: str,
    category_name_de: str,
    image_dither_url: str,
    image_color_url: str,
    image_hd_url: str,
    *,
    is_published: bool = False,
    title_override: str | None = None,
    status_override: str | None = None,
) -> dict[str, Any]:
    """Build a Supabase `public.artworks` payload strictly matching the endless DB schema."""
    code = str(meta.get("artwork_code", "")).strip().upper()
    if not code:
        raise ValueError("artwork_code fehlt in info.md.")

    title_de = str(title_override if title_override is not None else meta.get("title_de") or "").strip()
    if not title_de:
        title_de = code

    price_raw = meta.get("price_chf")
    if price_raw in (None, ""):
        raise ValueError("price_chf fehlt in info.md. Bitte zuerst Preis festlegen.")
    price_chf = round(max(0.0, float(price_raw)), 2)

    created_date = str(meta.get("created_date", "")).strip()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", created_date):
        raise ValueError("created_date fehlt oder ungültig (YYYY-MM-DD).")
    created_year = int(meta.get("created_year") or created_date[:4])

    raw_status = str(status_override or meta.get("status") or "available").strip().lower()
    if raw_status == "draft" and not status_override:
        # Use 'available' in endless while visibility is controlled via is_published=false
        status = "available"
    elif raw_status in ALLOWED_ENDLESS_STATUSES:
        status = raw_status
    else:
        status = "available"

    shipping = str(meta.get("shipping_category") or "flat_a5").strip()
    if shipping not in ALLOWED_SHIPPING_CATEGORIES:
        shipping = "flat_a5"

    edition_size = max(1, int(meta.get("edition_size") or 1))
    edition_remaining = max(0, int(meta.get("edition_remaining") if meta.get("edition_remaining") is not None else edition_size))
    edition_type = str(meta.get("edition_type") or ("limited_edition" if edition_size > 1 else "original")).strip()
    if edition_type not in ALLOWED_EDITION_TYPES:
        edition_type = "original"

    medium = str(meta.get("medium") or category_name_de or "Original").strip()
    material_spec = str(meta.get("material_spec") or "").strip() or None
    dimensions_mm = str(meta.get("dimensions_mm") or "Original").strip()
    framing_status = str(meta.get("framing_status") or "Ohne Rahmen").strip()

    payload: dict[str, Any] = {
        "artwork_code": code,
        "slug": _slugify_endless(code, title_de),
        "title_de": title_de,
        "title_en": str(meta.get("title_en") or "").strip() or None,
        "description_de": (description_de or "").strip(),
        "category": str(meta.get("category") or "drawing").strip(),
        "series_code": str(meta.get("series_code") or "").strip() or None,
        "series_name": str(meta.get("series_name") or "").strip() or "Atelier-Serie",
        "created_date": created_date,
        "created_year": created_year,
        "medium": medium,
        "material_spec": material_spec,
        "paper_type": material_spec,
        "framing_status": framing_status,
        "dimensions_mm": dimensions_mm,
        "format_label": str(meta.get("format_label") or "").strip() or "Original",
        "exposure_time": str(meta.get("exposure_time") or "").strip() or None,
        "uv_source": str(meta.get("uv_source") or "").strip() or None,
        "aperture": str(meta.get("aperture") or "").strip() or None,
        "coordinates": str(meta.get("coordinates") or "").strip() or None,
        "solargraphy_map_id": str(meta.get("solargraphy_map_id") or "").strip() or None,
        "color_mood": str(meta.get("color_mood") or "").strip() or None,
        "edition_type": edition_type,
        "edition_size": edition_size,
        "edition_remaining": edition_remaining,
        "price_chf": price_chf,
        "shipping_category": shipping,
        "status": status,
        "image_dither_url": image_dither_url,
        "image_color_url": image_color_url,
        "image_hd_url": image_hd_url,
        "dither_config": {"algorithm": "atkinson", "threshold": 128, "contrast": 1.15},
        "is_published": bool(is_published),
    }
    return payload


def _http_request(
    url: str,
    method: str,
    headers: dict[str, str],
    body: bytes,
    timeout: int = 30,
) -> tuple[int, bytes]:
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:500]
        raise RuntimeError(f"Supabase HTTP {exc.code}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Supabase Verbindungsfehler: {exc.reason}") from exc


def upload_asset_to_supabase(
    supabase_url: str,
    service_key: str,
    bucket: str,
    object_path: str,
    file_path: Path,
    content_type: str,
) -> str:
    """Upload a single file to Supabase Storage and return its public URL."""
    encoded_path = "/".join(urllib.parse.quote(seg, safe="") for seg in object_path.strip("/").split("/"))
    upload_url = f"{supabase_url}/storage/v1/object/{bucket}/{encoded_path}"
    headers = {
        **_supabase_auth_headers(service_key),
        "Content-Type": content_type,
        "x-upsert": "true",
    }
    _http_request(upload_url, "POST", headers, file_path.read_bytes(), timeout=45)
    return f"{supabase_url}/storage/v1/object/public/{bucket}/{encoded_path}"


def upsert_artwork_in_supabase(
    supabase_url: str,
    service_key: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    """Upsert an artwork row into public.artworks via Supabase PostgREST."""
    url = f"{supabase_url}/rest/v1/artworks?on_conflict=artwork_code"
    headers = {
        **_supabase_auth_headers(service_key),
        "Content-Type": "application/json",
        "Prefer": "resolution=merge-duplicates,return=representation",
    }
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    _, resp_bytes = _http_request(url, "POST", headers, body, timeout=30)
    parsed = json.loads(resp_bytes.decode("utf-8")) if resp_bytes else {}
    if isinstance(parsed, list) and parsed:
        return parsed[0]
    return parsed if isinstance(parsed, dict) else {"raw": parsed}


def publish_artwork_to_endless(
    source_image: Path,
    export_dir: Path,
    meta: dict[str, Any],
    description_de: str,
    category_name_de: str,
    *,
    is_published: bool = False,
    title_override: str | None = None,
    status_override: str | None = None,
    export_only: bool = False,
) -> dict[str, Any]:
    """Generate web assets locally and (unless export_only) upload + upsert to Supabase."""
    assets = generate_endless_web_assets(source_image, export_dir)

    if export_only:
        return {
            "mode": "export_only",
            "exported_files": {k: p.name for k, p in assets.items()},
            "is_published": bool(is_published),
        }

    supabase_url = os.environ.get("SUPABASE_URL", DEFAULT_SUPABASE_URL).strip().rstrip("/")
    service_key = _read_supabase_key()
    bucket = os.environ.get("SUPABASE_STORAGE_BUCKET", DEFAULT_STORAGE_BUCKET).strip() or DEFAULT_STORAGE_BUCKET

    if not service_key:
        raise ValueError(
            "SUPABASE_SECRET_KEY (bzw. SUPABASE_SERVICE_ROLE_KEY) ist nicht gesetzt. "
            "Bitte Secret Key in /home/ods/projekte/kunstArchiv/.env eintragen und Container neu starten."
        )

    code = str(meta.get("artwork_code", "")).strip().upper()
    if not code:
        raise ValueError("artwork_code fehlt in info.md.")

    ts = int(time.time() * 1000)
    dither_url = upload_asset_to_supabase(
        supabase_url, service_key, bucket, f"artworks/{code}/dither_384_{ts}.png", assets["dither"], "image/png"
    )
    color_url = upload_asset_to_supabase(
        supabase_url, service_key, bucket, f"artworks/{code}/color_feed_800_{ts}.webp", assets["color"], "image/webp"
    )
    hd_url = upload_asset_to_supabase(
        supabase_url, service_key, bucket, f"artworks/{code}/hd_2000_{ts}.webp", assets["hd"], "image/webp"
    )

    payload = build_endless_payload(
        meta=meta,
        description_de=description_de,
        category_name_de=category_name_de,
        image_dither_url=dither_url,
        image_color_url=color_url,
        image_hd_url=hd_url,
        is_published=is_published,
        title_override=title_override,
        status_override=status_override,
    )
    remote_row = upsert_artwork_in_supabase(supabase_url, service_key, payload)
    return {
        "mode": "published",
        "artwork_code": code,
        "title_de": payload["title_de"],
        "is_published": payload["is_published"],
        "status": payload["status"],
        "price_chf": payload["price_chf"],
        "shipping_category": payload["shipping_category"],
        "image_dither_url": dither_url,
        "image_color_url": color_url,
        "image_hd_url": hd_url,
        "exported_files": {k: p.name for k, p in assets.items()},
        "remote_id": remote_row.get("id") if isinstance(remote_row, dict) else None,
    }
