"""Core artwork archive engine: days-since-birth IDs, safe filesystem ops, Scan-Eingang, Archive & Categories."""

from __future__ import annotations

import json
import os
import re
import shutil
import time
import unicodedata
import uuid
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from .endless_publisher import get_supabase_config, publish_artwork_to_endless
from .markdown_store import parse_info_md, render_info_md
from .metadata import IMAGE_EXTENSIONS, PREVIEWABLE_EXTENSIONS, extract_file_metadata
from .nightly_review import DEFAULT_SCHEDULE_TIME, NightlyReviewManager
from .photo_matcher import PhotoArchiveMatcher
from .processors import process_cyanotypie_foil, process_solargrafie_invert

SIMON_BIRTHDATE = date(1970, 11, 3)
SCANS_DIR_NAME = "Scans_Eingang"
SUBFOLDERS = ("01_raw", "02_edit", "03_export")
ALL_SUBFOLDERS = ("01_raw", "02_edit", "03_export", "04_invertiert", "05_Folien")

UPLOAD_ROLE_MAP = {
    "raw": "01_raw",
    "edit": "02_edit",
    "export": "03_export",
    "foil_source": "02_edit",
    "foil_direct": "05_Folien",
}

READONLY_META_KEYS = {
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
}


def calculate_days_since_birth(created_date_str: str) -> tuple[int, int]:
    """Return (days_since_1970_11_03, year) from YYYY-MM-DD string. Raises ValueError on invalid date."""
    if not created_date_str or not isinstance(created_date_str, str):
        raise ValueError("Erstellungsdatum ist erforderlich (YYYY-MM-DD).")
    text = created_date_str.strip()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        raise ValueError("Erstellungsdatum muss im Format YYYY-MM-DD sein.")
    try:
        target = date.fromisoformat(text)
    except ValueError as exc:
        raise ValueError("Ungültiges Erstellungsdatum.") from exc
    if target < SIMON_BIRTHDATE:
        raise ValueError("Erstellungsdatum darf nicht vor dem 03.11.1970 liegen.")
    return (target - SIMON_BIRTHDATE).days, target.year


def calculate_artwork_code(prefix: str, created_date_str: str) -> tuple[str, int, int]:
    """Calculate '<PREFIX>_<DAYS>' (e.g. 'SOL_20491', 'PEN_20491'), days, and year."""
    clean_prefix = re.sub(r"[^A-Za-z0-9]", "", (prefix or "").upper())
    if not clean_prefix:
        raise ValueError("Kategorie-Kürzel fehlt.")
    days, year = calculate_days_since_birth(created_date_str)
    return f"{clean_prefix}_{days}", days, year


def slugify_title(title: str, max_len: int = 40) -> str:
    """Create a filesystem-safe slug from an optional German artwork title."""
    if not title:
        return ""
    replacements = {
        "ä": "ae",
        "ö": "oe",
        "ü": "ue",
        "Ä": "Ae",
        "Ö": "Oe",
        "Ü": "Ue",
        "ß": "ss",
    }
    text = title.strip()
    for src, dst in replacements.items():
        text = text.replace(src, dst)
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    text = re.sub(r"[^A-Za-z0-9]+", "-", text).strip("-")
    return text[:max_len].rstrip("-")


def _resolve_under(base: Path, rel_path: str) -> Path:
    """Resolve rel_path strictly inside base directory (blocks path traversal)."""
    base_resolved = base.resolve()
    clean_rel = (rel_path or "").strip().lstrip("/")
    candidate = (base_resolved / clean_rel).resolve()
    try:
        candidate.relative_to(base_resolved)
    except ValueError as exc:
        raise PermissionError("Ungültiger Pfad außerhalb des Kunst-Archivs.") from exc
    return candidate


def _write_text_atomic(path: Path, content: str) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(content, encoding="utf-8")
    os.replace(tmp, path)


class KunstArchive:
    """Manages /mnt/music/Kunst, Scan-Eingang, artwork processing, browsing, editing, moving, and categories."""

    def __init__(
        self,
        kunst_root: Path,
        state_dir: Path,
        default_categories_path: Path,
        pricing_path: Path | None = None,
        review_schedule_time: str = DEFAULT_SCHEDULE_TIME,
    ) -> None:
        self.kunst_root = kunst_root.resolve()
        self.state_dir = state_dir.resolve()
        self.default_categories_path = default_categories_path.resolve()
        self.pricing_path = (pricing_path or (self.default_categories_path.parent / "pricing.json")).resolve()
        self.categories_path = self.state_dir / "categories.json"
        self.thumb_cache_dir = self.state_dir / "thumbnails"
        self.stitch_jobs_dir = self.state_dir / "stitch_jobs"
        self.photo_matcher = PhotoArchiveMatcher(kunst_root=self.kunst_root, state_dir=self.state_dir)

        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.thumb_cache_dir.mkdir(parents=True, exist_ok=True)
        self.stitch_jobs_dir.mkdir(parents=True, exist_ok=True)
        self._ensure_categories_file()
        self.review_manager = NightlyReviewManager(
            archive=self,
            pricing_path=self.pricing_path,
            schedule_time=review_schedule_time,
        )

    def _ensure_categories_file(self) -> None:
        if not self.categories_path.is_file():
            shutil.copyfile(self.default_categories_path, self.categories_path)

    # ------------------------------------------------------------------
    # Categories & Folder Groups
    # ------------------------------------------------------------------

    def load_categories_config(self) -> dict[str, Any]:
        self._ensure_categories_file()
        data = json.loads(self.categories_path.read_text(encoding="utf-8"))
        cats = sorted(data.get("categories", []), key=lambda c: (int(c.get("sort_order", 100)), c.get("name_de", "")))
        data["categories"] = cats
        return data

    def save_categories_config(self, categories: list[dict[str, Any]]) -> dict[str, Any]:
        current = self.load_categories_config()
        valid_groups = {g["id"] for g in current.get("folderGroups", [])}
        cleaned: list[dict[str, Any]] = []
        seen_slugs: set[str] = set()

        for idx, cat in enumerate(categories):
            if not isinstance(cat, dict):
                raise ValueError("Ungültige Kategorie.")
            raw_slug = str(cat.get("slug", "")).strip().lower()
            slug = re.sub(r"[^a-z0-9_]+", "_", raw_slug).strip("_")
            prefix = re.sub(r"[^A-Za-z0-9]", "", str(cat.get("prefix", "")).strip().upper())
            name_de = str(cat.get("name_de", "")).strip()
            name_en = str(cat.get("name_en", "")).strip()
            default_group = str(cat.get("default_folder_group", "Bilder_Zeichnungen")).strip()
            if default_group not in valid_groups:
                default_group = "Bilder_Zeichnungen"

            if not slug or not prefix or not name_de:
                raise ValueError("Kategorie benötigt slug, Kürzel (prefix) und Name (DE).")
            if slug in seen_slugs:
                raise ValueError(f"Doppelter Kategorie-Schlüssel: {slug}")
            seen_slugs.add(slug)

            cleaned.append(
                {
                    "slug": slug,
                    "prefix": prefix,
                    "name_de": name_de,
                    "name_en": name_en,
                    "default_folder_group": default_group,
                    "show_photo_fields": bool(cat.get("show_photo_fields", False)),
                    "sort_order": int(cat.get("sort_order", (idx + 1) * 10)),
                    "is_active": bool(cat.get("is_active", True)),
                }
            )

        if not cleaned:
            raise ValueError("Mindestens eine Kategorie muss vorhanden sein.")

        current["categories"] = sorted(cleaned, key=lambda c: (c["sort_order"], c["name_de"]))
        _write_text_atomic(self.categories_path, json.dumps(current, ensure_ascii=False, indent=2) + "\n")
        return current

    def _find_category(self, slug: str) -> dict[str, Any]:
        cfg = self.load_categories_config()
        for cat in cfg["categories"]:
            if cat["slug"] == slug:
                return cat
        raise ValueError(f"Unbekannte Kategorie: {slug}")

    def _find_folder_group(self, group_id: str) -> dict[str, Any]:
        cfg = self.load_categories_config()
        for grp in cfg.get("folderGroups", []):
            if grp["id"] == group_id:
                return grp
        raise ValueError(f"Unbekannte Ablage: {group_id}")

    # ------------------------------------------------------------------
    # Scan-Eingang
    # ------------------------------------------------------------------

    def list_scans(self) -> list[dict[str, Any]]:
        scans_dir = self.kunst_root / SCANS_DIR_NAME
        if not scans_dir.is_dir():
            return []

        items: list[dict[str, Any]] = []
        for entry in sorted(scans_dir.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
            if entry.name.startswith(".") or not entry.is_file():
                continue
            rel = entry.relative_to(self.kunst_root).as_posix()
            info = extract_file_metadata(entry)
            info["rel_path"] = rel
            items.append(info)
        return items

    def inspect_scan(self, rel_path: str) -> dict[str, Any]:
        target = _resolve_under(self.kunst_root, rel_path)
        scans_root = (self.kunst_root / SCANS_DIR_NAME).resolve()
        try:
            target.relative_to(scans_root)
        except ValueError as exc:
            raise PermissionError("Datei liegt nicht im Scans_Eingang.") from exc
        if not target.is_file():
            raise FileNotFoundError("Scan-Datei nicht gefunden.")
        info = extract_file_metadata(target)
        info["rel_path"] = target.relative_to(self.kunst_root).as_posix()
        return info

    # ------------------------------------------------------------------
    # Process Scan -> Artwork Folder + 01_raw/02_edit/03_export + info.md
    # ------------------------------------------------------------------

    def _build_metadata_dict(
        self,
        payload: dict[str, Any],
        artwork_code: str,
        days: int,
        year: int,
        folder_group: str,
        existing_meta: dict[str, Any] | None = None,
        file_meta: dict[str, Any] | None = None,
        raw_rel_in_work: str | None = None,
    ) -> dict[str, Any]:
        now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        meta: dict[str, Any] = dict(existing_meta or {})

        meta["artwork_code"] = artwork_code
        meta["days_since_birth"] = days
        meta["created_date"] = str(payload["created_date"]).strip()
        meta["created_year"] = year
        meta["category"] = str(payload["category"]).strip()
        meta["folder_group"] = folder_group

        string_fields = (
            "title_de",
            "title_en",
            "series_name",
            "series_code",
            "medium",
            "material_spec",
            "dimensions_mm",
            "format_label",
            "framing_status",
            "color_mood",
            "location_name",
            "coordinates",
            "exposure_start",
            "exposure_end",
            "exposure_time",
            "camera_can",
            "aperture",
            "uv_source",
            "solargraphy_map_id",
            "edition_type",
            "shipping_category",
            "status",
        )
        for field in string_fields:
            if field in payload:
                val = str(payload.get(field) or "").strip()
                if val:
                    meta[field] = val
                else:
                    meta.pop(field, None)

        # Numeric & boolean fields
        for int_field in ("edition_size", "edition_remaining"):
            if int_field in payload and payload[int_field] not in (None, ""):
                meta[int_field] = max(0, int(payload[int_field]))

        if "price_chf" in payload:
            raw_price = payload.get("price_chf")
            if raw_price not in (None, ""):
                meta["price_chf"] = round(max(0.0, float(raw_price)), 2)
            else:
                meta.pop("price_chf", None)

        if "is_published" in payload:
            meta["is_published"] = bool(payload["is_published"])

        if "tags" in payload:
            raw_tags = payload["tags"]
            if isinstance(raw_tags, str):
                tags = [t.strip() for t in raw_tags.split(",") if t.strip()]
            elif isinstance(raw_tags, list):
                tags = [str(t).strip() for t in raw_tags if str(t).strip()]
            else:
                tags = []
            if tags:
                meta["tags"] = tags
            else:
                meta.pop("tags", None)

        # Technical file metadata captured on ingest
        if file_meta:
            if raw_rel_in_work:
                meta["raw_file"] = raw_rel_in_work
            meta["original_filename"] = file_meta.get("filename")
            meta["file_size_bytes"] = file_meta.get("file_size_bytes")
            for k in ("width_px", "height_px", "dpi", "color_mode", "exif_datetime", "exif_camera"):
                if file_meta.get(k) is not None:
                    meta[k] = file_meta[k]

        meta.setdefault("edition_type", "original")
        meta.setdefault("edition_size", 1)
        meta.setdefault("edition_remaining", 1)
        meta.setdefault("status", "draft")
        meta.setdefault("framing_status", "Ohne Rahmen")
        meta.setdefault("created_at", now_iso)
        meta["updated_at"] = now_iso
        return meta

    def process_scan(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Validate payload, create artwork folders (01_raw/02_edit/03_export), move raw file safely, write info.md."""
        rel_path = str(payload.get("rel_path", "")).strip()
        if not rel_path:
            raise ValueError("Scan-Datei (rel_path) fehlt.")

        src_file = _resolve_under(self.kunst_root, rel_path)
        scans_root = (self.kunst_root / SCANS_DIR_NAME).resolve()
        try:
            src_file.relative_to(scans_root)
        except ValueError as exc:
            raise PermissionError("Datei muss aus Scans_Eingang stammen.") from exc
        if not src_file.is_file():
            raise FileNotFoundError("Scan-Datei existiert nicht mehr.")

        category = self._find_category(str(payload.get("category", "")).strip())
        folder_group_id = str(payload.get("folder_group") or category["default_folder_group"]).strip()
        folder_group = self._find_folder_group(folder_group_id)

        created_date_str = str(payload.get("created_date", "")).strip()
        base_code, days, year = calculate_artwork_code(category["prefix"], created_date_str)

        title_slug = slugify_title(str(payload.get("title_de", "")))
        parent_dir = (
            self.kunst_root / folder_group["id"] / str(year)
            if folder_group.get("useYearFolder", True)
            else self.kunst_root / folder_group["id"]
        )
        parent_dir.mkdir(parents=True, exist_ok=True)

        # Never overwrite an existing artwork folder or 01_raw file
        suffix = 1
        while True:
            code_candidate = base_code if suffix == 1 else f"{base_code}_{suffix}"
            folder_name = f"{code_candidate}_{title_slug}" if title_slug else code_candidate
            work_dir = parent_dir / folder_name
            if not work_dir.exists():
                break
            suffix += 1

        ext = src_file.suffix.lower()
        raw_filename = f"{code_candidate}{ext}"
        raw_dir = work_dir / "01_raw"
        raw_dest = raw_dir / raw_filename

        # Extract metadata BEFORE moving
        file_meta = extract_file_metadata(src_file)

        # Create folder structure atomically
        for sub in SUBFOLDERS:
            (work_dir / sub).mkdir(parents=True, exist_ok=False)

        if raw_dest.exists():
            raise FileExistsError("Zieldatei in 01_raw existiert bereits — Abbruch zum Schutz der Rohdaten.")

        shutil.move(str(src_file), str(raw_dest))

        warnings: list[str] = []
        generated_files: list[str] = []
        if payload.get("auto_invert"):
            try:
                inv_path = process_solargrafie_invert(
                    raw_dest, work_dir / "04_invertiert", base_stem=code_candidate
                )
                generated_files.append(inv_path.relative_to(work_dir).as_posix())
            except Exception as exc:
                warnings.append(f"Solargrafie-Invertierung: {exc}")

        if payload.get("auto_foil"):
            try:
                foil_path = process_cyanotypie_foil(raw_dest, work_dir / "05_Folien")
                generated_files.append(foil_path.relative_to(work_dir).as_posix())
            except Exception as exc:
                warnings.append(f"Cyanotypie-Folie: {exc}")

        meta = self._build_metadata_dict(
            payload=payload,
            artwork_code=code_candidate,
            days=days,
            year=year,
            folder_group=folder_group["id"],
            file_meta=file_meta,
            raw_rel_in_work=f"01_raw/{raw_filename}",
        )
        description_de = str(payload.get("description_de", "")).strip()
        _write_text_atomic(work_dir / "info.md", render_info_md(meta, description_de))

        result = self.get_artwork(work_dir.relative_to(self.kunst_root).as_posix())
        if generated_files:
            result["generated_files"] = generated_files
        if warnings:
            result["processing_warnings"] = warnings
        return result

    # ------------------------------------------------------------------
    # Archive Browser, Detail, Edit & Move
    # ------------------------------------------------------------------

    def _find_preview_file(self, work_dir: Path) -> Path | None:
        # Prefer 03_export -> 04_invertiert -> 02_edit -> 05_Folien -> 01_raw -> root image
        for sub in ("03_export", "04_invertiert", "02_edit", "05_Folien", "01_raw"):
            sub_dir = work_dir / sub
            if sub_dir.is_dir():
                for f in sorted(sub_dir.iterdir()):
                    if (
                        f.is_file()
                        and not f.name.startswith(".")
                        and not f.name.startswith("endless_dither_")
                        and f.suffix.lower() in PREVIEWABLE_EXTENSIONS
                    ):
                        return f
        for f in sorted(work_dir.iterdir()):
            if f.is_file() and not f.name.startswith(".") and f.suffix.lower() in PREVIEWABLE_EXTENSIONS:
                return f
        return None

    def _list_work_files(self, work_dir: Path) -> dict[str, list[dict[str, Any]]]:
        buckets: dict[str, list[dict[str, Any]]] = {sub: [] for sub in ALL_SUBFOLDERS}
        for sub in ALL_SUBFOLDERS:
            sub_dir = work_dir / sub
            if not sub_dir.is_dir():
                continue
            for f in sorted(sub_dir.iterdir()):
                if f.is_file() and not f.name.startswith("."):
                    st = f.stat()
                    buckets[sub].append(
                        {
                            "name": f.name,
                            "rel_path": f.relative_to(self.kunst_root).as_posix(),
                            "size_bytes": st.st_size,
                            "is_image": f.suffix.lower() in PREVIEWABLE_EXTENSIONS,
                        }
                    )
        return buckets

    def _is_artwork_dir(self, path: Path) -> bool:
        if not path.is_dir() or path.name.startswith("."):
            return False
        if (path / "info.md").is_file() or (path / "info.txt").is_file():
            return True
        if (path / "01_raw").is_dir():
            return True
        return False

    def list_artworks(self, folder_group: str | None = None, query: str = "") -> list[dict[str, Any]]:
        cfg = self.load_categories_config()
        groups = [g["id"] for g in cfg.get("folderGroups", [])]
        if folder_group and folder_group != "ALL":
            groups = [g for g in groups if g == folder_group]

        q = (query or "").strip().lower()
        artworks: list[dict[str, Any]] = []

        for grp in groups:
            grp_dir = self.kunst_root / grp
            if not grp_dir.is_dir():
                continue

            # Walk depth 1 (Portfolio_Ausstellungen/<work>) and depth 2 (<grp>/<year>/<work>)
            candidates: list[Path] = []
            for child in sorted(grp_dir.iterdir()):
                if not child.is_dir() or child.name.startswith("."):
                    continue
                if self._is_artwork_dir(child):
                    candidates.append(child)
                else:
                    for grand in sorted(child.iterdir()):
                        if self._is_artwork_dir(grand):
                            candidates.append(grand)

            for work_dir in candidates:
                summary = self._read_artwork_summary(work_dir, default_group=grp)
                if q:
                    haystack = " ".join(
                        str(summary.get(k, "") or "")
                        for k in ("artwork_code", "title_de", "folder_name", "category", "medium", "location_name", "description_de")
                    ).lower()
                    if q not in haystack:
                        continue
                artworks.append(summary)

        artworks.sort(
            key=lambda a: (str(a.get("created_date") or ""), str(a.get("artwork_code") or ""), a["folder_name"]),
            reverse=True,
        )
        return artworks

    def _read_artwork_summary(self, work_dir: Path, default_group: str) -> dict[str, Any]:
        info_md = work_dir / "info.md"
        info_txt = work_dir / "info.txt"
        meta: dict[str, Any] = {}
        description_de = ""

        if info_md.is_file():
            meta, description_de = parse_info_md(info_md.read_text(encoding="utf-8", errors="replace"))
        elif info_txt.is_file():
            description_de = info_txt.read_text(encoding="utf-8", errors="replace").strip()

        preview_file = self._find_preview_file(work_dir)
        rel_dir = work_dir.relative_to(self.kunst_root).as_posix()

        return {
            "rel_dir": rel_dir,
            "folder_name": work_dir.name,
            "folder_group": meta.get("folder_group") or default_group,
            "artwork_code": meta.get("artwork_code") or work_dir.name,
            "days_since_birth": meta.get("days_since_birth"),
            "created_date": meta.get("created_date") or "",
            "created_year": meta.get("created_year"),
            "category": meta.get("category") or "",
            "title_de": meta.get("title_de") or "",
            "medium": meta.get("medium") or "",
            "dimensions_mm": meta.get("dimensions_mm") or "",
            "status": meta.get("status") or "draft",
            "location_name": meta.get("location_name") or "",
            "description_de": description_de,
            "preview_rel_path": preview_file.relative_to(self.kunst_root).as_posix() if preview_file else None,
            "has_info_md": info_md.is_file(),
        }

    def get_artwork(self, rel_dir: str) -> dict[str, Any]:
        work_dir = _resolve_under(self.kunst_root, rel_dir)
        if not self._is_artwork_dir(work_dir):
            raise FileNotFoundError("Werk-Ordner nicht gefunden.")

        rel_posix = work_dir.relative_to(self.kunst_root).as_posix()
        top_group = rel_posix.split("/", 1)[0]

        info_md = work_dir / "info.md"
        info_txt = work_dir / "info.txt"
        meta: dict[str, Any] = {}
        description_de = ""

        if info_md.is_file():
            meta, description_de = parse_info_md(info_md.read_text(encoding="utf-8", errors="replace"))
        elif info_txt.is_file():
            description_de = info_txt.read_text(encoding="utf-8", errors="replace").strip()

        preview_file = self._find_preview_file(work_dir)
        return {
            "rel_dir": rel_posix,
            "folder_name": work_dir.name,
            "folder_group": meta.get("folder_group") or top_group,
            "meta": meta,
            "description_de": description_de,
            "preview_rel_path": preview_file.relative_to(self.kunst_root).as_posix() if preview_file else None,
            "files": self._list_work_files(work_dir),
            "info_md_raw": info_md.read_text(encoding="utf-8", errors="replace") if info_md.is_file() else "",
        }

    def update_artwork(self, rel_dir: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Update info.md metadata & description of an existing artwork without touching 01_raw/."""
        work_dir = _resolve_under(self.kunst_root, rel_dir)
        if not self._is_artwork_dir(work_dir):
            raise FileNotFoundError("Werk-Ordner nicht gefunden.")

        info_md = work_dir / "info.md"
        existing_meta: dict[str, Any] = {}
        existing_desc = ""
        if info_md.is_file():
            existing_meta, existing_desc = parse_info_md(info_md.read_text(encoding="utf-8", errors="replace"))

        category_slug = str(payload.get("category") or existing_meta.get("category") or "drawing").strip()
        cat = self._find_category(category_slug)

        created_date_str = str(payload.get("created_date") or existing_meta.get("created_date") or "").strip()
        if created_date_str:
            calc_code, days, year = calculate_artwork_code(cat["prefix"], created_date_str)
        else:
            raise ValueError("Erstellungsdatum ist erforderlich (YYYY-MM-DD).")

        # Preserve existing artwork_code unless explicitly recalculated/changed
        artwork_code = str(payload.get("artwork_code") or existing_meta.get("artwork_code") or calc_code).strip()
        rel_posix = work_dir.relative_to(self.kunst_root).as_posix()
        current_group = rel_posix.split("/", 1)[0]

        merged = self._build_metadata_dict(
            payload={**payload, "category": category_slug, "created_date": created_date_str},
            artwork_code=artwork_code,
            days=days,
            year=year,
            folder_group=current_group,
            existing_meta=existing_meta,
        )
        # Keep read-only fields strictly intact
        for ro_key in READONLY_META_KEYS:
            if ro_key in existing_meta:
                merged[ro_key] = existing_meta[ro_key]

        desc = str(payload.get("description_de", existing_desc)).strip()
        _write_text_atomic(info_md, render_info_md(merged, desc))
        return self.get_artwork(rel_posix)

    def move_artwork(self, rel_dir: str, target_group_id: str, target_year: int | None = None) -> dict[str, Any]:
        """Move an entire artwork folder (01_raw, 02_edit, 03_export, info.md) to another archive group/year."""
        src_dir = _resolve_under(self.kunst_root, rel_dir)
        if not self._is_artwork_dir(src_dir):
            raise FileNotFoundError("Werk-Ordner nicht gefunden.")

        target_group = self._find_folder_group(target_group_id)
        info_md = src_dir / "info.md"
        meta: dict[str, Any] = {}
        desc = ""
        if info_md.is_file():
            meta, desc = parse_info_md(info_md.read_text(encoding="utf-8", errors="replace"))

        year = target_year or meta.get("created_year") or datetime.now().year
        if target_group.get("useYearFolder", True):
            dest_parent = self.kunst_root / target_group["id"] / str(int(year))
        else:
            dest_parent = self.kunst_root / target_group["id"]
        dest_parent.mkdir(parents=True, exist_ok=True)

        dest_dir = dest_parent / src_dir.name
        if dest_dir.resolve() == src_dir.resolve():
            return self.get_artwork(src_dir.relative_to(self.kunst_root).as_posix())

        # Collision guard: never overwrite an existing artwork directory
        suffix = 2
        while dest_dir.exists():
            dest_dir = dest_parent / f"{src_dir.name}_{suffix}"
            suffix += 1

        shutil.move(str(src_dir), str(dest_dir))

        # Update info.md with new folder_group & updated_at
        new_info_md = dest_dir / "info.md"
        meta["folder_group"] = target_group["id"]
        if target_group.get("useYearFolder", True):
            meta["created_year"] = int(year)
        meta["updated_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        _write_text_atomic(new_info_md, render_info_md(meta, desc))

        return self.get_artwork(dest_dir.relative_to(self.kunst_root).as_posix())

    def save_uploaded_file(
        self,
        rel_dir: str,
        role: str,
        filename: str,
        stream: Any,
        content_length: int,
    ) -> dict[str, Any]:
        """Stream an uploaded file safely into an artwork subfolder (never overwrites existing files)."""
        work_dir = _resolve_under(self.kunst_root, rel_dir)
        if not self._is_artwork_dir(work_dir):
            raise FileNotFoundError("Werk-Ordner nicht gefunden.")

        role_clean = (role or "").strip().lower()
        if role_clean not in UPLOAD_ROLE_MAP:
            raise ValueError(f"Unbekannte Upload-Art: {role}")

        safe_name = Path((filename or "").strip()).name
        safe_name = re.sub(r"[^A-Za-z0-9._\- ]+", "_", safe_name).strip(" .")
        if not safe_name:
            raise ValueError("Dateiname fehlt oder ist ungültig.")

        if content_length <= 0:
            raise ValueError("Leere Datei kann nicht hochgeladen werden.")

        target_sub = UPLOAD_ROLE_MAP[role_clean]
        target_dir = work_dir / target_sub
        target_dir.mkdir(parents=True, exist_ok=True)

        stem = Path(safe_name).stem
        ext = Path(safe_name).suffix
        dest = target_dir / safe_name
        idx = 2
        while dest.exists():
            dest = target_dir / f"{stem}_{idx}{ext}"
            idx += 1

        tmp_dest = target_dir / f".upload_{os.getpid()}_{dest.name}.tmp"
        remaining = content_length
        chunk_size = 1024 * 1024  # 1 MB streaming chunks
        try:
            with tmp_dest.open("wb") as out:
                while remaining > 0:
                    chunk = stream.read(min(chunk_size, remaining))
                    if not chunk:
                        break
                    out.write(chunk)
                    remaining -= len(chunk)
            if remaining != 0:
                raise ValueError("Upload unvollständig übertragen.")
            os.replace(tmp_dest, dest)
        except Exception:
            tmp_dest.unlink(missing_ok=True)
            raise

        generated_files: list[str] = []
        if role_clean == "foil_source":
            foil_path = process_cyanotypie_foil(dest, work_dir / "05_Folien")
            generated_files.append(foil_path.relative_to(work_dir).as_posix())

        result = self.get_artwork(work_dir.relative_to(self.kunst_root).as_posix())
        result["uploaded_file"] = dest.relative_to(work_dir).as_posix()
        if generated_files:
            result["generated_files"] = generated_files
        return result

    def run_processor(
        self,
        rel_dir: str,
        action: str,
        source_rel_path: str | None = None,
    ) -> dict[str, Any]:
        """Run Solargrafie inversion (-> 04_invertiert/) or Cyanotypie foil (-> 05_Folien/) on an artwork file."""
        work_dir = _resolve_under(self.kunst_root, rel_dir)
        if not self._is_artwork_dir(work_dir):
            raise FileNotFoundError("Werk-Ordner nicht gefunden.")

        act = (action or "").strip().lower()
        if act not in ("invert", "foil"):
            raise ValueError(f"Unbekannte Aktion: {action}")

        src_file: Path | None = None
        if source_rel_path:
            candidate = _resolve_under(self.kunst_root, source_rel_path)
            try:
                candidate.relative_to(work_dir)
            except ValueError as exc:
                raise PermissionError("Quelldatei gehört nicht zu diesem Werk.") from exc
            if not candidate.is_file():
                raise FileNotFoundError("Quelldatei nicht gefunden.")
            src_file = candidate
        else:
            search_order = ("01_raw", "02_edit") if act == "invert" else ("02_edit", "01_raw", "03_export")
            for sub in search_order:
                sub_dir = work_dir / sub
                if sub_dir.is_dir():
                    for f in sorted(sub_dir.iterdir()):
                        if f.is_file() and not f.name.startswith(".") and f.suffix.lower() in IMAGE_EXTENSIONS:
                            src_file = f
                            break
                if src_file:
                    break

        if not src_file:
            raise FileNotFoundError("Keine geeignete Bilddatei im Werk-Ordner gefunden.")

        info_md = work_dir / "info.md"
        base_stem = src_file.stem
        if info_md.is_file():
            meta, _ = parse_info_md(info_md.read_text(encoding="utf-8", errors="replace"))
            if meta.get("artwork_code"):
                base_stem = str(meta["artwork_code"])

        if act == "invert":
            out_path = process_solargrafie_invert(src_file, work_dir / "04_invertiert", base_stem=base_stem)
        else:
            out_path = process_cyanotypie_foil(src_file, work_dir / "05_Folien")

        result = self.get_artwork(work_dir.relative_to(self.kunst_root).as_posix())
        result["generated_file"] = out_path.relative_to(work_dir).as_posix()
        return result

    def publish_to_endless(
        self,
        rel_dir: str,
        *,
        is_published: bool = False,
        title_de: str | None = None,
        status: str | None = None,
        source_rel_path: str | None = None,
        export_only: bool = False,
    ) -> dict[str, Any]:
        """Generate Endless web assets in 03_export/ and upsert the artwork to amZeichnen.ch (Supabase)."""
        work_dir = _resolve_under(self.kunst_root, rel_dir)
        if not self._is_artwork_dir(work_dir):
            raise FileNotFoundError("Werk-Ordner nicht gefunden.")

        info_md = work_dir / "info.md"
        if not info_md.is_file():
            raise FileNotFoundError("info.md im Werk-Ordner fehlt.")

        meta, description_de = parse_info_md(info_md.read_text(encoding="utf-8", errors="replace"))

        src_file: Path | None = None
        if source_rel_path:
            candidate = _resolve_under(self.kunst_root, source_rel_path)
            try:
                candidate.relative_to(work_dir)
            except ValueError as exc:
                raise PermissionError("Quelldatei gehört nicht zu diesem Werk.") from exc
            if not candidate.is_file():
                raise FileNotFoundError("Quelldatei nicht gefunden.")
            src_file = candidate
        else:
            for sub in ("03_export", "04_invertiert", "02_edit", "01_raw"):
                sub_dir = work_dir / sub
                if not sub_dir.is_dir():
                    continue
                for f in sorted(sub_dir.iterdir()):
                    if (
                        f.is_file()
                        and not f.name.startswith(".")
                        and not f.name.startswith("endless_")
                        and f.suffix.lower() in IMAGE_EXTENSIONS
                    ):
                        src_file = f
                        break
                if src_file:
                    break

        if not src_file:
            raise FileNotFoundError("Keine geeignete Bilddatei im Werk-Ordner gefunden.")

        cat_slug = str(meta.get("category") or "drawing").strip()
        try:
            cat_name_de = self._find_category(cat_slug).get("name_de", cat_slug)
        except ValueError:
            cat_name_de = cat_slug

        clean_title_override = str(title_de).strip() if title_de is not None and str(title_de).strip() else None

        pub_result = publish_artwork_to_endless(
            source_image=src_file,
            export_dir=work_dir / "03_export",
            meta=meta,
            description_de=description_de,
            category_name_de=cat_name_de,
            is_published=is_published,
            title_override=clean_title_override,
            status_override=status,
            export_only=export_only,
        )

        # Persist optional title override & is_published flag locally in info.md
        if not export_only:
            now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            if clean_title_override and not meta.get("title_de"):
                meta["title_de"] = clean_title_override
            meta["is_published"] = bool(is_published)
            meta["updated_at"] = now_iso
            _write_text_atomic(info_md, render_info_md(meta, description_de))

        result = self.get_artwork(work_dir.relative_to(self.kunst_root).as_posix())
        result["endless"] = pub_result
        return result

    def endless_status(self) -> dict[str, Any]:
        return get_supabase_config()

    def _cleanup_old_stitch_jobs(self, max_age_sec: int = 86400) -> None:
        now = time.time()
        for entry in self.stitch_jobs_dir.iterdir():
            if entry.is_dir():
                try:
                    if now - entry.stat().st_mtime > max_age_sec:
                        shutil.rmtree(entry, ignore_errors=True)
                except OSError:
                    pass

    def _resolve_stitch_job(self, job_id: str) -> Path:
        clean = (job_id or "").strip()
        if not re.fullmatch(r"[a-f0-9]{8,32}", clean):
            raise ValueError("Ungültige Job-ID.")
        job_dir = (self.stitch_jobs_dir / clean).resolve()
        if not job_dir.is_dir():
            raise FileNotFoundError("Stitching-Vorschau nicht gefunden oder bereits abgelaufen.")
        return job_dir

    def create_stitch_preview(self, rel_paths: list[str]) -> dict[str, Any]:
        """Stitch 2+ scans from Scans_Eingang into a temporary preview job for user review."""
        if not isinstance(rel_paths, list) or len(rel_paths) < 2:
            raise ValueError("Bitte mindestens 2 Scans aus Scans_Eingang auswählen.")

        scans_root = (self.kunst_root / SCANS_DIR_NAME).resolve()
        resolved_files: list[Path] = []
        for rp in rel_paths:
            target = _resolve_under(self.kunst_root, str(rp))
            try:
                target.relative_to(scans_root)
            except ValueError as exc:
                raise PermissionError("Alle ausgewählten Dateien müssen im Scans_Eingang liegen.") from exc
            if not target.is_file():
                raise FileNotFoundError(f"Scan nicht gefunden: {rp}")
            resolved_files.append(target)

        self._cleanup_old_stitch_jobs()
        job_id = uuid.uuid4().hex[:12]
        job_dir = self.stitch_jobs_dir / job_id
        job_dir.mkdir(parents=True, exist_ok=False)

        try:
            from .stitcher import stitch_scans

            stats = stitch_scans(
                source_paths=resolved_files,
                out_48bit=job_dir / "stitched.png",
                out_preview=job_dir / "preview.jpg",
                out_seam=job_dir / "seam.jpg",
            )
        except Exception:
            shutil.rmtree(job_dir, ignore_errors=True)
            raise

        first_stem = resolved_files[0].stem
        date_prefix = first_stem[:17] if re.match(r"\d{4}-\d{2}-\d{2}_\d{6}", first_stem) else datetime.now().strftime("%Y-%m-%d_%H%M%S")
        suggested = f"{date_prefix}_Stitch_{len(resolved_files)}Teile_48bit.png"
        meta = {"job_id": job_id, "suggested_filename": suggested, **stats}
        _write_text_atomic(job_dir / "meta.json", json.dumps(meta, ensure_ascii=False, indent=2))
        return meta

    def get_stitch_preview_image(self, job_id: str, kind: str) -> Path:
        job_dir = self._resolve_stitch_job(job_id)
        fname = "seam.jpg" if kind == "seam" else "preview.jpg"
        target = job_dir / fname
        if not target.is_file():
            raise FileNotFoundError("Vorschaubild nicht vorhanden.")
        return target

    def commit_stitch_job(self, job_id: str, filename: str | None = None) -> dict[str, Any]:
        """Move an approved stitched 48-bit PNG into Scans_Eingang without touching original part scans."""
        job_dir = self._resolve_stitch_job(job_id)
        stitched_file = job_dir / "stitched.png"
        if not stitched_file.is_file():
            raise FileNotFoundError("Zusammengesetzte 48-Bit-Datei fehlt.")

        meta_path = job_dir / "meta.json"
        meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.is_file() else {}
        raw_name = (filename or meta.get("suggested_filename") or f"stitch_{job_id}.png").strip()
        safe_name = Path(raw_name).name
        safe_name = re.sub(r"[^A-Za-z0-9._\- ]+", "_", safe_name).strip(" .")
        if not safe_name.lower().endswith(".png"):
            safe_name = f"{Path(safe_name).stem or f'stitch_{job_id}'}.png"

        scans_dir = self.kunst_root / SCANS_DIR_NAME
        scans_dir.mkdir(parents=True, exist_ok=True)
        stem = Path(safe_name).stem
        dest = scans_dir / safe_name
        idx = 2
        while dest.exists():
            dest = scans_dir / f"{stem}_{idx}.png"
            idx += 1

        shutil.move(str(stitched_file), str(dest))
        shutil.rmtree(job_dir, ignore_errors=True)
        return self.inspect_scan(dest.relative_to(self.kunst_root).as_posix())

    def discard_stitch_job(self, job_id: str) -> dict[str, Any]:
        job_dir = self._resolve_stitch_job(job_id)
        shutil.rmtree(job_dir, ignore_errors=True)
        return {"discarded": job_id}

    def resolve_safe_file(self, rel_path: str) -> Path:
        target = _resolve_under(self.kunst_root, rel_path)
        if not target.is_file():
            raise FileNotFoundError("Datei nicht gefunden.")
        return target
