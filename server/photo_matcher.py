"""Local visual photo archive search (CLIP ONNX + Google Takeout JSON & EXIF date/GPS extraction).

Indexes photos in /mnt/music/Kunst/Foto_Referenz incrementally using CLIP ViT-B/32 (ONNX Runtime)
so scanned artworks can be matched visually against smartphone reference photos in < 0.5 s,
even across 90°/180°/270° rotations, perspective angles, and lighting differences.
"""

from __future__ import annotations

import json
import os
import re
import threading
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from PIL import Image, ImageOps

from .metadata import extract_file_metadata, generate_thumbnail

try:
    import pillow_heif  # type: ignore

    pillow_heif.register_heif_opener()
except Exception:
    pass

LOCAL_TZ = ZoneInfo("Europe/Zurich")
PHOTO_REF_DIR_NAME = "Foto_Referenz"
CLIP_MODEL_NAME = "Qdrant/clip-ViT-B-32-vision"

PHOTO_EXTENSIONS = {
    ".jpg",
    ".jpeg",
    ".png",
    ".webp",
    ".heic",
    ".heif",
    ".tif",
    ".tiff",
}


def build_json_lookup(ref_root: Path) -> dict[str, Path]:
    """Build a lowercase filename -> Path index of all .json sidecars across Foto_Referenz (handles multi-part Takeout ZIPs)."""
    lookup: dict[str, Path] = {}
    if not ref_root.is_dir():
        return lookup
    for root, dirs, files in os.walk(ref_root):
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d != "__MACOSX")
        for fname in sorted(files):
            if fname.startswith(".") or fname.startswith("._"):
                continue
            if fname.lower().endswith(".json"):
                lookup.setdefault(fname.lower(), Path(root) / fname)
    return lookup


def find_takeout_json(photo_path: Path, json_lookup: dict[str, Path] | None = None) -> Path | None:
    """Locate Google Takeout sidecar JSON for a photo (classic, supplemental-metadata, (N)-shifted, truncated, or cross-Takeout)."""
    parent = photo_path.parent
    name = photo_path.name

    candidate_names: list[str] = [
        f"{name}.json",
        f"{name}.supplemental-metadata.json",
        f"{name}.supplemental-metadat.json",
        f"{name}.supplemental-meta.json",
        f"{name}.suppl.json",
    ]

    # Duplicate numbering quirks:
    # - "IMG_1234(1).jpg" -> "IMG_1234.jpg(1).json"
    # - "2026-03-31(684).heic" -> "2026-03-31.heic.supplemental-metadata(684).json" (2024+ Takeout)
    dup_match = re.match(r"^(.*)(\(\d+\))(\.[^.]+)$", name)
    if dup_match:
        base, num, ext = dup_match.groups()
        for mid in (
            ".supplemental-metadata",
            ".supplemental-metadat",
            ".supplemental-meta",
            ".supplemental-m",
            ".suppl",
            "",
        ):
            candidate_names.append(f"{base}{ext}{mid}{num}.json")
        candidate_names.append(f"{base}{ext}{num}.supplemental-metadata.json")

    # 1. Prefer same directory
    for cname in candidate_names:
        cand = parent / cname
        if cand.is_file():
            return cand

    # 2. Cross-Takeout lookup (multi-part Takeout ZIPs split .heic and .json into sibling Takeout-N folders)
    if json_lookup:
        for cname in candidate_names:
            found = json_lookup.get(cname.lower())
            if found and found.is_file():
                return found

    # 3. Truncated Google Takeout prefix (46-char limit) in same directory
    prefix = name[:40]
    if len(prefix) >= 8 and not dup_match:
        try:
            for sib in parent.iterdir():
                if sib.suffix.lower() == ".json" and sib.name.startswith(prefix):
                    return sib
        except OSError:
            pass

    return None


def parse_takeout_json(json_path: Path) -> dict[str, Any]:
    """Extract photoTakenTime and GPS coordinates from a Google Takeout JSON sidecar."""
    out: dict[str, Any] = {}
    try:
        data = json.loads(json_path.read_text(encoding="utf-8", errors="replace"))
    except Exception:
        return out

    if not isinstance(data, dict):
        return out

    taken = data.get("photoTakenTime") or data.get("creationTime")
    if isinstance(taken, dict) and taken.get("timestamp"):
        try:
            ts = int(str(taken["timestamp"]).strip())
            if ts > 0:
                dt = datetime.fromtimestamp(ts, tz=timezone.utc).astimezone(LOCAL_TZ)
                out["taken_date"] = dt.strftime("%Y-%m-%d")
                out["taken_datetime"] = dt.strftime("%Y-%m-%d %H:%M:%S")
        except (ValueError, OSError):
            pass

    for geo_key in ("geoDataExif", "geoData"):
        geo = data.get(geo_key)
        if isinstance(geo, dict):
            lat = geo.get("latitude")
            lon = geo.get("longitude")
            try:
                lat_f, lon_f = float(lat), float(lon)
                if (abs(lat_f) > 1e-5 or abs(lon_f) > 1e-5) and -90 <= lat_f <= 90 and -180 <= lon_f <= 180:
                    out["coordinates"] = f"{lat_f:.6f}, {lon_f:.6f}"
                    break
            except (TypeError, ValueError):
                continue

    return out


def parse_date_from_filename(filename: str) -> str | None:
    """Extract YYYY-MM-DD from common smartphone filename patterns (PXL_20230614_, IMG_20220519_, 2021-08-03)."""
    patterns = (
        r"(?:^|[^0-9])(20\d{2}|19\d{2})[-_.]?(0[1-9]|1[0-2])[-_.]?(0[1-9]|[12]\d|3[01])(?:[^0-9]|$)",
    )
    for pat in patterns:
        m = re.search(pat, filename)
        if m:
            y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
            try:
                dt = datetime(y, mo, d)
                if 1971 <= dt.year <= 2100:
                    return dt.strftime("%Y-%m-%d")
            except ValueError:
                continue
    return None


def extract_reference_photo_info(
    photo_path: Path,
    ref_root: Path,
    json_lookup: dict[str, Path] | None = None,
) -> dict[str, Any]:
    """Extract best creation date (Takeout JSON > EXIF > filename > mtime) and GPS for a reference photo."""
    stat = photo_path.stat()
    rel_path = photo_path.relative_to(ref_root).as_posix()

    file_meta = extract_file_metadata(photo_path)
    takeout_path = find_takeout_json(photo_path, json_lookup=json_lookup)
    takeout = parse_takeout_json(takeout_path) if takeout_path else {}

    taken_date = None
    taken_datetime = None
    date_source = "mtime"

    if takeout.get("taken_date"):
        taken_date = takeout["taken_date"]
        taken_datetime = takeout.get("taken_datetime") or taken_date
        date_source = "takeout_json"
    elif file_meta.get("exif_date"):
        taken_date = file_meta["exif_date"]
        taken_datetime = file_meta.get("exif_datetime") or taken_date
        date_source = "exif"
    else:
        fn_date = parse_date_from_filename(photo_path.name)
        if fn_date:
            taken_date = fn_date
            taken_datetime = fn_date
            date_source = "filename"
        else:
            dt = datetime.fromtimestamp(stat.st_mtime, tz=LOCAL_TZ)
            taken_date = dt.strftime("%Y-%m-%d")
            taken_datetime = dt.strftime("%Y-%m-%d %H:%M:%S")
            date_source = "mtime"

    coordinates = file_meta.get("coordinates") or takeout.get("coordinates") or ""

    return {
        "rel_path": rel_path,
        "filename": photo_path.name,
        "mtime_ns": stat.st_mtime_ns,
        "size_bytes": stat.st_size,
        "taken_date": taken_date,
        "taken_datetime": taken_datetime,
        "date_source": date_source,
        "coordinates": coordinates,
        "camera": file_meta.get("exif_camera") or "",
    }


class PhotoArchiveMatcher:
    """Incremental CLIP-ONNX visual matcher for /mnt/music/Kunst/Foto_Referenz."""

    def __init__(self, kunst_root: Path, state_dir: Path) -> None:
        self.kunst_root = kunst_root.resolve()
        self.ref_root = (self.kunst_root / PHOTO_REF_DIR_NAME).resolve()
        self.state_dir = state_dir.resolve()
        self.index_dir = self.state_dir / "photo_index"
        self.model_cache_dir = self.state_dir / "models"
        self.thumb_cache_dir = self.state_dir / "thumbnails"

        self.index_meta_path = self.index_dir / "index.json"
        self.embeddings_path = self.index_dir / "embeddings.npy"

        self.index_dir.mkdir(parents=True, exist_ok=True)
        self.model_cache_dir.mkdir(parents=True, exist_ok=True)
        self.thumb_cache_dir.mkdir(parents=True, exist_ok=True)

        self._lock = threading.Lock()
        self._model: Any = None
        self._progress: dict[str, Any] = {
            "indexing": False,
            "processed": 0,
            "total": 0,
            "added": 0,
            "current_file": "",
            "last_error": None,
            "last_indexed_at": None,
        }

    def _get_model(self) -> Any:
        if self._model is None:
            hf_dir = self.model_cache_dir / "hf"
            hf_dir.mkdir(parents=True, exist_ok=True)
            os.environ.setdefault("HF_HOME", str(hf_dir))
            os.environ.setdefault("XDG_CACHE_HOME", str(self.model_cache_dir / "cache"))
            from fastembed import ImageEmbedding  # type: ignore

            self._model = ImageEmbedding(
                model_name=CLIP_MODEL_NAME,
                cache_dir=str(self.model_cache_dir),
            )
        return self._model

    def _embed_pil_images(self, pil_images: list[Image.Image]) -> Any:
        """Return L2-normalized float32 embeddings (N, D) using CLIP ONNX."""
        import numpy as np

        model = self._get_model()
        vecs = list(model.embed(pil_images))
        arr = np.asarray(vecs, dtype=np.float32)
        if arr.ndim == 1:
            arr = arr.reshape(1, -1)
        norms = np.linalg.norm(arr, axis=1, keepdims=True)
        norms = np.where(norms > 1e-8, norms, 1.0)
        return arr / norms

    def _load_rgb_for_clip(self, path: Path) -> Image.Image:
        """Load any supported photo or huge 48-bit scan quickly as a compact RGB PIL image."""
        thumb = generate_thumbnail(path, self.thumb_cache_dir, max_size=512)
        src = thumb if thumb and thumb.is_file() else path
        with Image.open(src) as im:
            im = ImageOps.exif_transpose(im)
            if im.mode != "RGB":
                im = im.convert("RGB")
            return im.copy()

    def _scan_ref_files(self) -> tuple[list[Path], list[Path]]:
        """Return (photo_paths, zip_paths) inside Foto_Referenz."""
        if not self.ref_root.is_dir():
            return [], []
        photos: list[Path] = []
        zips: list[Path] = []
        for root, dirs, files in os.walk(self.ref_root):
            # Ignore macOS / hidden metadata dirs
            dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d != "__MACOSX")
            for fname in sorted(files):
                if fname.startswith(".") or fname.startswith("._"):
                    continue
                p = Path(root) / fname
                ext = p.suffix.lower()
                if ext in PHOTO_EXTENSIONS:
                    photos.append(p)
                elif ext == ".zip":
                    zips.append(p)
        return photos, zips

    def _load_index(self) -> tuple[list[dict[str, Any]], Any]:
        if not self.index_meta_path.is_file() or not self.embeddings_path.is_file():
            return [], None
        try:
            import numpy as np

            items = json.loads(self.index_meta_path.read_text(encoding="utf-8"))
            emb = np.load(self.embeddings_path)
            if not isinstance(items, list) or len(items) != emb.shape[0]:
                return [], None
            return items, emb
        except Exception:
            return [], None

    def _save_index(self, items: list[dict[str, Any]], embeddings: Any) -> None:
        import numpy as np

        tmp_meta = self.index_meta_path.with_suffix(".json.tmp")
        tmp_emb = self.index_dir / "embeddings_tmp.npy"
        tmp_meta.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
        np.save(tmp_emb, embeddings.astype(np.float32))
        os.replace(tmp_emb, self.embeddings_path)
        os.replace(tmp_meta, self.index_meta_path)

    def extract_zips(self) -> int:
        """Safely unpack any .zip archives inside Foto_Referenz into Foto_Referenz/_entpackt/<stem>/."""
        _, zips = self._scan_ref_files()
        extracted_count = 0
        out_base = self.ref_root / "_entpackt"

        for zp in zips:
            target_dir = out_base / zp.stem
            marker = target_dir / ".extracted_ok"
            if marker.is_file():
                continue
            target_dir.mkdir(parents=True, exist_ok=True)
            resolved_target = target_dir.resolve()
            with zipfile.ZipFile(zp, "r") as zf:
                for member in zf.infolist():
                    if member.is_dir():
                        continue
                    rel = Path(member.filename)
                    if any(part.startswith("__MACOSX") or part.startswith("._") for part in rel.parts):
                        continue
                    dest = (resolved_target / rel).resolve()
                    try:
                        dest.relative_to(resolved_target)
                    except ValueError:
                        continue  # Skip zip-slip paths
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(member, "r") as src_f, dest.open("wb") as dst_f:
                        while True:
                            chunk = src_f.read(1024 * 1024)
                            if not chunk:
                                break
                            dst_f.write(chunk)
            marker.write_text(datetime.now(timezone.utc).isoformat(), encoding="utf-8")
            extracted_count += 1
        return extracted_count

    def get_status(self) -> dict[str, Any]:
        photos, zips = self._scan_ref_files()
        items, _ = self._load_index()
        indexed_keys = {(it["rel_path"], it["mtime_ns"], it["size_bytes"]) for it in items}

        pending = 0
        for p in photos:
            try:
                st = p.stat()
                key = (p.relative_to(self.ref_root).as_posix(), st.st_mtime_ns, st.st_size)
                if key not in indexed_keys:
                    pending += 1
            except OSError:
                continue

        unpacked_zips = 0
        for zp in zips:
            if not (self.ref_root / "_entpackt" / zp.stem / ".extracted_ok").is_file():
                unpacked_zips += 1

        return {
            "folder_name": PHOTO_REF_DIR_NAME,
            "folder_exists": self.ref_root.is_dir(),
            "photo_count": len(photos),
            "indexed_count": len(items),
            "pending_count": pending,
            "zip_count": len(zips),
            "unextracted_zip_count": unpacked_zips,
            **self._progress,
        }

    def reindex_sync(self, extract_zips: bool = True) -> dict[str, Any]:
        """Incrementally index new/modified photos in Foto_Referenz."""
        import numpy as np

        with self._lock:
            self._progress.update(
                {"indexing": True, "processed": 0, "total": 0, "added": 0, "current_file": "", "last_error": None}
            )
            try:
                if extract_zips:
                    self.extract_zips()

                photos, _ = self._scan_ref_files()
                json_lookup = build_json_lookup(self.ref_root)
                old_items, old_emb = self._load_index()
                old_map: dict[tuple[str, int, int], tuple[dict[str, Any], Any]] = {}
                if old_items and old_emb is not None:
                    for idx, it in enumerate(old_items):
                        key = (it["rel_path"], it["mtime_ns"], it["size_bytes"])
                        old_map[key] = (it, old_emb[idx])

                self._progress["total"] = len(photos)
                new_items: list[dict[str, Any]] = []
                new_vecs: list[Any] = []
                to_embed_paths: list[Path] = []
                to_embed_meta: list[dict[str, Any]] = []

                for p in photos:
                    try:
                        st = p.stat()
                        rel = p.relative_to(self.ref_root).as_posix()
                        key = (rel, st.st_mtime_ns, st.st_size)
                        if key in old_map:
                            it, vec = old_map[key]
                            if it.get("date_source") != "takeout_json":
                                takeout_path = find_takeout_json(p, json_lookup=json_lookup)
                                if takeout_path:
                                    takeout = parse_takeout_json(takeout_path)
                                    if takeout.get("taken_date"):
                                        it = dict(it)
                                        it["taken_date"] = takeout["taken_date"]
                                        it["taken_datetime"] = takeout.get("taken_datetime") or takeout["taken_date"]
                                        it["date_source"] = "takeout_json"
                                        if not it.get("coordinates") and takeout.get("coordinates"):
                                            it["coordinates"] = takeout["coordinates"]
                            new_items.append(it)
                            new_vecs.append(vec)
                            self._progress["processed"] += 1
                        else:
                            meta = extract_reference_photo_info(p, self.ref_root, json_lookup=json_lookup)
                            to_embed_paths.append(p)
                            to_embed_meta.append(meta)
                    except Exception:
                        self._progress["processed"] += 1

                # Batch-embed new images in chunks of 16 for optimal CPU speed & low RAM
                batch_size = 16
                for start in range(0, len(to_embed_paths), batch_size):
                    batch_paths = to_embed_paths[start : start + batch_size]
                    batch_meta = to_embed_meta[start : start + batch_size]
                    loaded_imgs: list[Image.Image] = []
                    valid_meta: list[dict[str, Any]] = []

                    for p, m in zip(batch_paths, batch_meta):
                        self._progress["current_file"] = p.name
                        try:
                            loaded_imgs.append(self._load_rgb_for_clip(p))
                            valid_meta.append(m)
                        except Exception:
                            self._progress["processed"] += 1

                    if loaded_imgs:
                        vecs = self._embed_pil_images(loaded_imgs)
                        for m, vec in zip(valid_meta, vecs):
                            new_items.append(m)
                            new_vecs.append(vec)
                            self._progress["added"] += 1
                            self._progress["processed"] += 1

                if new_vecs:
                    emb_matrix = np.vstack(new_vecs).astype(np.float32)
                    self._save_index(new_items, emb_matrix)
                else:
                    # Empty index cleanup
                    self.index_meta_path.unlink(missing_ok=True)
                    self.embeddings_path.unlink(missing_ok=True)

                self._progress["last_indexed_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                self._progress["current_file"] = ""
            except Exception as exc:
                self._progress["last_error"] = str(exc)
                raise
            finally:
                self._progress["indexing"] = False

        return self.get_status()

    def start_reindex_background(self, extract_zips: bool = True) -> dict[str, Any]:
        if self._progress.get("indexing"):
            return self.get_status()
        thread = threading.Thread(
            target=self._reindex_bg_wrapper, kwargs={"extract_zips": extract_zips}, daemon=True
        )
        thread.start()
        # Give thread a tiny moment to flip indexing=True
        self._progress["indexing"] = True
        return self.get_status()

    def _reindex_bg_wrapper(self, extract_zips: bool = True) -> None:
        try:
            self.reindex_sync(extract_zips=extract_zips)
        except Exception:
            pass

    def resolve_ref_photo(self, rel_path: str) -> Path:
        clean = (rel_path or "").strip().lstrip("/")
        candidate = (self.ref_root / clean).resolve()
        try:
            candidate.relative_to(self.ref_root)
        except ValueError as exc:
            raise PermissionError("Pfad liegt außerhalb von Foto_Referenz.") from exc
        if not candidate.is_file():
            raise FileNotFoundError("Referenzfoto nicht gefunden.")
        return candidate

    def search_similar(self, query_image_path: Path, top_k: int = 6) -> dict[str, Any]:
        """Find top-K visually closest photos in Foto_Referenz across 0°/90°/180°/270° rotations."""
        import numpy as np

        if not query_image_path.is_file():
            raise FileNotFoundError("Suchbild nicht gefunden.")

        status = self.get_status()
        if status["indexing"]:
            raise RuntimeError("Foto-Index wird gerade aufgebaut — bitte kurz warten.")

        # Auto-index quickly if nothing indexed yet or small number of pending photos
        if status["indexed_count"] == 0 and (status["photo_count"] > 0 or status["unextracted_zip_count"] > 0):
            if status["photo_count"] <= 80 and status["unextracted_zip_count"] == 0:
                self.reindex_sync(extract_zips=False)
            else:
                self.start_reindex_background(extract_zips=True)
                return {
                    "indexing_started": True,
                    "status": self.get_status(),
                    "matches": [],
                }

        items, emb = self._load_index()
        if not items or emb is None or len(items) == 0:
            return {
                "indexing_started": False,
                "status": self.get_status(),
                "matches": [],
            }

        # Embed query across 4 cardinal rotations so portrait/landscape/180° mismatches still hit #1
        base_img = self._load_rgb_for_clip(query_image_path)
        rotations = [
            base_img,
            base_img.rotate(90, expand=True),
            base_img.rotate(180, expand=True),
            base_img.rotate(270, expand=True),
        ]
        q_vecs = self._embed_pil_images(rotations)  # (4, D)
        sims = q_vecs @ emb.T  # (4, N)
        best_scores = sims.max(axis=0)  # (N,)

        k = min(max(1, top_k), len(items))
        top_indices = np.argsort(best_scores)[::-1][:k]

        matches: list[dict[str, Any]] = []
        for idx in top_indices:
            it = items[int(idx)]
            score = float(best_scores[int(idx)])
            matches.append(
                {
                    "rel_path": it["rel_path"],
                    "filename": it["filename"],
                    "taken_date": it["taken_date"],
                    "taken_datetime": it["taken_datetime"],
                    "date_source": it["date_source"],
                    "coordinates": it.get("coordinates") or "",
                    "camera": it.get("camera") or "",
                    "score": round(score, 4),
                    "similarity_pct": max(0, min(100, round(score * 100))),
                }
            )

        return {
            "indexing_started": False,
            "status": self.get_status(),
            "matches": matches,
        }
