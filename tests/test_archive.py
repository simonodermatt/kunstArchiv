#!/usr/bin/env python3
"""Comprehensive unit, EXIF/GPS, filesystem-safety, API, and live HTTPS tests for kunstArchiv."""

from __future__ import annotations

import http.client
import json
import os
import shutil
import ssl
import sys
import tempfile
import threading
import unittest
from pathlib import Path

from PIL import Image

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from server.archive import (  # noqa: E402
    KunstArchive,
    calculate_artwork_code,
    calculate_days_since_birth,
    slugify_title,
)
from server.app import create_server  # noqa: E402
from server.markdown_store import parse_info_md, render_info_md  # noqa: E402
from server.metadata import extract_file_metadata, generate_thumbnail  # noqa: E402


def create_sample_jpeg_with_exif(dest: Path) -> None:
    """Create a real JPEG with EXIF camera, DateTimeOriginal, and Luzern GPS coordinates."""
    img = Image.new("RGB", (640, 480), (40, 90, 140))
    exif = Image.Exif()
    exif[271] = "Leica"  # Make
    exif[272] = "Q3"  # Model
    exif[306] = "2026:06:21 14:30:00"  # DateTime
    exif[0x8769] = {36867: "2026:06:21 14:30:00"}  # DateTimeOriginal
    exif[0x8825] = {
        1: "N",
        2: (47.0, 3.0, 0.72),  # 47.0502° N
        3: "E",
        4: (8.0, 18.0, 33.48),  # 8.3093° E
    }
    img.save(dest, format="JPEG", dpi=(300, 300), exif=exif.tobytes())


def create_sample_16bit_tiff(dest: Path) -> None:
    """Create a 16-bit grayscale TIFF simulating a high-bit-depth scan."""
    img = Image.new("I;16", (320, 240), 32000)
    img.save(dest, format="TIFF", dpi=(1200, 1200))


class FormulaAndMarkdownTests(unittest.TestCase):
    def test_days_since_birth_matches_endless(self) -> None:
        self.assertEqual(calculate_days_since_birth("1970-11-03"), (0, 1970))
        self.assertEqual(calculate_days_since_birth("1970-11-04"), (1, 1970))
        self.assertEqual(calculate_days_since_birth("2026-12-10"), (20491, 2026))
        self.assertEqual(calculate_artwork_code("SOL", "2026-12-10"), ("SOL_20491", 20491, 2026))
        self.assertEqual(calculate_artwork_code("pen", "2026-12-10"), ("PEN_20491", 20491, 2026))

    def test_rejects_missing_or_invalid_dates(self) -> None:
        for bad in ("", "2026-13-01", "1969-01-01", "10.12.2026"):
            with self.assertRaises(ValueError):
                calculate_days_since_birth(bad)

    def test_slugify_german_umlauts(self) -> None:
        self.assertEqual(slugify_title("Luzern See · Frühling & Öl"), "Luzern-See-Fruehling-Oel")
        self.assertEqual(slugify_title("Großstadt"), "Grossstadt")

    def test_info_md_roundtrip(self) -> None:
        meta = {
            "artwork_code": "SOL_20491",
            "days_since_birth": 20491,
            "created_date": "2026-12-10",
            "created_year": 2026,
            "category": "solargraphy",
            "folder_group": "Solargrafie",
            "title_de": "Luzern: See & Licht",
            "price_chf": 290.5,
            "is_published": False,
            "tags": ["sommer", "luzern"],
        }
        notes = "Belichtet über 6 Monate am Vierwaldstättersee.\nZweite Zeile."
        md = render_info_md(meta, notes)
        parsed_meta, parsed_notes = parse_info_md(md)
        self.assertEqual(parsed_meta["artwork_code"], "SOL_20491")
        self.assertEqual(parsed_meta["days_since_birth"], 20491)
        self.assertEqual(parsed_meta["title_de"], "Luzern: See & Licht")
        self.assertEqual(parsed_meta["price_chf"], 290.5)
        self.assertEqual(parsed_meta["is_published"], False)
        self.assertEqual(parsed_meta["tags"], ["sommer", "luzern"])
        self.assertEqual(parsed_notes, notes)


class MetadataAndThumbnailTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="kunstarchiv_meta_"))

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_extracts_exif_and_gps_from_jpeg(self) -> None:
        jpg = self.tmp / "foto.jpg"
        create_sample_jpeg_with_exif(jpg)
        meta = extract_file_metadata(jpg)
        self.assertEqual(meta["width_px"], 640)
        self.assertEqual(meta["height_px"], 480)
        self.assertEqual(meta["dpi"], 300)
        self.assertEqual(meta["exif_date"], "2026-06-21")
        self.assertIn("Leica", meta["exif_camera"])
        self.assertAlmostEqual(meta["gps_lat"], 47.0502, places=3)
        self.assertAlmostEqual(meta["gps_lon"], 8.3093, places=3)
        self.assertIn("47.0502", meta["coordinates"])

    def test_generates_thumbnails_for_jpeg_and_16bit_tiff(self) -> None:
        jpg = self.tmp / "foto.jpg"
        tif = self.tmp / "scan.tif"
        cache = self.tmp / "thumbs"
        create_sample_jpeg_with_exif(jpg)
        create_sample_16bit_tiff(tif)

        t1 = generate_thumbnail(jpg, cache, max_size=300)
        t2 = generate_thumbnail(tif, cache, max_size=300)
        self.assertIsNotNone(t1)
        self.assertIsNotNone(t2)
        self.assertTrue(t1.is_file())
        self.assertTrue(t2.is_file())
        with Image.open(t2) as im:
            self.assertEqual(im.format, "JPEG")
            self.assertLessEqual(max(im.size), 300)


class ArchiveWorkflowAndApiTests(unittest.TestCase):
    def setUp(self) -> None:
        os.environ["KUNSTARCHIV_QUIET"] = "1"
        self.tmp = Path(tempfile.mkdtemp(prefix="kunstarchiv_e2e_"))
        self.kunst_root = self.tmp / "Kunst"
        self.state_dir = self.tmp / "state"
        for sub in ("Scans_Eingang", "Solargrafie", "Bilder_Zeichnungen", "Portfolio_Ausstellungen"):
            (self.kunst_root / sub).mkdir(parents=True)

        create_sample_16bit_tiff(self.kunst_root / "Scans_Eingang" / "raw_scan_01.tif")
        create_sample_jpeg_with_exif(self.kunst_root / "Scans_Eingang" / "raw_scan_02.jpg")

        self.server = create_server(
            host="127.0.0.1",
            port=0,
            public_dir=ROOT_DIR / "public",
            kunst_root=self.kunst_root,
            state_dir=self.state_dir,
            default_categories_path=ROOT_DIR / "config" / "categories.json",
        )
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _req(self, method: str, path: str, body: dict | None = None) -> tuple[int, dict, bytes]:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            headers = {}
            data = None
            if body is not None:
                data = json.dumps(body).encode("utf-8")
                headers["Content-Type"] = "application/json"
            conn.request(method, path, body=data, headers=headers)
            resp = conn.getresponse()
            raw = resp.read()
            return resp.status, {k.lower(): v for k, v in resp.getheaders()}, raw
        finally:
            conn.close()

    def test_default_categories_use_pen_prefix_and_can_be_updated(self) -> None:
        st, _, raw = self._req("GET", "/api/categories")
        self.assertEqual(st, 200)
        cfg = json.loads(raw)
        drawing = next(c for c in cfg["categories"] if c["slug"] == "drawing")
        self.assertEqual(drawing["prefix"], "PEN")

        # Add a new custom category via PUT
        updated_cats = cfg["categories"] + [
            {
                "slug": "oel",
                "prefix": "OEL",
                "name_de": "Ölmalerei",
                "default_folder_group": "Bilder_Zeichnungen",
                "show_photo_fields": False,
                "is_active": True,
            }
        ]
        st, _, raw = self._req("PUT", "/api/categories", {"categories": updated_cats})
        self.assertEqual(st, 200)
        saved = json.loads(raw)
        self.assertTrue(any(c["prefix"] == "OEL" for c in saved["categories"]))

    def test_full_scan_process_collision_edit_and_move_workflow(self) -> None:
        # 1. List scans
        st, _, raw = self._req("GET", "/api/scans")
        self.assertEqual(st, 200)
        scans = json.loads(raw)["scans"]
        self.assertEqual(len(scans), 2)

        # 2. Missing created_date MUST be rejected
        st, _, _ = self._req(
            "POST",
            "/api/scans/process",
            {"rel_path": "Scans_Eingang/raw_scan_01.tif", "category": "solargraphy", "created_date": ""},
        )
        self.assertEqual(st, 400)

        # 3. Process first scan -> Solargrafie/2026/SOL_20491_Luzern-See/
        st, _, raw = self._req(
            "POST",
            "/api/scans/process",
            {
                "rel_path": "Scans_Eingang/raw_scan_01.tif",
                "category": "solargraphy",
                "folder_group": "Solargrafie",
                "created_date": "2026-12-10",
                "title_de": "Luzern See",
                "medium": "Lochkamera, Fotopapier",
                "dimensions_mm": "180 x 240 mm",
                "location_name": "Luzern",
                "exposure_time": "6 Monate",
                "price_chf": 320,
                "description_de": "Erster Rohscan vom See.",
            },
        )
        self.assertEqual(st, 201)
        created = json.loads(raw)
        self.assertEqual(created["rel_dir"], "Solargrafie/2026/SOL_20491_Luzern-See")
        self.assertEqual(created["meta"]["artwork_code"], "SOL_20491")
        self.assertEqual(created["meta"]["days_since_birth"], 20491)
        self.assertEqual(created["meta"]["raw_file"], "01_raw/SOL_20491.tif")

        work_dir = self.kunst_root / created["rel_dir"]
        self.assertTrue((work_dir / "01_raw" / "SOL_20491.tif").is_file())
        self.assertTrue((work_dir / "02_edit").is_dir())
        self.assertTrue((work_dir / "03_export").is_dir())
        self.assertTrue((work_dir / "info.md").is_file())
        self.assertFalse((self.kunst_root / "Scans_Eingang" / "raw_scan_01.tif").exists())

        # 4. Same date + same title collision MUST NOT overwrite 01_raw!
        st, _, raw = self._req(
            "POST",
            "/api/scans/process",
            {
                "rel_path": "Scans_Eingang/raw_scan_02.jpg",
                "category": "solargraphy",
                "folder_group": "Solargrafie",
                "created_date": "2026-12-10",
                "title_de": "Luzern See",
            },
        )
        self.assertEqual(st, 201)
        second = json.loads(raw)
        self.assertEqual(second["meta"]["artwork_code"], "SOL_20491_2")
        self.assertTrue((work_dir / "01_raw" / "SOL_20491.tif").is_file())
        self.assertTrue((self.kunst_root / second["rel_dir"] / "01_raw" / "SOL_20491_2.jpg").is_file())

        # 5. Edit artwork info.md without touching 01_raw
        st, _, raw = self._req(
            "PUT",
            "/api/artwork",
            {
                "rel_dir": created["rel_dir"],
                "category": "solargraphy",
                "created_date": "2026-12-10",
                "title_de": "Luzern See (Final)",
                "status": "available",
                "price_chf": 380,
                "description_de": "Aktualisierte Notiz.",
            },
        )
        self.assertEqual(st, 200)
        edited = json.loads(raw)
        self.assertEqual(edited["meta"]["title_de"], "Luzern See (Final)")
        self.assertEqual(edited["meta"]["price_chf"], 380)
        self.assertEqual(edited["meta"]["raw_file"], "01_raw/SOL_20491.tif")
        self.assertEqual(edited["description_de"], "Aktualisierte Notiz.")

        # 6. Upload edited file -> 02_edit/ and foil source -> 02_edit/ + auto 05_Folien/
        edit_bytes = (work_dir / "01_raw" / "SOL_20491.tif").read_bytes()
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request(
                "POST",
                f"/api/artwork/upload?dir={created['rel_dir']}&role=edit&filename=retusche.tif",
                body=edit_bytes,
                headers={"Content-Type": "application/octet-stream", "Content-Length": str(len(edit_bytes))},
            )
            resp = conn.getresponse()
            up_edit = json.loads(resp.read())
            self.assertEqual(resp.status, 201)
            self.assertEqual(up_edit["uploaded_file"], "02_edit/retusche.tif")
            self.assertTrue((work_dir / "02_edit" / "retusche.tif").is_file())

            # Upload Vorlage für Cyanotypie-Folie -> saves in 02_edit/ AND generates 05_Folien/negativ_*.jpg
            foil_src_path = self.tmp / "vorlage_src.jpg"
            create_sample_jpeg_with_exif(foil_src_path)
            foil_bytes = foil_src_path.read_bytes()
            conn.request(
                "POST",
                f"/api/artwork/upload?dir={created['rel_dir']}&role=foil_source&filename=blatt.jpg",
                body=foil_bytes,
                headers={"Content-Type": "application/octet-stream", "Content-Length": str(len(foil_bytes))},
            )
            resp = conn.getresponse()
            up_foil = json.loads(resp.read())
            self.assertEqual(resp.status, 201)
            self.assertEqual(up_foil["uploaded_file"], "02_edit/blatt.jpg")
            self.assertEqual(up_foil["generated_files"], ["05_Folien/negativ_blatt.jpg"])
            foil_out = work_dir / "05_Folien" / "negativ_blatt.jpg"
            self.assertTrue(foil_out.is_file())
            with Image.open(foil_out) as im:
                self.assertEqual(im.mode, "L")

            # Download endpoint returns file with attachment header
            conn.request("GET", f"/api/file?path={created['rel_dir']}/05_Folien/negativ_blatt.jpg")
            resp = conn.getresponse()
            dl_bytes = resp.read()
            self.assertEqual(resp.status, 200)
            self.assertIn("attachment", resp.getheader("Content-Disposition") or "")
            self.assertGreater(len(dl_bytes), 100)
        finally:
            conn.close()

        # 7. Run Cyanotypie foil script on demand via API
        st, _, raw = self._req(
            "POST",
            "/api/artwork/process-script",
            {"rel_dir": created["rel_dir"], "action": "foil"},
        )
        self.assertEqual(st, 200)
        script_res = json.loads(raw)
        self.assertTrue(script_res["generated_file"].startswith("05_Folien/negativ_"))

        # 8. Run Solargrafie OpenCV 48-bit inversion script (when OpenCV is installed, e.g. in container)
        try:
            import cv2  # noqa: F401
            has_cv2 = True
        except ImportError:
            has_cv2 = False

        if has_cv2:
            st, _, raw = self._req(
                "POST",
                "/api/artwork/process-script",
                {"rel_dir": created["rel_dir"], "action": "invert"},
            )
            self.assertEqual(st, 200)
            inv_res = json.loads(raw)
            self.assertEqual(inv_res["generated_file"], "04_invertiert/SOL_20491_invertiert.jpg")
            self.assertTrue((work_dir / "04_invertiert" / "SOL_20491_invertiert.jpg").is_file())

        # 9. Move artwork folder to Portfolio_Ausstellungen (preserving 01_raw, 02_edit, 05_Folien, etc.)
        st, _, raw = self._req(
            "POST",
            "/api/artwork/move",
            {"rel_dir": created["rel_dir"], "target_group": "Portfolio_Ausstellungen"},
        )
        self.assertEqual(st, 200)
        moved = json.loads(raw)
        self.assertEqual(moved["rel_dir"], "Portfolio_Ausstellungen/SOL_20491_Luzern-See")
        self.assertEqual(moved["meta"]["folder_group"], "Portfolio_Ausstellungen")
        self.assertFalse(work_dir.exists())
        self.assertTrue((self.kunst_root / moved["rel_dir"] / "01_raw" / "SOL_20491.tif").is_file())
        self.assertTrue((self.kunst_root / moved["rel_dir"] / "05_Folien" / "negativ_blatt.jpg").is_file())

    def test_blocks_path_traversal(self) -> None:
        for bad in (
            "/api/scan?path=../etc/passwd",
            "/api/artwork?dir=../../etc",
            "/api/thumbnail?path=../../etc/passwd",
            "/api/scans/stitch/image?job=../etc&kind=preview",
            "/../server/app.py",
        ):
            st, _, _ = self._req("GET", bad)
            self.assertIn(st, (400, 403, 404), f"Expected 400/403/404 for {bad}, got {st}")

    def test_stitch_preview_and_commit_api(self) -> None:
        try:
            import cv2  # noqa: F401
            import numpy as np
        except ImportError:
            self.skipTest("OpenCV not installed on host Python (tested inside container)")

        # Build a textured synthetic 48-bit RGB artwork split into 2 overlapping halves (second rotated 180°)
        rng = np.random.default_rng(42)
        base = rng.integers(8000, 58000, size=(600, 900, 3), dtype=np.uint16)
        cv2.circle(base, (450, 300), 180, (55000, 12000, 10000), 14)
        cv2.rectangle(base, (220, 140), (680, 460), (10000, 52000, 20000), 10)
        part_a = base[:, :600].copy()
        part_b = cv2.rotate(base[:, 300:].copy(), cv2.ROTATE_180)
        cv2.imwrite(str(self.kunst_root / "Scans_Eingang" / "part_a.png"), part_a)
        cv2.imwrite(str(self.kunst_root / "Scans_Eingang" / "part_b.png"), part_b)

        st, _, raw = self._req(
            "POST",
            "/api/scans/stitch/preview",
            {"rel_paths": ["Scans_Eingang/part_a.png", "Scans_Eingang/part_b.png"]},
        )
        self.assertEqual(st, 200)
        job = json.loads(raw)
        self.assertEqual(job["bit_depth"], "48-bit RGB")
        self.assertTrue(job["has_seam_preview"])
        self.assertGreaterEqual(job["output_width"], 860)

        # Fetch both preview and 1:1 seam images
        st_p, _, b_p = self._req("GET", f"/api/scans/stitch/image?job={job['job_id']}&kind=preview")
        st_s, _, b_s = self._req("GET", f"/api/scans/stitch/image?job={job['job_id']}&kind=seam")
        self.assertEqual(st_p, 200)
        self.assertEqual(st_s, 200)
        self.assertGreater(len(b_p), 1000)
        self.assertGreater(len(b_s), 1000)

        # Commit to Scans_Eingang without touching originals
        st_c, _, raw_c = self._req(
            "POST",
            "/api/scans/stitch/commit",
            {"job_id": job["job_id"], "filename": "stitched_test.png"},
        )
        self.assertEqual(st_c, 201)
        committed = json.loads(raw_c)
        self.assertEqual(committed["filename"], "stitched_test.png")
        self.assertTrue((self.kunst_root / "Scans_Eingang" / "stitched_test.png").is_file())
        self.assertTrue((self.kunst_root / "Scans_Eingang" / "part_a.png").is_file())
        self.assertTrue((self.kunst_root / "Scans_Eingang" / "part_b.png").is_file())

    def test_photo_ref_takeout_json_and_zip_and_clip_search(self) -> None:
        import zipfile
        from server.photo_matcher import extract_reference_photo_info, parse_date_from_filename

        ref_dir = self.kunst_root / "Foto_Referenz"
        ref_dir.mkdir(parents=True, exist_ok=True)

        # 1. Verify filename date parser
        self.assertEqual(parse_date_from_filename("PXL_20230614_152011.jpg"), "2023-06-14")
        self.assertEqual(parse_date_from_filename("IMG-2021-08-03.png"), "2021-08-03")

        # 2. Verify Google Takeout supplemental-metadata JSON + GPS extraction
        p_art = ref_dir / "PXL_20230614_100000.jpg"
        Image.new("RGB", (320, 320), (220, 170, 20)).save(p_art, format="JPEG")
        (ref_dir / "PXL_20230614_100000.jpg.supplemental-metadata.json").write_text(
            json.dumps(
                {
                    "photoTakenTime": {"timestamp": "1686744000"},  # 2023-06-14
                    "geoDataExif": {"latitude": 47.0502, "longitude": 8.3093},
                }
            ),
            encoding="utf-8",
        )
        info = extract_reference_photo_info(p_art, ref_dir)
        self.assertEqual(info["taken_date"], "2023-06-14")
        self.assertEqual(info["date_source"], "takeout_json")
        self.assertIn("47.0502", info["coordinates"])

        # 3. Verify ZIP extraction + status endpoint
        zp_path = ref_dir / "takeout_album.zip"
        with zipfile.ZipFile(zp_path, "w") as zf:
            tmp_img = self.tmp / "zip_pic.jpg"
            Image.new("RGB", (200, 200), (20, 140, 200)).save(tmp_img, format="JPEG")
            zf.write(tmp_img, arcname="Takeout/Google Fotos/Kunst/IMG_20220519_090000.jpg")

        st, _, raw = self._req("GET", "/api/photo-ref/status")
        self.assertEqual(st, 200)
        status = json.loads(raw)
        self.assertEqual(status["photo_count"], 1)
        self.assertEqual(status["unextracted_zip_count"], 1)

        # 4. Run full CLIP ONNX reindex + 4-rotation visual search (when fastembed installed, e.g. container)
        try:
            import fastembed  # noqa: F401
        except ImportError:
            return

        # Create a distinct artwork scan and a rotated smartphone-like version of it in Foto_Referenz
        from PIL import ImageDraw

        scan_img = Image.new("RGB", (400, 300), (245, 240, 225))
        d = ImageDraw.Draw(scan_img)
        d.ellipse((60, 40, 260, 240), fill=(190, 30, 40), outline=(15, 25, 60), width=8)
        d.rectangle((220, 90, 360, 250), fill=(20, 120, 90))
        scan_path = self.kunst_root / "Scans_Eingang" / "kunst_scan.png"
        scan_img.save(scan_path, format="PNG")

        # Put rotated 90° copy with warm tint into Foto_Referenz with known Takeout date
        phone_photo = scan_img.rotate(90, expand=True)
        phone_path = ref_dir / "handy_treffer.jpg"
        phone_photo.save(phone_path, format="JPEG", quality=85)
        (ref_dir / "handy_treffer.jpg.json").write_text(
            json.dumps({"photoTakenTime": {"timestamp": "1652958000"}}),  # 2022-05-19
            encoding="utf-8",
        )

        # Reindex synchronously via API (also extracts takeout_album.zip!)
        st, _, raw = self._req("POST", "/api/photo-ref/reindex", {"extract_zips": True, "sync": True})
        self.assertEqual(st, 200)
        idx_st = json.loads(raw)
        self.assertGreaterEqual(idx_st["indexed_count"], 3)

        # Search for kunst_scan.png -> must find rotated handy_treffer.jpg as Rank #1!
        st, _, raw = self._req(
            "POST", "/api/photo-ref/search", {"rel_path": "Scans_Eingang/kunst_scan.png", "top_k": 3}
        )
        self.assertEqual(st, 200)
        res = json.loads(raw)
        self.assertGreaterEqual(len(res["matches"]), 1)
        top = res["matches"][0]
        self.assertEqual(top["filename"], "handy_treffer.jpg")
        self.assertEqual(top["taken_date"], "2022-05-19")
        self.assertEqual(top["date_source"], "takeout_json")

    def test_pricing_and_endless_publish(self) -> None:
        from unittest import mock

        # 1. Pricing & Endless status endpoints
        st, _, raw = self._req("GET", "/api/pricing")
        self.assertEqual(st, 200)
        pricing = json.loads(raw)
        self.assertEqual(pricing["anchor"]["price_chf"], 535.0)
        self.assertEqual(pricing["category_multipliers"]["relief_3d"], 1.2)

        st, _, raw = self._req("GET", "/api/endless/status")
        self.assertEqual(st, 200)
        self.assertIn("configured", json.loads(raw))

        from server.endless_publisher import _supabase_auth_headers
        self.assertEqual(_supabase_auth_headers("sb_secret_xyz"), {"apikey": "sb_secret_xyz"})
        self.assertEqual(
            _supabase_auth_headers("eyJ.jwt.token"),
            {"apikey": "eyJ.jwt.token", "Authorization": "Bearer eyJ.jwt.token"},
        )

        # 2. Ingest an artwork without a title and publish to Endless (mocked Supabase)
        Image.new("RGB", (640, 320), color=(180, 90, 40)).save(
            self.kunst_root / "Scans_Eingang" / "test_mix.png", format="PNG"
        )
        st, _, raw = self._req(
            "POST",
            "/api/scans/process",
            {
                "rel_path": "Scans_Eingang/test_mix.png",
                "category": "mixed_media",
                "created_date": "2026-10-24",
                "dimensions_mm": "179 x 79 mm",
                "price_chf": 145.0,
                "shipping_category": "flat_a5",
            },
        )
        self.assertEqual(st, 201)
        created = json.loads(raw)
        rel_dir = created["rel_dir"]

        captured: dict[str, object] = {}

        def fake_upload(url, key, bucket, obj_path, file_path, ctype):
            captured.setdefault("uploads", []).append((obj_path, ctype, file_path.stat().st_size))
            return f"{url}/storage/v1/object/public/{bucket}/{obj_path}"

        def fake_upsert(url, key, payload):
            captured["payload"] = payload
            return {"id": "uuid-test-123", **payload}

        with (
            mock.patch.dict("os.environ", {"SUPABASE_SERVICE_ROLE_KEY": "test-key"}),
            mock.patch("server.endless_publisher.upload_asset_to_supabase", side_effect=fake_upload),
            mock.patch("server.endless_publisher.upsert_artwork_in_supabase", side_effect=fake_upsert),
        ):
            st, _, raw = self._req(
                "POST",
                "/api/artwork/publish-endless",
                {"rel_dir": rel_dir},
            )
            self.assertEqual(st, 200, raw.decode("utf-8", errors="replace"))
            res = json.loads(raw)

        self.assertEqual(res["endless"]["mode"], "published")
        self.assertFalse(res["endless"]["is_published"])
        self.assertEqual(res["endless"]["title_de"], "MIX_20444")
        self.assertEqual(len(captured["uploads"]), 3)
        payload = captured["payload"]
        self.assertEqual(payload["artwork_code"], "MIX_20444")
        self.assertEqual(payload["title_de"], "MIX_20444")
        self.assertEqual(payload["price_chf"], 145.0)
        self.assertEqual(payload["shipping_category"], "flat_a5")
        self.assertEqual(payload["status"], "available")
        self.assertFalse(payload["is_published"])
        work_dir = self.kunst_root / rel_dir
        self.assertTrue((work_dir / "03_export" / "endless_dither_384.png").is_file())
        self.assertTrue((work_dir / "03_export" / "endless_color_800.webp").is_file())
        self.assertTrue((work_dir / "03_export" / "endless_hd_2000.webp").is_file())

    def test_nightly_review_and_approve(self) -> None:
        from PIL import ImageDraw

        # Create a 600-DPI scan with colorful artwork + a flat gray scanner border on the right
        img = Image.new("RGB", (1200, 900), (205, 205, 205))
        draw = ImageDraw.Draw(img)
        draw.rectangle([0, 0, 1020, 899], fill=(220, 40, 60))
        draw.ellipse([120, 120, 800, 760], fill=(20, 80, 190))
        scan_path = self.kunst_root / "Scans_Eingang" / "2026-12-18_090000_Scan_600dpi_48bit.png"
        img.save(scan_path, format="PNG", dpi=(600, 600))

        # 1. Trigger synchronous review preparation
        st, _, raw = self._req("POST", "/api/review/run", {"sync": True, "force": True})
        self.assertEqual(st, 200, raw.decode("utf-8", errors="replace"))
        q = json.loads(raw)
        item = next((it for it in q["items"] if it["filename"] == scan_path.name), None)
        self.assertIsNotNone(item)
        self.assertTrue(item["crop_proposal"]["needs_crop"])
        self.assertGreater(item["crop_proposal"]["trimmed_mm"]["right"], 3.0)
        self.assertTrue(item["color_mood"])
        self.assertGreater(item["price_suggestions"]["drawing"]["price_chf"], 0)
        self.assertTrue((self.kunst_root / "Morgen_Review.md").is_file())

        # 2. Fetch crop overlay JPEG preview
        st, hdrs, jpg = self._req(
            "GET", "/api/review/crop-preview?path=Scans_Eingang/2026-12-18_090000_Scan_600dpi_48bit.png&size=600"
        )
        self.assertEqual(st, 200)
        self.assertTrue(jpg.startswith(b"\xff\xd8"))

        # 3. Approve with lossless crop + rotate when libvips is installed (container), else without
        has_vips = bool(shutil.which("vips") and shutil.which("vipsheader"))
        before_count = len(q["items"])
        st, _, raw = self._req(
            "POST",
            "/api/review/approve",
            {
                "rel_path": item["rel_path"],
                "created_date": "2026-12-15",
                "category": "drawing",
                "apply_crop": has_vips,
                "rot90": 90 if has_vips else 0,
                "material_spec": "300 g/m² Cotton",
                "publish_endless": False,
            },
        )
        self.assertEqual(st, 200, raw.decode("utf-8", errors="replace"))
        res = json.loads(raw)
        self.assertEqual(res["artwork"]["meta"]["artwork_code"], "PEN_20496")
        if has_vips:
            self.assertTrue(res["edit"]["edited"])
            # Cropped right margin (<1200) and rotated 90° -> height < 1200, width == 900
            self.assertEqual(res["edit"]["width_px"], 900)
            self.assertLess(res["edit"]["height_px"], 1150)
        self.assertEqual(len(res["queue"]["items"]), before_count - 1)
        self.assertFalse(scan_path.exists())


class LiveHttpsDeploymentTests(unittest.TestCase):
    def test_live_https_8444_with_root_ca(self) -> None:
        ca_path = Path("/home/ods/.local/share/mkcert/rootCA.pem")
        ctx = ssl.create_default_context(cafile=str(ca_path))
        conn = http.client.HTTPSConnection("192.168.0.165", 8444, context=ctx, timeout=5)
        try:
            conn.request("GET", "/api/health")
            resp = conn.getresponse()
            self.assertEqual(resp.status, 200)
            self.assertEqual(json.loads(resp.read()), {"status": "ok"})

            conn.request("GET", "/api/categories")
            resp = conn.getresponse()
            cats = json.loads(resp.read())["categories"]
            self.assertEqual(resp.status, 200)
            self.assertTrue(any(c["prefix"] == "PEN" for c in cats))
            self.assertTrue(any(c["prefix"] == "SOL" for c in cats))
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()
