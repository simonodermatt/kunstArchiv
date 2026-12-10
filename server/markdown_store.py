"""Zero-dependency YAML-frontmatter + Markdown parser and serializer for info.md."""

from __future__ import annotations

import json
import re
from typing import Any


FIELD_ORDER = [
    # Pflicht & Auto-ID
    "artwork_code",
    "days_since_birth",
    "created_date",
    "created_year",
    "category",
    "folder_group",
    # Titel & Serie
    "title_de",
    "title_en",
    "series_name",
    "series_code",
    # Physisch & Analog (endless)
    "medium",
    "material_spec",
    "dimensions_mm",
    "format_label",
    "framing_status",
    "color_mood",
    # Foto & Solargrafie
    "location_name",
    "coordinates",
    "exposure_start",
    "exposure_end",
    "exposure_time",
    "camera_can",
    "aperture",
    "uv_source",
    "solargraphy_map_id",
    # Edition, Preis & Status (endless)
    "edition_type",
    "edition_size",
    "edition_remaining",
    "price_chf",
    "shipping_category",
    "status",
    "is_published",
    "tags",
    # Automatische Dateidaten (schreibgeschuetzt)
    "raw_file",
    "original_filename",
    "file_size_bytes",
    "width_px",
    "height_px",
    "dpi",
    "color_mode",
    "exif_datetime",
    "exif_camera",
    "created_at",
    "updated_at",
]


def _format_yaml_value(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, list):
        return json.dumps(value, ensure_ascii=False)
    text = str(value)
    # Use JSON double-quoted string for safety with colons, quotes, umlauts, leading zeros, etc.
    return json.dumps(text, ensure_ascii=False)


def _parse_yaml_value(raw: str) -> Any:
    val = raw.strip()
    if val == "" or val in ("null", "~"):
        return None
    if val == "true":
        return True
    if val == "false":
        return False
    if val.startswith("[") and val.endswith("]"):
        try:
            parsed = json.loads(val)
            if isinstance(parsed, list):
                return parsed
        except json.JSONDecodeError:
            inner = val[1:-1].strip()
            if not inner:
                return []
            return [p.strip().strip('"').strip("'") for p in inner.split(",") if p.strip()]
    if (val.startswith('"') and val.endswith('"')) or (val.startswith("'") and val.endswith("'")):
        if val.startswith('"'):
            try:
                return json.loads(val)
            except json.JSONDecodeError:
                return val[1:-1]
        return val[1:-1]
    if re.fullmatch(r"-?\d+", val):
        try:
            return int(val)
        except ValueError:
            return val
    if re.fullmatch(r"-?\d+\.\d+", val):
        try:
            return float(val)
        except ValueError:
            return val
    return val


def parse_info_md(content: str) -> tuple[dict[str, Any], str]:
    """Parse YAML frontmatter + Markdown body from info.md content."""
    text = content.replace("\r\n", "\n")
    meta: dict[str, Any] = {}
    body = text

    if text.startswith("---\n"):
        end_idx = text.find("\n---\n", 4)
        if end_idx != -1:
            fm_block = text[4:end_idx]
            body = text[end_idx + 5 :]
            for line in fm_block.splitlines():
                stripped = line.strip()
                if not stripped or stripped.startswith("#") or ":" not in stripped:
                    continue
                key, raw_val = stripped.split(":", 1)
                key = key.strip()
                if key:
                    meta[key] = _parse_yaml_value(raw_val)

    # Strip auto-generated heading if present so description_de stays clean
    body_clean = body.strip()
    heading_match = re.match(r"^#\s+[^\n]+\n+(.*)$", body_clean, re.S)
    if heading_match:
        body_clean = heading_match.group(1).strip()
    elif re.match(r"^#\s+[^\n]+$", body_clean):
        body_clean = ""

    return meta, body_clean


def render_info_md(meta: dict[str, Any], description_de: str = "") -> str:
    """Serialize metadata dict + Markdown notes into clean YAML-frontmatter info.md."""
    lines = ["---"]
    ordered_keys = [k for k in FIELD_ORDER if k in meta]
    extra_keys = [k for k in meta.keys() if k not in FIELD_ORDER]

    for key in ordered_keys + extra_keys:
        val = meta[key]
        if val is None or val == "":
            continue
        lines.append(f"{key}: {_format_yaml_value(val)}")

    lines.append("---")
    lines.append("")

    code = str(meta.get("artwork_code", "")).strip()
    title = str(meta.get("title_de", "")).strip()
    heading = f"{code} — {title}" if (code and title) else (code or title or "Kunstwerk")
    lines.append(f"# {heading}")
    lines.append("")

    desc = (description_de or "").strip()
    if desc:
        lines.append(desc)
        lines.append("")

    return "\n".join(lines)
