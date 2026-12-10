#!/usr/bin/env python3
"""Try the app with a pretend tree: no Raspberry Pi, no lights, nothing to install.

    python3 demo/serve.py          then open http://localhost:8800

It serves the real page from static/, adding demo.js (a pretend backend that runs in the
browser, plus the slide-out tree) and demo.css.
"""
import http.server
import sys
from pathlib import Path

from build import DEMO, STATIC, page

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8800


class Handler(http.server.SimpleHTTPRequestHandler):
    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/":
            body = page().encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
        elif path.startswith(("/static/", "/demo/")):
            super().do_GET()
        else:
            self.send_error(404)

    def translate_path(self, path):
        top, _, rest = path.split("?")[0].lstrip("/").partition("/")
        root = STATIC if top == "static" else DEMO
        target = (root / rest).resolve()
        return str(target if root in target.parents else root / "missing")

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    print(f"Tree lights demo: http://localhost:{PORT}  (Ctrl+C to stop)", flush=True)
    try:
        http.server.ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
    except KeyboardInterrupt:
        pass
