"""Image metadata extraction (EXIF, GPS, DPI, dimensions) and fast thumbnail generation."""

from __future__ import annotations

import hashlib
import shutil
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any

from PIL import ExifTags, Image, ImageOps

# Allow large 1200-DPI scans (e.g. A3/A4 1200 DPI > 130 MP)
Image.MAX_IMAGE_PIXELS = 600_000_000

IMAGE_EXTENSIONS = {
    ".tif",
    ".tiff",
    ".jpg",
    ".jpeg",
    ".png",
    ".webp",
    ".bmp",
    ".gif",
}

PREVIEWABLE_EXTENSIONS = IMAGE_EXTENSIONS | {".psd", ".heic", ".heif"}


def _rational_to_float(val: Any) -> float | None:
    try:
        if hasattr(val, "numerator") and hasattr(val, "denominator"):
            return float(val.numerator) / float(val.denominator) if val.denominator else None
        if isinstance(val, tuple) and len(val) == 2:
            return float(val[0]) / float(val[1]) if val[1] else None
        return float(val)
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def _dms_to_decimal(dms: Any, ref: str | None) -> float | None:
    if not isinstance(dms, (tuple, list)) or len(dms) != 3:
        return None
    deg = _rational_to_float(dms[0])
    minutes = _rational_to_float(dms[1])
    seconds = _rational_to_float(dms[2])
    if deg is None or minutes is None or seconds is None:
        return None
    dec = deg + (minutes / 60.0) + (seconds / 3600.0)
    if ref and str(ref).upper() in ("S", "W"):
        dec = -abs(dec)
    return round(dec, 6)


def _parse_exif_date(raw: Any) -> str | None:
    if not raw:
        return None
    text = str(raw).strip()
    for fmt in ("%Y:%m:%d %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y:%m:%d", "%Y-%m-%d"):
        try:
            dt = datetime.strptime(text[:19], fmt)
            return dt.strftime("%Y-%m-%d")
        except ValueError:
            continue
    return None


def extract_file_metadata(file_path: Path) -> dict[str, Any]:
    """Extract filesystem, image, EXIF, and GPS metadata safely without modifying the file."""
    stat = file_path.stat()
    meta: dict[str, Any] = {
        "filename": file_path.name,
        "extension": file_path.suffix.lower(),
        "file_size_bytes": stat.st_size,
        "modified_at": datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
        "modified_date": datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d"),
        "is_image": file_path.suffix.lower() in PREVIEWABLE_EXTENSIONS,
    }

    if file_path.suffix.lower() not in IMAGE_EXTENSIONS:
        return meta

    try:
        with Image.open(file_path) as img:
            meta["width_px"] = img.width
            meta["height_px"] = img.height
            meta["color_mode"] = img.mode
            meta["format"] = img.format

            dpi_info = img.info.get("dpi")
            if isinstance(dpi_info, (tuple, list)) and len(dpi_info) >= 1:
                dpi_val = _rational_to_float(dpi_info[0])
                if dpi_val and dpi_val > 0:
                    meta["dpi"] = round(dpi_val)

            exif = img.getexif()
            if exif:
                tag_map = {ExifTags.TAGS.get(k, str(k)): v for k, v in exif.items()}
                make = str(tag_map.get("Make", "")).strip()
                model = str(tag_map.get("Model", "")).strip()
                if model:
                    camera = model if (make and make.lower() in model.lower()) else f"{make} {model}".strip()
                    meta["exif_camera"] = camera

                # Sub-IFD ExifOffset (0x8769)
                exif_ifd = {}
                try:
                    exif_ifd = exif.get_ifd(0x8769) or {}
                except Exception:
                    exif_ifd = {}
                exif_named = {ExifTags.TAGS.get(k, str(k)): v for k, v in exif_ifd.items()}

                dt_raw = (
                    exif_named.get("DateTimeOriginal")
                    or exif_named.get("DateTimeDigitized")
                    or tag_map.get("DateTime")
                )
                if dt_raw:
                    meta["exif_datetime"] = str(dt_raw).strip()
                    parsed_date = _parse_exif_date(dt_raw)
                    if parsed_date:
                        meta["exif_date"] = parsed_date

                lens = str(exif_named.get("LensModel", "")).strip()
                if lens:
                    meta["exif_lens"] = lens

                fnumber = _rational_to_float(exif_named.get("FNumber"))
                if fnumber:
                    meta["exif_aperture"] = f"f/{fnumber:g}"

                exp = _rational_to_float(exif_named.get("ExposureTime"))
                if exp:
                    if exp < 1:
                        meta["exif_exposure"] = f"1/{round(1 / exp)} s"
                    else:
                        meta["exif_exposure"] = f"{exp:g} s"

                iso = exif_named.get("ISOSpeedRatings") or exif_named.get("PhotographicSensitivity")
                if iso:
                    meta["exif_iso"] = int(iso) if not isinstance(iso, (tuple, list)) else int(iso[0])

                # GPS Sub-IFD (0x8825)
                gps_ifd = {}
                try:
                    gps_ifd = exif.get_ifd(0x8825) or {}
                except Exception:
                    gps_ifd = {}
                if gps_ifd:
                    gps_named = {ExifTags.GPSTAGS.get(k, str(k)): v for k, v in gps_ifd.items()}
                    lat = _dms_to_decimal(gps_named.get("GPSLatitude"), gps_named.get("GPSLatitudeRef"))
                    lon = _dms_to_decimal(gps_named.get("GPSLongitude"), gps_named.get("GPSLongitudeRef"))
                    if lat is not None and lon is not None:
                        meta["gps_lat"] = lat
                        meta["gps_lon"] = lon
                        meta["coordinates"] = f"{lat:.6f}, {lon:.6f}"
    except Exception as exc:
        meta["metadata_warning"] = exc.__class__.__name__

    return meta


def generate_thumbnail(source_path: Path, cache_dir: Path, max_size: int = 900) -> Path | None:
    """Create and cache a lightweight JPEG web preview (handles large 48-bit TIFFs via libvips or Pillow)."""
    if not source_path.is_file() or source_path.suffix.lower() not in PREVIEWABLE_EXTENSIONS:
        return None

    cache_dir.mkdir(parents=True, exist_ok=True)
    stat = source_path.stat()
    cache_key = hashlib.sha256(
        f"{source_path.resolve()}:{stat.st_mtime_ns}:{stat.st_size}:{max_size}".encode("utf-8")
    ).hexdigest()[:24]
    out_path = cache_dir / f"{cache_key}.jpg"
    if out_path.is_file() and out_path.stat().st_size > 0:
        return out_path

    tmp_path = cache_dir / f"{cache_key}.tmp.jpg"

    # Prefer vipsthumbnail when available (fast & low-RAM on 48-bit 1200-DPI TIFFs)
    vips_bin = shutil.which("vipsthumbnail")
    if vips_bin:
        try:
            subprocess.run(
                [
                    vips_bin,
                    str(source_path),
                    "--size",
                    f"{max_size}x{max_size}",
                    "-o",
                    f"{tmp_path}[Q=82,strip]",
                ],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=20,
            )
            if tmp_path.is_file() and tmp_path.stat().st_size > 0:
                tmp_path.replace(out_path)
                return out_path
        except Exception:
            tmp_path.unlink(missing_ok=True)

    # Fallback: Pillow thumbnail (with 16-bit grayscale normalization)
    try:
        with Image.open(source_path) as img:
            img = ImageOps.exif_transpose(img)
            if img.mode.startswith("I;16") or img.mode == "I":
                # Convert to 32-bit int mode first so linear scaling works across all Pillow versions
                img = img.convert("I").point(lambda p: p * (1.0 / 256.0)).convert("L").convert("RGB")
            elif img.mode not in ("RGB", "L"):
                img = img.convert("RGB")
            elif img.mode == "L":
                img = img.convert("RGB")

            img.thumbnail((max_size, max_size), Image.Resampling.LANCZOS)
            img.save(tmp_path, format="JPEG", quality=82, optimize=True)
            tmp_path.replace(out_path)
            return out_path
    except Exception:
        tmp_path.unlink(missing_ok=True)
        return None
