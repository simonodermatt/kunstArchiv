#!/usr/bin/env python3
"""HTTP REST API & static PWA server for kunstArchiv."""

from __future__ import annotations

import json
import mimetypes
import os
import signal
import sys
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from server.archive import KunstArchive, calculate_artwork_code, slugify_title  # noqa: E402
from server.metadata import generate_thumbnail  # noqa: E402
from server.nightly_review import DEFAULT_SCHEDULE_TIME, render_crop_overlay_jpeg  # noqa: E402

DEFAULT_PUBLIC_DIR = BASE_DIR / "public"
DEFAULT_CATEGORIES_PATH = BASE_DIR / "config" / "categories.json"
DEFAULT_PRICING_PATH = BASE_DIR / "config" / "pricing.json"
DEFAULT_KUNST_ROOT = Path("/mnt/data/Kunst")
DEFAULT_STATE_DIR = BASE_DIR / "data"

mimetypes.add_type("application/manifest+json", ".webmanifest")
mimetypes.add_type("image/svg+xml", ".svg")
mimetypes.add_type("application/javascript; charset=utf-8", ".js")
mimetypes.add_type("text/css; charset=utf-8", ".css")


def make_handler(public_dir: Path, archive: KunstArchive) -> type[BaseHTTPRequestHandler]:
    resolved_public = public_dir.resolve()

    class KunstArchivHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:
            if os.environ.get("KUNSTARCHIV_QUIET") == "1":
                return
            sys.stderr.write(f"[kunstArchiv] {self.address_string()} - {format % args}\n")

        def _send_bytes(
            self,
            status: int,
            body: bytes,
            content_type: str,
            cache_control: str,
            head_only: bool = False,
        ) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", cache_control)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            if not head_only:
                self.wfile.write(body)

        def _send_json(self, status: int, payload: Any, head_only: bool = False) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self._send_bytes(
                status=status,
                body=body,
                content_type="application/json; charset=utf-8",
                cache_control="no-store, no-cache, must-revalidate",
                head_only=head_only,
            )

        def _read_json_body(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > 2_000_000:
                raise ValueError("Ungültige Anfragegröße.")
            raw = self.rfile.read(length)
            parsed = json.loads(raw.decode("utf-8"))
            if not isinstance(parsed, dict):
                raise ValueError("JSON-Objekt erwartet.")
            return parsed

        def _handle_get_or_head(self, head_only: bool = False) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            qs = parse_qs(parsed.query)

            try:
                if path == "/api/health":
                    self._send_json(HTTPStatus.OK, {"status": "ok"}, head_only=head_only)
                    return

                if path == "/api/categories":
                    self._send_json(HTTPStatus.OK, archive.load_categories_config(), head_only=head_only)
                    return

                if path == "/api/pricing":
                    if not DEFAULT_PRICING_PATH.is_file():
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Preisraster nicht gefunden"}, head_only=head_only)
                        return
                    pricing_data = json.loads(DEFAULT_PRICING_PATH.read_text(encoding="utf-8"))
                    self._send_json(HTTPStatus.OK, pricing_data, head_only=head_only)
                    return

                if path == "/api/endless/status":
                    self._send_json(HTTPStatus.OK, archive.endless_status(), head_only=head_only)
                    return

                if path == "/api/scans":
                    self._send_json(HTTPStatus.OK, {"scans": archive.list_scans()}, head_only=head_only)
                    return

                if path == "/api/scan":
                    rel = (qs.get("path") or [""])[0]
                    self._send_json(HTTPStatus.OK, archive.inspect_scan(rel), head_only=head_only)
                    return

                if path == "/api/preview-code":
                    cat_slug = (qs.get("category") or [""])[0]
                    created_date = (qs.get("created_date") or [""])[0]
                    title_de = (qs.get("title_de") or [""])[0]
                    cat = archive._find_category(cat_slug)
                    code, days, year = calculate_artwork_code(cat["prefix"], created_date)
                    slug = slugify_title(title_de)
                    folder = f"{code}_{slug}" if slug else code
                    self._send_json(
                        HTTPStatus.OK,
                        {"artwork_code": code, "days_since_birth": days, "year": year, "folder_name": folder},
                        head_only=head_only,
                    )
                    return

                if path == "/api/artworks":
                    group = (qs.get("group") or ["ALL"])[0]
                    q = (qs.get("q") or [""])[0]
                    self._send_json(
                        HTTPStatus.OK,
                        {"artworks": archive.list_artworks(folder_group=group, query=q)},
                        head_only=head_only,
                    )
                    return

                if path == "/api/artwork":
                    rel = (qs.get("dir") or [""])[0]
                    self._send_json(HTTPStatus.OK, archive.get_artwork(rel), head_only=head_only)
                    return

                if path == "/api/thumbnail":
                    rel = (qs.get("path") or [""])[0]
                    size = int((qs.get("size") or ["900"])[0])
                    size = max(160, min(1800, size))
                    src = archive.resolve_safe_file(rel)
                    thumb = generate_thumbnail(src, archive.thumb_cache_dir, max_size=size)
                    if not thumb:
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Keine Vorschau verfügbar"}, head_only=head_only)
                        return
                    self._send_bytes(
                        status=HTTPStatus.OK,
                        body=thumb.read_bytes(),
                        content_type="image/jpeg",
                        cache_control="public, max-age=86400",
                        head_only=head_only,
                    )
                    return

                if path == "/api/scans/stitch/image":
                    job_id = (qs.get("job") or [""])[0]
                    kind = (qs.get("kind") or ["preview"])[0]
                    img_path = archive.get_stitch_preview_image(job_id, kind)
                    self._send_bytes(
                        status=HTTPStatus.OK,
                        body=img_path.read_bytes(),
                        content_type="image/jpeg",
                        cache_control="no-store",
                        head_only=head_only,
                    )
                    return

                if path == "/api/photo-ref/status":
                    self._send_json(HTTPStatus.OK, archive.photo_matcher.get_status(), head_only=head_only)
                    return

                if path == "/api/review/queue":
                    self._send_json(HTTPStatus.OK, archive.review_manager.get_queue(), head_only=head_only)
                    return

                if path == "/api/review/crop-preview":
                    rel = (qs.get("path") or [""])[0]
                    size = int((qs.get("size") or ["900"])[0])
                    size = max(160, min(1400, size))
                    src = archive.resolve_safe_file(rel)
                    queue = archive.review_manager.get_queue()
                    item = next((it for it in queue.get("items", []) if it.get("rel_path") == rel), None)
                    crop = item.get("crop_proposal") if item else None
                    jpg_bytes = render_crop_overlay_jpeg(src, archive.thumb_cache_dir, crop=crop, max_size=size)
                    self._send_bytes(
                        status=HTTPStatus.OK,
                        body=jpg_bytes,
                        content_type="image/jpeg",
                        cache_control="no-store",
                        head_only=head_only,
                    )
                    return

                if path == "/api/photo-ref/thumb":
                    rel = (qs.get("path") or [""])[0]
                    size = int((qs.get("size") or ["360"])[0])
                    size = max(120, min(1200, size))
                    src = archive.photo_matcher.resolve_ref_photo(rel)
                    thumb = generate_thumbnail(src, archive.thumb_cache_dir, max_size=size)
                    if not thumb:
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Keine Vorschau"}, head_only=head_only)
                        return
                    self._send_bytes(
                        status=HTTPStatus.OK,
                        body=thumb.read_bytes(),
                        content_type="image/jpeg",
                        cache_control="public, max-age=86400",
                        head_only=head_only,
                    )
                    return

                if path == "/api/file":
                    rel = (qs.get("path") or [""])[0]
                    src = archive.resolve_safe_file(rel)
                    ctype, _ = mimetypes.guess_type(str(src))
                    if not ctype:
                        ctype = "application/octet-stream"
                    file_size = src.stat().st_size
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", ctype)
                    self.send_header("Content-Length", str(file_size))
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("X-Content-Type-Options", "nosniff")
                    self.send_header("Content-Disposition", f'attachment; filename="{src.name}"')
                    self.end_headers()
                    if not head_only:
                        with src.open("rb") as fh:
                            while True:
                                chunk = fh.read(1024 * 1024)
                                if not chunk:
                                    break
                                self.wfile.write(chunk)
                    return
            except PermissionError as exc:
                self._send_json(HTTPStatus.FORBIDDEN, {"error": str(exc)}, head_only=head_only)
                return
            except FileNotFoundError as exc:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": str(exc)}, head_only=head_only)
                return
            except ValueError as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)}, head_only=head_only)
                return
            except Exception as exc:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)}, head_only=head_only)
                return

            # Static PWA assets
            rel_path = "index.html" if path in ("", "/") else path.lstrip("/")
            candidate = (resolved_public / rel_path).resolve()
            try:
                candidate.relative_to(resolved_public)
            except ValueError:
                self._send_json(HTTPStatus.FORBIDDEN, {"error": "Forbidden"}, head_only=head_only)
                return

            if candidate.is_dir():
                candidate = candidate / "index.html"
            if not candidate.is_file():
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"}, head_only=head_only)
                return

            content_type, _ = mimetypes.guess_type(str(candidate))
            if not content_type:
                content_type = "application/octet-stream"
            elif content_type.startswith("text/") and "charset=" not in content_type:
                content_type = f"{content_type}; charset=utf-8"

            cache_control = (
                "no-cache, must-revalidate"
                if candidate.suffix in (".html", ".js", ".css", ".webmanifest")
                else "public, max-age=3600"
            )
            self._send_bytes(HTTPStatus.OK, candidate.read_bytes(), content_type, cache_control, head_only=head_only)

        def do_GET(self) -> None:  # noqa: N802
            self._handle_get_or_head(head_only=False)

        def do_HEAD(self) -> None:  # noqa: N802
            self._handle_get_or_head(head_only=True)

        def do_POST(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            path = parsed.path
            qs = parse_qs(parsed.query)
            try:
                if path == "/api/artwork/upload":
                    rel_dir = (qs.get("dir") or [""])[0]
                    role = (qs.get("role") or ["edit"])[0]
                    filename = (qs.get("filename") or [""])[0]
                    length = int(self.headers.get("Content-Length", "0"))
                    result = archive.save_uploaded_file(
                        rel_dir=rel_dir,
                        role=role,
                        filename=filename,
                        stream=self.rfile,
                        content_length=length,
                    )
                    self._send_json(HTTPStatus.CREATED, result)
                    return

                body = self._read_json_body()
                if path == "/api/scans/process":
                    result = archive.process_scan(body)
                    self._send_json(HTTPStatus.CREATED, result)
                    return
                if path == "/api/scans/stitch/preview":
                    rel_paths = body.get("rel_paths") or []
                    result = archive.create_stitch_preview(rel_paths)
                    self._send_json(HTTPStatus.OK, result)
                    return
                if path == "/api/scans/stitch/commit":
                    job_id = str(body.get("job_id", "")).strip()
                    fname = str(body.get("filename", "")).strip() or None
                    result = archive.commit_stitch_job(job_id, filename=fname)
                    self._send_json(HTTPStatus.CREATED, result)
                    return
                if path == "/api/scans/stitch/discard":
                    job_id = str(body.get("job_id", "")).strip()
                    result = archive.discard_stitch_job(job_id)
                    self._send_json(HTTPStatus.OK, result)
                    return
                if path == "/api/photo-ref/reindex":
                    extract_zips = bool(body.get("extract_zips", True))
                    sync = bool(body.get("sync", False))
                    if sync:
                        result = archive.photo_matcher.reindex_sync(extract_zips=extract_zips)
                    else:
                        result = archive.photo_matcher.start_reindex_background(extract_zips=extract_zips)
                    self._send_json(HTTPStatus.OK, result)
                    return
                if path == "/api/photo-ref/search":
                    rel_path = str(body.get("rel_path", "")).strip()
                    top_k = int(body.get("top_k", 6))
                    src = archive.resolve_safe_file(rel_path)
                    result = archive.photo_matcher.search_similar(src, top_k=top_k)
                    self._send_json(HTTPStatus.OK, result)
                    return
                if path == "/api/review/run":
                    sync = bool(body.get("sync", False))
                    force = bool(body.get("force", False))
                    if sync:
                        result = archive.review_manager.run_review_sync(force=force)
                    else:
                        result = archive.review_manager.start_review_background(force=force)
                    self._send_json(HTTPStatus.OK, result)
                    return
                if path == "/api/review/approve":
                    result = archive.review_manager.approve_item(body)
                    self._send_json(HTTPStatus.OK, result)
                    return
                if path == "/api/review/skip":
                    rel_path = str(body.get("rel_path", "")).strip()
                    result = archive.review_manager.skip_item(rel_path)
                    self._send_json(HTTPStatus.OK, result)
                    return
                if path == "/api/artwork/move":
                    rel_dir = str(body.get("rel_dir", "")).strip()
                    target_group = str(body.get("target_group", "")).strip()
                    raw_year = body.get("target_year")
                    year = int(raw_year) if raw_year not in (None, "") else None
                    result = archive.move_artwork(rel_dir, target_group, target_year=year)
                    self._send_json(HTTPStatus.OK, result)
                    return
                if path == "/api/artwork/process-script":
                    rel_dir = str(body.get("rel_dir", "")).strip()
                    action = str(body.get("action", "")).strip()
                    src_rel = str(body.get("source_rel_path", "")).strip() or None
                    result = archive.run_processor(rel_dir=rel_dir, action=action, source_rel_path=src_rel)
                    self._send_json(HTTPStatus.OK, result)
                    return
                if path == "/api/artwork/publish-endless":
                    rel_dir = str(body.get("rel_dir", "")).strip()
                    is_pub = bool(body.get("is_published", False))
                    title_override = body.get("title_de")
                    status_override = str(body.get("status", "")).strip() or None
                    src_rel = str(body.get("source_rel_path", "")).strip() or None
                    export_only = bool(body.get("export_only", False))
                    result = archive.publish_to_endless(
                        rel_dir=rel_dir,
                        is_published=is_pub,
                        title_de=title_override,
                        status=status_override,
                        source_rel_path=src_rel,
                        export_only=export_only,
                    )
                    self._send_json(HTTPStatus.OK, result)
                    return
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
            except PermissionError as exc:
                self._send_json(HTTPStatus.FORBIDDEN, {"error": str(exc)})
            except FileNotFoundError as exc:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": str(exc)})
            except (ValueError, FileExistsError) as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            except Exception as exc:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})

        def do_PUT(self) -> None:  # noqa: N802
            path = urlparse(self.path).path
            try:
                body = self._read_json_body()
                if path == "/api/artwork":
                    rel_dir = str(body.get("rel_dir", "")).strip()
                    result = archive.update_artwork(rel_dir, body)
                    self._send_json(HTTPStatus.OK, result)
                    return
                if path == "/api/categories":
                    cats = body.get("categories")
                    if not isinstance(cats, list):
                        raise ValueError("'categories' Liste erwartet.")
                    result = archive.save_categories_config(cats)
                    self._send_json(HTTPStatus.OK, result)
                    return
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
            except PermissionError as exc:
                self._send_json(HTTPStatus.FORBIDDEN, {"error": str(exc)})
            except FileNotFoundError as exc:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": str(exc)})
            except ValueError as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            except Exception as exc:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})

    return KunstArchivHandler


def create_server(
    host: str = "0.0.0.0",
    port: int = 8081,
    public_dir: Path = DEFAULT_PUBLIC_DIR,
    kunst_root: Path = DEFAULT_KUNST_ROOT,
    state_dir: Path = DEFAULT_STATE_DIR,
    default_categories_path: Path = DEFAULT_CATEGORIES_PATH,
    pricing_path: Path = DEFAULT_PRICING_PATH,
    review_schedule_time: str = DEFAULT_SCHEDULE_TIME,
    start_scheduler: bool = False,
) -> ThreadingHTTPServer:
    archive = KunstArchive(
        kunst_root=kunst_root,
        state_dir=state_dir,
        default_categories_path=default_categories_path,
        pricing_path=pricing_path,
        review_schedule_time=review_schedule_time,
    )
    if start_scheduler:
        archive.review_manager.start_nightly_scheduler()
    handler_cls = make_handler(public_dir=public_dir, archive=archive)

    class ReusableThreadingHTTPServer(ThreadingHTTPServer):
        allow_reuse_address = True
        daemon_threads = True

        def handle_error(self, request: Any, client_address: Any) -> None:
            exc_type = sys.exc_info()[0]
            if exc_type in (ConnectionResetError, BrokenPipeError, TimeoutError):
                return
            super().handle_error(request, client_address)

    srv = ReusableThreadingHTTPServer((host, port), handler_cls)
    srv.archive = archive  # type: ignore[attr-defined]
    return srv


def main() -> None:
    host = os.environ.get("HOST", "0.0.0.0")
    port = int(os.environ.get("PORT", "8081"))
    public_dir = Path(os.environ.get("PUBLIC_DIR", str(DEFAULT_PUBLIC_DIR)))
    kunst_root = Path(os.environ.get("KUNST_ROOT", str(DEFAULT_KUNST_ROOT)))
    state_dir = Path(os.environ.get("STATE_DIR", str(DEFAULT_STATE_DIR)))
    default_cats = Path(os.environ.get("DEFAULT_CATEGORIES_PATH", str(DEFAULT_CATEGORIES_PATH)))
    pricing_path = Path(os.environ.get("PRICING_PATH", str(DEFAULT_PRICING_PATH)))
    review_time = os.environ.get("REVIEW_SCHEDULE_TIME", DEFAULT_SCHEDULE_TIME)

    server = create_server(
        host=host,
        port=port,
        public_dir=public_dir,
        kunst_root=kunst_root,
        state_dir=state_dir,
        default_categories_path=default_cats,
        pricing_path=pricing_path,
        review_schedule_time=review_time,
        start_scheduler=True,
    )

    def _handle_sigterm(_signum: int, _frame: Any) -> None:
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, _handle_sigterm)
    print(
        f"[kunstArchiv] Listening on http://{host}:{port} (kunst: {kunst_root}, Abend-Job: {review_time} Europe/Zurich)",
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.archive.review_manager.stop_nightly_scheduler()  # type: ignore[attr-defined]
        server.server_close()


if __name__ == "__main__":
    main()
