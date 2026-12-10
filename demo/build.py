#!/usr/bin/env python3
"""Build the demo as plain files in dist/, for any static host (Vercel uses this, see vercel.json).

    python3 demo/build.py
"""
import shutil
from pathlib import Path

DEMO = Path(__file__).resolve().parent
STATIC = DEMO.parent / "static"
DIST = DEMO.parent / "dist"
INJECT = '<link rel="stylesheet" href="/demo/demo.css">\n<script src="/demo/demo.js"></script>\n</head>'


def page():
    """The real page with the pretend backend and tree added."""
    return (STATIC / "index.html").read_text(encoding="utf-8").replace("</head>", INJECT, 1)


def build():
    shutil.rmtree(DIST, ignore_errors=True)
    shutil.copytree(STATIC, DIST / "static")
    (DIST / "demo").mkdir()
    for name in ("demo.js", "demo.css"):
        shutil.copy(DEMO / name, DIST / "demo" / name)
    (DIST / "index.html").write_text(page(), encoding="utf-8")
    print(f"Built the demo in {DIST}")


if __name__ == "__main__":
    build()
