"""Local web UI: upload PDFs, type keywords, get the hits back as JSON.

    python run_web.py            # then open http://127.0.0.1:8000
    python run_web.py --port 8080 --open

Only the Python standard library is used to serve it, so nothing is installed
for the UI. The page reads the chosen files in the browser, base64-encodes
them and POSTs them to ``/api/run`` with the keywords, so no multipart parser
and no extra dependency is needed here.

``POST /api/run`` writes the uploads to a temporary folder, calls the same
``run_pipeline()`` the CLI uses, and returns the JSON report the CLI writes
to disk. The temporary folder is deleted before the response is sent, and the
response never contains a temporary path: each document is named by the file
the user uploaded.

The optional AI relevance filter (``webapp/ai.py``) is the one part that sends
text off this computer, and only when the user asks for it.

It listens on 127.0.0.1 only (never 0.0.0.0), so the page is reachable from
this computer and not from the network.
"""

from __future__ import annotations

import sys
from pathlib import Path

if __package__ in (None, ""):  # run as a plain script: add the project root
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import argparse
import base64
import binascii
import dataclasses
import json
import os
import shutil
import tempfile
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from src.config import load_settings
from src.ingest.loader import doc_id_for
from src.pipeline import TOOL_VERSION, run_pipeline
from src.report import json_writer
from webapp import ai, hybrid, nlp, risk

HOST = "127.0.0.1"
DEFAULT_PORT = 8000
STATIC = Path(__file__).resolve().parent / "static"
# The only files served besides the page itself.
ASSETS = {
    "/styles.css": "text/css; charset=utf-8",
    "/app.js": "text/javascript; charset=utf-8",
    "/ai.js": "text/javascript; charset=utf-8",
    "/contract.js": "text/javascript; charset=utf-8",
    "/segmented.js": "text/javascript; charset=utf-8",
    "/risk.js": "text/javascript; charset=utf-8",
}

# Guards on what one request may contain. The body is base64, so a 120 MB
# request is about 90 MB of PDFs -- enough for a folder, small enough that a
# mistake cannot exhaust memory.
MAX_BODY = 120 * 1024 * 1024
MAX_FILES = 200


class RequestError(Exception):
    """A client mistake, answered with its status and message."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


def _int(payload: dict, key: str, default: int, minimum: int, maximum: int) -> int:
    try:
        value = int(payload.get(key, default))
    except (TypeError, ValueError):
        return default
    return max(minimum, min(maximum, value))


def _float(payload: dict, key: str, default: float, minimum: float, maximum: float) -> float:
    try:
        value = float(payload.get(key, default))
    except (TypeError, ValueError):
        return default
    return max(minimum, min(maximum, value))


def _decode_files(payload: dict) -> list[tuple[str, bytes]]:
    """Validate the uploaded files and return ``(name, bytes)`` pairs."""
    files = payload.get("files")
    if not isinstance(files, list) or not files:
        raise RequestError(400, "no PDFs were uploaded")
    if len(files) > MAX_FILES:
        raise RequestError(400, f"at most {MAX_FILES} PDFs per run")

    decoded: list[tuple[str, bytes]] = []
    for entry in files:
        if not isinstance(entry, dict):
            raise RequestError(400, "each file must be an object with name and data")
        name = entry.get("name")
        data = entry.get("data")
        if not isinstance(name, str) or not name.strip():
            raise RequestError(400, "a file is missing its name")
        if not isinstance(data, str) or not data:
            raise RequestError(400, f"{name}: no data was sent")
        try:
            content = base64.b64decode(data, validate=True)
        except (binascii.Error, ValueError):
            raise RequestError(400, f"{name}: the data is not valid base64")
        if not content:
            raise RequestError(400, f"{name}: the file is empty")
        decoded.append((Path(name).name, content))
    return decoded


def run_request(payload: dict) -> dict:
    """Run the pipeline for one request and return the JSON report."""
    if not isinstance(payload, dict):
        raise RequestError(400, "expected a JSON object")

    keywords_text = payload.get("keywords")
    if not isinstance(keywords_text, str) or not keywords_text.strip():
        raise RequestError(400, "type at least one keyword")

    uploads = _decode_files(payload)

    settings = dataclasses.replace(
        load_settings(),
        recursive=True,
        ocr_enabled=bool(payload.get("ocr", False)),
        fuzzy_threshold=_float(payload, "fuzzy_threshold", 85.0, 0.0, 100.0),
        max_hits_per_page=_int(payload, "max_hits_per_page", 50, 1, 500),
        context_chars=_int(payload, "context_chars", 60, 0, 400),
    )

    work = Path(tempfile.mkdtemp(prefix="pdfx-web-"))
    try:
        input_dir = work / "uploads"
        input_dir.mkdir()

        names: dict[str, str] = {}
        for name, content in uploads:
            stored = input_dir / name
            stored.write_bytes(content)
            names[doc_id_for(stored)] = name

        run = run_pipeline(
            dataclasses.replace(
                settings,
                input_dir=input_dir,
                extracted_dir=work / "extracted",
                results_dir=work / "results",
            ),
            input_dir=input_dir,
            keywords_text=keywords_text,
        )
    finally:
        shutil.rmtree(work, ignore_errors=True)

    report = json_writer.run_to_dict(run)
    report["input_dir"] = "uploaded files"
    report["run_id"] = ai.remember(run)
    for doc in report["documents"]:
        doc["file"] = names.get(doc["doc_id"], Path(doc["path"]).name)
        doc["path"] = doc["file"]
    return report


class Handler(BaseHTTPRequestHandler):
    server_version = f"PDFTextExtractor/{TOOL_VERSION}"

    # --- responses ---------------------------------------------------
    def _send(self, status: int, content_type: str, body: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, status: int, data: dict) -> None:
        self._send(
            status,
            "application/json; charset=utf-8",
            json.dumps(data, ensure_ascii=False).encode("utf-8"),
        )

    # --- routes ------------------------------------------------------
    def do_GET(self) -> None:  # noqa: N802 (http.server's naming)
        if self.path in ("/", "/index.html", "/contract"):
            try:
                home = self.path != "/contract"
                page = (STATIC / ("home.html" if home else "index.html")).read_bytes()
            except OSError as exc:
                self._send(
                    500,
                    "text/plain; charset=utf-8",
                    f"the page is missing: {exc}".encode("utf-8"),
                )
                return
            self._send(200, "text/html; charset=utf-8", page)
        elif self.path == "/risk":
            self._send(200, "text/html; charset=utf-8", (STATIC / "risk.html").read_bytes())
        elif self.path in ASSETS:
            self._send(200, ASSETS[self.path], (STATIC / self.path[1:]).read_bytes())
        elif self.path.startswith("/api/risk/"):
            self._risk_view()
        elif self.path == "/api/ai":
            self._send_json(200, ai.status())
        elif self.path.startswith("/api/job?id="):
            try:
                self._send_json(200, ai.job_status(self.path.split("=", 1)[1]))
            except ai.AiError as exc:
                self._send_json(exc.status, {"error": str(exc)})
        elif self.path == "/api/health":
            self._send_json(200, {"ok": True, "version": TOOL_VERSION})
        else:
            self._send(404, "text/plain; charset=utf-8", b"not found")

    def _risk_view(self) -> None:
        """The contract beside the findings: a page image, or where a clause sits."""
        url = urlparse(self.path)
        query = {key: values[0] for key, values in parse_qs(url.query).items()}
        try:
            if url.path == "/api/risk/page":
                image = risk.page_image(query.get("plan", ""), int(query.get("n", "0")),
                                        int(query.get("w", "900")))
                self._send(200, "image/png", image)
            elif url.path == "/api/risk/marks":
                self._send_json(200, risk.marks(query.get("plan", ""), query.get("id", "")))
            else:
                self._send(404, "text/plain; charset=utf-8", b"not found")
        except ValueError:
            self._send_json(400, {"error": "the request could not be understood"})
        except ai.AiError as exc:
            self._send_json(exc.status, {"error": str(exc)})

    def do_POST(self) -> None:  # noqa: N802
        routes = {
            "/api/run": run_request,
            "/api/suggest": ai.start_suggest,
            "/api/classify": ai.start_classify,
            "/api/cancel": ai.cancel_job,
            "/api/contract/plan": ai.contract_plan,
            "/api/contract/analyse": ai.contract_analyse,
            "/api/nlp/analyse": nlp.analyse,
            "/api/hybrid/plan": hybrid.contract_plan,
            "/api/hybrid/analyse": hybrid.contract_analyse,
            "/api/risk/plan": risk.plan,
            "/api/risk/estimate": risk.estimate,
            "/api/risk/analyse": risk.analyse,
        }
        route = routes.get(self.path)
        if route is None:
            self._send(404, "text/plain; charset=utf-8", b"not found")
            return

        try:
            payload = self._read_json()
            report = route(payload)
        except (RequestError, ai.AiError) as exc:
            self._send_json(exc.status, {"error": str(exc)})
        except Exception as exc:  # never leak a traceback to the page
            self._send_json(500, {"error": f"unexpected failure: {exc}"})
        else:
            self._send_json(200, report)

    def _read_json(self) -> dict:
        content_type = (self.headers.get("Content-Type") or "").split(";")[0].strip()
        if content_type.lower() != "application/json":
            raise RequestError(415, "send the request as application/json")
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            raise RequestError(400, "invalid Content-Length")
        if length <= 0:
            raise RequestError(400, "the request body is empty")
        if length > MAX_BODY:
            raise RequestError(413, "the upload is too large")

        raw = self.rfile.read(length)
        try:
            return json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise RequestError(400, f"invalid JSON: {exc}")

    # --- logging -----------------------------------------------------
    def log_message(self, fmt: str, *args) -> None:
        print(f"  web: {self.address_string()} {fmt % args}")


class _Server(ThreadingHTTPServer):
    """HTTP server that refuses a port another server already holds.

    On Windows, SO_REUSEADDR (the socketserver default) lets a SECOND server
    bind a port that is already in use, so two copies would both answer and
    which one gets a request would be arbitrary. Turning it off makes the
    second copy fail loudly instead, which ``main()`` reports.
    """

    allow_reuse_address = os.name != "nt"


def make_server(host: str = HOST, port: int = DEFAULT_PORT) -> ThreadingHTTPServer:
    """Build (but do not start) the server; port 0 picks a free port."""
    return _Server((host, port), Handler)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="pdf-extractor-web",
        description="Local upload UI for the PDF text extractor.",
    )
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"default {DEFAULT_PORT}")
    parser.add_argument("--open", action="store_true", help="open the page in the browser")
    args = parser.parse_args(argv)

    try:
        server = make_server(HOST, args.port)
    except OSError as exc:
        print(f"error: could not listen on {HOST}:{args.port} ({exc})", file=sys.stderr)
        print("hint: choose another port with --port", file=sys.stderr)
        return 2

    host, port = server.server_address[:2]
    url = f"http://{host}:{port}/"
    print(f"PDF text extractor {TOOL_VERSION} - web UI")
    print(f"open {url} in your browser (Ctrl+C to stop)")

    if args.open:
        webbrowser.open(url)

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print()
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
