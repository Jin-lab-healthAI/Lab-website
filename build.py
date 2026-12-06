#!/usr/bin/env python3
"""Static site generator for the Jin Lab website.

Reads YAML from content/, renders Jinja2 templates from templates/,
copies static/ verbatim, and writes everything to _site/.

    python build.py            # build once into _site/
    python build.py --serve    # build, serve on http://localhost:8000, rebuild on save

Everything a non-developer needs to change lives in content/*.yml.
"""

from __future__ import annotations

import argparse
import datetime as dt
import html
import re
import shutil
import sys
from pathlib import Path

import yaml
from jinja2 import Environment, FileSystemLoader, StrictUndefined
from markupsafe import Markup

ROOT = Path(__file__).parent.resolve()
CONTENT = ROOT / "content"
TEMPLATES = ROOT / "templates"
STATIC = ROOT / "static"
OUT = ROOT / "_site"

PAGES = {
    "index.html": "index.html",
    "research.html": "research.html",
    "publications.html": "publications.html",
    "people.html": "people.html",
    "join.html": "join.html",
}


def load_content() -> dict:
    data = {}
    for path in sorted(CONTENT.glob("*.yml")):
        with path.open(encoding="utf-8") as fh:
            data[path.stem] = yaml.safe_load(fh) or {}
    missing = {"site", "research", "people", "publications", "news", "join"} - data.keys()
    if missing:
        sys.exit(f"missing content files: {', '.join(sorted(missing))}")
    return data


def make_env(site: dict) -> Environment:
    env = Environment(
        loader=FileSystemLoader(TEMPLATES),
        autoescape=True,
        undefined=StrictUndefined,
        trim_blocks=True,
        lstrip_blocks=True,
    )
    base = (site.get("base_url") or "").rstrip("/")

    def asset(path: str) -> str:
        """Prefix a site-relative path with base_url (for project pages)."""
        return f"{base}/{str(path).lstrip('/')}" if base else str(path).lstrip("/")

    def highlight(authors: str, names: list[str]) -> Markup:
        """Bold the lab's own author names inside an author string."""
        out = html.escape(authors)
        for name in sorted(names, key=len, reverse=True):
            safe = html.escape(name)
            out = re.sub(rf"(?<![\w>]){re.escape(safe)}(?![\w])", f"<strong>{safe}</strong>", out)
        return Markup(out)

    def initials(name: str) -> str:
        parts = [p for p in re.split(r"[\s,]+", name) if p and p[0].isalpha()]
        return "".join(p[0] for p in parts[:2]).upper()

    def slug(text: str) -> str:
        return re.sub(r"[^a-z0-9]+", "-", str(text).lower()).strip("-")

    env.filters.update(asset=asset, highlight=highlight, initials=initials, slug=slug)
    env.globals.update(
        asset=asset,
        now=dt.datetime.now(dt.timezone.utc),
        year=dt.datetime.now(dt.timezone.utc).year,
    )
    return env


def group_publications(pubs: list[dict]) -> list[tuple[int, list[dict]]]:
    years = sorted({p["year"] for p in pubs}, reverse=True)
    return [(y, [p for p in pubs if p["year"] == y]) for y in years]


def write_sitemap(site: dict, pages: list[str]) -> None:
    root = (site.get("site_url") or "").rstrip("/") + (site.get("base_url") or "").rstrip("/")
    today = dt.date.today().isoformat()
    urls = "\n".join(
        f"  <url><loc>{root}/{p}</loc><lastmod>{today}</lastmod></url>" for p in pages
    )
    (OUT / "sitemap.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        f"{urls}\n</urlset>\n",
        encoding="utf-8",
    )
    (OUT / "robots.txt").write_text(
        f"User-agent: *\nAllow: /\nSitemap: {root}/sitemap.xml\n", encoding="utf-8"
    )


def build() -> None:
    data = load_content()
    site = data["site"]
    env = make_env(site)

    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir(parents=True)
    shutil.copytree(STATIC, OUT / "static")
    (OUT / ".nojekyll").touch()
    for extra in ("CNAME",):
        if (ROOT / extra).exists():
            shutil.copy2(ROOT / extra, OUT / extra)

    pubs = data["publications"]["publications"]
    ctx = {
        "site": site,
        "research": data["research"],
        "people": data["people"],
        "pubs": data["publications"],
        "publications": pubs,
        "pub_years": group_publications(pubs),
        "pub_types": sorted({p.get("type", "journal") for p in pubs}),
        "selected_pubs": [p for p in pubs if p.get("selected")],
        "news": data["news"]["items"],
        "join": data["join"],
    }

    for out_name, template_name in PAGES.items():
        page = env.get_template(template_name).render(page_name=out_name, **ctx)
        (OUT / out_name).write_text(page, encoding="utf-8")
        print(f"  wrote _site/{out_name}  ({len(page):,} bytes)")

    write_sitemap(site, list(PAGES))
    print(f"built {len(PAGES)} pages into {OUT.relative_to(ROOT)}/")


# --- Local preview server -------------------------------------------------
# Used only by `python build.py --serve`. The deploy build (`python build.py`)
# never runs this code, so nothing below ends up on the live site.

WATCHED = (CONTENT, TEMPLATES, STATIC)

# Tiny script added to pages *only while previewing*: it asks the server every
# second whether the site was rebuilt, and reloads the page when it was.
LIVE_RELOAD = b"""<script>
(function () {
  var seen = null;
  setInterval(function () {
    fetch("/__build_id", {cache: "no-store"})
      .then(function (r) { return r.text(); })
      .then(function (id) { if (seen === null) seen = id; else if (id !== seen) location.reload(); })
      .catch(function () {});
  }, 1000);
})();
</script>
"""


def snapshot() -> dict:
    """Modification time of every file the site is built from."""
    files = {}
    for folder in WATCHED:
        for path in folder.rglob("*"):
            if path.is_file() and path.name != ".DS_Store":
                try:
                    files[str(path)] = path.stat().st_mtime
                except FileNotFoundError:
                    pass
    return files


def safe_build() -> bool:
    """Build, but report errors (e.g. a YAML typo) instead of stopping the server."""
    try:
        build()
        return True
    except SystemExit as exc:
        print(f"\n!! build failed: {exc}\n   Fix the file and save again.\n")
    except Exception as exc:  # noqa: BLE001 - show any error, keep serving
        print(f"\n!! build failed: {type(exc).__name__}: {exc}\n   Fix the file and save again.\n")
    return False


def serve(port: int = 8000) -> None:
    import http.server
    import socketserver
    import threading
    import time

    state = {"build_id": str(time.time())}
    lock = threading.Lock()

    class Handler(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(OUT), **kwargs)

        def log_message(self, *args):  # keep the Terminal quiet
            pass

        def end_headers(self):
            self.send_header("Cache-Control", "no-store")
            super().end_headers()

        def do_GET(self):
            path = self.path.split("?", 1)[0].split("#", 1)[0]
            if path == "/__build_id":
                return self._send(state["build_id"].encode(), "text/plain")
            if path.endswith("/"):
                path += "index.html"
            if path.endswith(".html"):
                with lock:
                    file = OUT / path.lstrip("/")
                    if file.is_file():
                        body = file.read_bytes()
                        if b"</body>" in body:
                            body = body.replace(b"</body>", LIVE_RELOAD + b"</body>", 1)
                        else:
                            body += LIVE_RELOAD
                        return self._send(body, "text/html; charset=utf-8")
            with lock:
                return super().do_GET()

        def _send(self, body: bytes, ctype: str):
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    def watch():
        before = snapshot()
        while True:
            time.sleep(0.5)
            now = snapshot()
            if now != before:
                time.sleep(0.2)  # let the editor finish saving
                now = snapshot()
                changed = sorted(
                    Path(f).relative_to(ROOT).as_posix()
                    for f in set(now) | set(before)
                    if now.get(f) != before.get(f)
                )
                print(f"\nchanged: {', '.join(changed[:5])}{' ...' if len(changed) > 5 else ''}")
                with lock:
                    ok = safe_build()
                if ok:
                    state["build_id"] = str(time.time())
                    print("rebuilt - open pages refresh themselves")
                before = now

    threading.Thread(target=watch, daemon=True).start()

    socketserver.TCPServer.allow_reuse_address = True
    with socketserver.ThreadingTCPServer(("", port), Handler) as httpd:
        httpd.daemon_threads = True
        print(f"serving http://localhost:{port}  (Ctrl-C to stop)")
        print("watching content/, templates/ and static/ - save a file and the page updates")
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            print("\nstopped")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--serve", action="store_true", help="serve _site/ after building, rebuild on save")
    ap.add_argument("--port", type=int, default=8000)
    args = ap.parse_args()
    if args.serve:
        safe_build()
        serve(args.port)
    else:
        build()
