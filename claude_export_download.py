#!/usr/bin/env python3
"""Download every file of a Claude account data export into one folder.

How the current export format works (observed December 2026):

  * The emailed link (https://claude.ai/export/<org>/download/<token>) opens a
    page. That page asks the claude.ai API for a signed Google Cloud Storage
    URL and downloads a small JSON manifest, manifest-<...>.json.
  * The manifest lists data files (conversations, projects, memories, ...).
    Each entry has its own claude.ai export link of the same shape.
  * Every claude.ai export link works exactly once. A second try returns
    "export_link_used". Turning a link into a signed storage URL needs your
    claude.ai login, and Cloudflare blocks that call from outside a browser.
  * The signed storage URLs need no login and last about 2 hours.

So the work is split:

  1. You open the emailed link in your browser. The manifest lands in Downloads.
  2. This script starts a small receiver on 127.0.0.1 and prints a JavaScript
     snippet (also copied to the clipboard on macOS). You paste it into the
     DevTools console of a signed-in claude.ai tab. It turns each data link
     into a signed URL, then moves the tab to the receiver's page with the
     links after '#', and that page hands them to the script.
  3. The script notices, downloads every zip, checks it, and unpacks it.

Output goes to ~/Downloads/claude-export-<YYYYMMDD-HHMMSS>/, named from the
manifest's own creation time, so the same export always lands in the same
folder. Re-running is safe: files already downloaded and valid are skipped,
and links already resolved are reused from links.json.

Standard library only. Python 3.8+.
"""

from __future__ import annotations

import argparse
import datetime as dt
import http.server
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

DOWNLOADS = Path.home() / "Downloads"
EXPORT_URL_RE = re.compile(
    r"^https://claude\.ai/export/([0-9a-f-]{36})/download/([0-9a-f]+)$", re.I
)
SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*\.zip$")
SIGNED_URL_PREFIX = "https://storage.googleapis.com/"
LINKS_FORMAT = "claude-export-links/1"

SNIPPET_TEMPLATE = r"""(async () => {
  // Claude export link resolver. Paste into the DevTools console of a
  // signed-in https://claude.ai tab. Each link below works only once.
  const job = __JOB__;
  if (location.origin !== "https://claude.ai") {
    console.error("Run this on a https://claude.ai tab.");
    return "wrong origin: run this on a https://claude.ai tab";
  }
  const out = { format: job.format, manifest_created_at: job.manifest_created_at,
                resolved_at: new Date().toISOString(), files: [] };
  let ok = 0;
  for (const f of job.files) {
    const m = f.export_url.match(/\/export\/([0-9a-f-]{36})\/download\/([0-9a-f]+)$/i);
    const rec = { filename: f.filename };
    try {
      const r = await fetch(`/api/organizations/${m[1]}/export_signed_url/${m[2]}?include_files=true`,
                            { method: "POST", credentials: "include" });
      const j = await r.json().catch(() => ({}));
      if (r.ok && j.signed_url) { rec.signed_url = j.signed_url; ok++; }
      else rec.error = (j.error && ((j.error.details && j.error.details.error_code) || j.error.message)) || `HTTP ${r.status}`;
    } catch (e) { rec.error = String(e); }
    out.files.push(rec);
    console.log(rec.filename, rec.error ? "FAILED: " + rec.error : "ok");
  }
  const data = JSON.stringify(out);
  // Backup in this tab, in case the script is not running:
  // copy(sessionStorage.claudeExportLinks) in the console gets it back.
  sessionStorage.claudeExportLinks = data;
  // Hand the result to the script. The part after # never leaves the browser.
  setTimeout(() => { location.href = job.receive_url + "#" + encodeURIComponent(data); }, 300);
  return `${ok} of ${job.files.length} links resolved; handing them to the script.`;
})();
"""


def die(msg: str, code: int = 1) -> None:
    print(f"error: {msg}", file=sys.stderr)
    sys.exit(code)


def load_json(path: Path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def write_json_atomic(path: Path, data) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=1)
    os.replace(tmp, path)


# ---------------------------------------------------------------- manifest

def validate_manifest(m) -> list[dict]:
    if not isinstance(m, dict) or not isinstance(m.get("data_files"), list):
        raise ValueError("not a Claude export manifest (no data_files list)")
    if not m.get("created_at"):
        raise ValueError("manifest has no created_at")
    files, seen = [], set()
    for f in m["data_files"]:
        name, url = f.get("filename", ""), f.get("export_url", "")
        if not SAFE_NAME_RE.match(name) or name in seen:
            raise ValueError(f"unexpected filename in manifest: {name!r}")
        if not EXPORT_URL_RE.match(url):
            raise ValueError(f"unexpected export_url for {name}: {url!r}")
        seen.add(name)
        files.append(f)
    files.sort(key=lambda f: (f.get("batch_index", 0), f["filename"]))
    if m.get("total_files") not in (None, len(files)):
        print(f"warning: manifest says total_files={m['total_files']} but lists {len(files)}")
    return files


def find_manifest(arg: str | None) -> Path:
    if arg:
        p = Path(arg).expanduser()
        if not p.is_file():
            die(f"no such file: {p}")
        return p
    candidates = sorted(DOWNLOADS.glob("manifest-*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    for p in candidates:
        try:
            validate_manifest(load_json(p))
            return p
        except Exception:
            continue
    die(
        "no export manifest found in ~/Downloads.\n"
        "Open the export link from your email in a browser where you are signed in to claude.ai.\n"
        "It downloads manifest-<...>.json. Then run this script again.\n"
        "(Each link works once. If it says the link was used, request a new export.)"
    )


def stamp_of(created_at: str) -> str:
    t = dt.datetime.fromisoformat(created_at.replace("Z", "+00:00"))
    return t.astimezone(dt.timezone.utc).strftime("%Y%m%d-%H%M%S")


# ---------------------------------------------------------------- zips

def zip_ok(path: Path) -> bool:
    try:
        with zipfile.ZipFile(path) as z:
            return z.testzip() is None
    except (zipfile.BadZipFile, OSError):
        return False


def download(url: str, dest: Path, attempts: int = 3) -> None:
    tmp = dest.with_suffix(dest.suffix + ".part")
    last = None
    for i in range(attempts):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "claude-export-download/1"})
            with urllib.request.urlopen(req, timeout=120) as r, open(tmp, "wb") as fh:
                shutil.copyfileobj(r, fh, 1 << 20)
            if not zip_ok(tmp):
                raise ValueError("downloaded file is not a valid zip")
            os.replace(tmp, dest)
            return
        except urllib.error.HTTPError as e:
            last = e
            if e.code in (400, 401, 403, 404):
                break  # expired or bad signature: retrying will not help
        except Exception as e:  # network hiccup, truncated file
            last = e
        time.sleep(2 * (i + 1))
    tmp.unlink(missing_ok=True)
    if isinstance(last, urllib.error.HTTPError) and last.code in (400, 401, 403):
        raise RuntimeError(f"HTTP {last.code}: the signed URL has probably expired (they last about 2 hours)")
    raise RuntimeError(str(last))


def safe_extract(zpath: Path, dest: Path) -> int:
    dest.mkdir(parents=True, exist_ok=True)
    root = dest.resolve()
    n = 0
    with zipfile.ZipFile(zpath) as z:
        for info in z.infolist():
            target = (dest / info.filename).resolve()
            if root != target and root not in target.parents:
                raise RuntimeError(f"{zpath.name}: refusing unsafe path {info.filename!r}")
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with z.open(info) as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst, 1 << 20)
            n += 1
    return n


# ---------------------------------------------------------------- links

class Links:
    """Resolved link records, keyed by filename, persisted to links.json."""

    def __init__(self, path: Path, created_at: str, names: set[str]):
        self.path, self.created_at, self.names = path, created_at, names
        self.recs: dict[str, dict] = {}
        self.lock = threading.Lock()

    def add(self, rec: dict) -> bool:
        name = rec.get("filename")
        if name not in self.names:
            return False
        url = rec.get("signed_url")
        if url is not None and (not isinstance(url, str) or not url.startswith(SIGNED_URL_PREFIX)):
            return False
        with self.lock:
            old = self.recs.get(name)
            if old and old.get("signed_url") and not url:
                return True  # never replace a good URL with a later error
            self.recs[name] = {k: rec[k] for k in ("filename", "signed_url", "error") if k in rec}
            self.save()
        return True

    def load_file(self, p: Path) -> bool:
        try:
            d = load_json(p)
        except Exception:
            return False
        if d.get("format") != LINKS_FORMAT or d.get("manifest_created_at") != self.created_at:
            return False
        for rec in d.get("files", []):
            self.add(rec)
        return True

    def save(self) -> None:
        write_json_atomic(self.path, {
            "format": LINKS_FORMAT,
            "manifest_created_at": self.created_at,
            "files": sorted(self.recs.values(), key=lambda r: r["filename"]),
        })


def downloads_links_files(stamp: str) -> list[Path]:
    # The browser may add " (1)" etc. if a file with that name already exists.
    return sorted(DOWNLOADS.glob(f"claude-export-links-{stamp}*.json"),
                  key=lambda p: p.stat().st_mtime)


RECEIVE_PAGE = b"""<!doctype html><meta charset="utf-8"><title>Claude export</title>
<body style="font:16px system-ui;margin:3em">Sending links to the script...
<script>
const d = location.hash.slice(1);
history.replaceState(null, "", location.pathname);  // keep the links out of history
fetch(location.pathname, { method: "POST", body: decodeURIComponent(d) })
  .then(r => { document.body.textContent = r.ok
      ? "Sent to the script. You can close this tab."
      : "The script rejected the data (HTTP " + r.status + ")."; })
  .catch(e => { document.body.textContent = "Could not reach the script: " + e; });
</script>"""


class Receiver:
    """Serves http://127.0.0.1:<port>/<token>. The snippet navigates the
    claude.ai tab there with the links after '#'; the page POSTs them back
    to its own origin, which Chrome allows without a local-network prompt."""

    def __init__(self, links: Links):
        self.links, self.token, self.done = links, secrets.token_hex(16), threading.Event()
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                if self.path != "/" + outer.token:
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(RECEIVE_PAGE)

            def do_POST(self):
                ok = False
                n = int(self.headers.get("Content-Length") or 0)
                if (self.path == "/" + outer.token and 0 < n < 1 << 20
                        and self.headers.get("Origin") in (None, outer.origin)):
                    try:
                        d = json.loads(self.rfile.read(n))
                        if (d.get("format") == LINKS_FORMAT
                                and d.get("manifest_created_at") == outer.links.created_at):
                            for rec in d.get("files", []):
                                outer.links.add(rec)
                            ok = True
                            outer.done.set()
                    except Exception:
                        ok = False
                self.send_response(204 if ok else 400)
                self.end_headers()

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.origin = f"http://127.0.0.1:{self.server.server_port}"
        self.url = f"{self.origin}/{self.token}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()


def build_snippet(created_at: str, stamp: str, files: list[dict], receive_url: str) -> str:
    job = {
        "format": LINKS_FORMAT,
        "manifest_created_at": created_at,
        "receive_url": receive_url,
        "files": [{"filename": f["filename"], "export_url": f["export_url"]} for f in files],
    }
    return SNIPPET_TEMPLATE.replace("__JOB__", json.dumps(job))


def copy_to_clipboard(text: str) -> bool:
    if shutil.which("pbcopy"):
        subprocess.run(["pbcopy"], input=text.encode(), check=False)
        return True
    return False


def resolve_links(links: Links, need: list[dict], created_at: str, stamp: str,
                  out_dir: Path, timeout: float, clipboard: bool) -> None:
    rx = Receiver(links)
    already = set(downloads_links_files(stamp))
    try:
        snippet = build_snippet(created_at, stamp, need, rx.url)
        snippet_path = out_dir / "resolve-links.js"
        snippet_path.write_text(snippet, encoding="utf-8")
        copied = clipboard and copy_to_clipboard(snippet)
        print()
        print(f"{len(need)} link(s) to resolve. Next steps:")
        print("  1. Open a https://claude.ai tab in the browser where you are signed in.")
        print("  2. Open DevTools: Cmd+Option+J in Chrome, Cmd+Option+C in Safari.")
        print("  3. Paste the snippet into the console and press Enter."
              + (" It is on your clipboard." if copied else ""))
        print(f"     It is also saved at {snippet_path}")
        print("     If the console refuses to paste, type: allow pasting")
        print("  4. The tab moves to a local page that says the links were sent.")
        print("  Each link works once. Run the snippet once only.")
        print(f"\nWaiting up to {int(timeout // 60)} minutes (Ctrl-C to stop) ...", flush=True)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if rx.done.wait(1):
                print("Received links from the browser.")
                return
            new = [p for p in downloads_links_files(stamp) if p not in already]
            if new:
                for p in new:
                    if links.load_file(p):
                        shutil.move(str(p), out_dir / p.name)
                print("Found the links file in Downloads.")
                return
        print("Timed out waiting for the snippet.")
    finally:
        rx.close()


# ---------------------------------------------------------------- main

def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("manifest", nargs="?", help="path to manifest-*.json (default: newest in ~/Downloads)")
    ap.add_argument("--links", help="path to a claude-export-links-*.json saved by the snippet")
    ap.add_argument("--out", help="output folder (default: ~/Downloads/claude-export-<manifest time>)")
    ap.add_argument("--no-extract", action="store_true", help="keep the zips only")
    ap.add_argument("--no-clipboard", action="store_true", help="do not copy the snippet to the clipboard")
    ap.add_argument("--timeout", type=float, default=30, help="minutes to wait for the snippet (default 30)")
    args = ap.parse_args()

    mpath = find_manifest(args.manifest)
    manifest = load_json(mpath)
    try:
        files = validate_manifest(manifest)
    except ValueError as e:
        die(f"{mpath}: {e}")
    created_at = manifest["created_at"]
    stamp = stamp_of(created_at)
    out_dir = Path(args.out).expanduser() if args.out else DOWNLOADS / f"claude-export-{stamp}"
    zip_dir = out_dir / "zips"
    zip_dir.mkdir(parents=True, exist_ok=True)

    print(f"Manifest: {mpath}")
    print(f"Export created {created_at}, {len(files)} files")
    print(f"Output:   {out_dir}", flush=True)

    if mpath.resolve() != (out_dir / "manifest.json").resolve():
        shutil.copy2(mpath, out_dir / "manifest.json")

    def missing() -> list[dict]:
        return [f for f in files if not zip_ok(zip_dir / f["filename"])]

    links = Links(out_dir / "links.json", created_at, {f["filename"] for f in files})
    if links.path.is_file():
        links.load_file(links.path)
    extra = [Path(args.links).expanduser()] if args.links else []
    for p in extra + downloads_links_files(stamp):
        if p.is_file() and links.load_file(p) and p.parent == DOWNLOADS:
            shutil.move(str(p), out_dir / p.name)

    todo = missing()
    need = [f for f in todo if f["filename"] not in links.recs]
    if need:
        resolve_links(links, need, created_at, stamp, out_dir, args.timeout * 60, not args.no_clipboard)

    failures: dict[str, str] = {}
    for f in todo:
        name = f["filename"]
        rec = links.recs.get(name)
        if rec is None:
            failures[name] = "link not resolved yet; rerun the script"
            continue
        if not rec.get("signed_url"):
            failures[name] = f"link could not be resolved: {rec.get('error')}"
            continue
        print(f"Downloading {name} ...", end=" ", flush=True)
        try:
            download(rec["signed_url"], zip_dir / name)
            print(f"{(zip_dir / name).stat().st_size:,} bytes", flush=True)
        except Exception as e:
            print("FAILED")
            failures[name] = str(e)

    todo = missing()
    if not args.no_extract:
        for f in files:
            z = zip_dir / f["filename"]
            if zip_ok(z):
                n = safe_extract(z, out_dir / "extracted" / z.stem)
                print(f"Extracted {f['filename']}: {n} file(s)")

    print()
    print(f"{len(files) - len(todo)} of {len(files)} files downloaded to {zip_dir}")
    if todo:
        for f in todo:
            print(f"  missing {f['filename']}: {failures.get(f['filename'], 'not downloaded')}")
        print("A link that was already used cannot be resolved again; request a new export.")
        print("An expired signed URL (about 2 hours) also needs a new export if its link was used.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
