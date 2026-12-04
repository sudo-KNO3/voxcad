"""Live 3D viewer: a tiny local web server the browser polls for new builds.

GET /                    the viewer page (three.js)
GET /api/state           {"models": [{name, version, size, glb, props, params}], "latest": name}
GET /models/<name>.glb   the model's last good build
"""

from __future__ import annotations

import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources

from . import models
from . import params as P

_server: ThreadingHTTPServer | None = None
_latest: str | None = None
_lock = threading.Lock()


def mark_latest(name: str) -> None:
    global _latest
    with _lock:
        _latest = name


def _detail(m: dict) -> dict:
    """A model's entry for the viewer: its GLB URL, measurements and parameters."""
    out = {**m, "glb": f"/models/{m['name']}.glb?v={m['version']}"}
    try:
        out["props"] = models.props(m["name"])
        out["params"] = P.get_params(models.read_script(m["name"]))
    except Exception:  # a model mid-write; the next poll will have it
        out["props"], out["params"] = None, {}
    return out


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):  # stdout belongs to the MCP protocol; stay quiet
        pass

    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):  # noqa: N802
        path = self.path.split("?", 1)[0]
        if path in ("/", "/index.html"):
            page = resources.files("voxcad").joinpath("static/index.html").read_bytes()
            return self._send(200, page, "text/html; charset=utf-8")
        if path == "/api/state":
            items = [_detail(m) for m in models.list_models()
                     if (models.model_dir(m["name"]) / "model.glb").exists()]
            with _lock:
                latest = _latest
            body = json.dumps({"models": items, "latest": latest}).encode()
            return self._send(200, body, "application/json")
        if path.startswith("/models/") and path.endswith(".glb"):
            name = path[len("/models/") : -len(".glb")]
            try:
                f = models.model_dir(name) / "model.glb"
            except ValueError:
                return self._send(400, b"bad name", "text/plain")
            if f.exists():
                return self._send(200, f.read_bytes(), "model/gltf-binary")
        return self._send(404, b"not found", "text/plain")


def start(port: int | None = None) -> str:
    """Start the viewer once (idempotent) and return its URL. Localhost only."""
    global _server
    if _server is None:
        first = port or int(os.environ.get("VOXCAD_PORT", "8765"))
        for p in range(first, first + 20):
            try:
                _server = ThreadingHTTPServer(("127.0.0.1", p), _Handler)
                break
            except OSError:
                continue
        else:
            raise OSError(f"No free port in {first}-{first + 19}")
        threading.Thread(target=_server.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{_server.server_address[1]}/"
