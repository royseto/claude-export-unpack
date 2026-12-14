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
  2. This script prints a short JavaScript snippet (and copies it to the
     clipboard on macOS). You paste it into the DevTools console of a signed-in
     claude.ai tab. It turns each data link into a signed URL and saves them
     as claude-export-links-<stamp>.json in Downloads.
  3. You press Enter here. The script downloads every zip, checks it, and
     unpacks it.

Output goes to ~/Downloads/claude-export-<YYYYMMDD-HHMMSS>/, named from the
manifest's own creation time, so the same export always lands in the same
folder. Re-running is safe: files already downloaded and valid are skipped.

Standard library only. Python 3.8+.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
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
    return;
  }
  const out = { format: job.format, manifest_created_at: job.manifest_created_at,
                resolved_at: new Date().toISOString(), files: [] };
  for (const f of job.files) {
    const m = f.export_url.match(/\/export\/([0-9a-f-]{36})\/download\/([0-9a-f]+)$/i);
    const rec = { filename: f.filename };
    try {
      const r = await fetch(`/api/organizations/${m[1]}/export_signed_url/${m[2]}?include_files=true`,
                            { method: "POST", credentials: "include" });
      const j = await r.json().catch(() => ({}));
      if (r.ok && j.signed_url) rec.signed_url = j.signed_url;
      else rec.error = (j.error && ((j.error.details && j.error.details.error_code) || j.error.message)) || `HTTP ${r.status}`;
    } catch (e) { rec.error = String(e); }
    out.files.push(rec);
    console.log(rec.filename, rec.error ? "FAILED: " + rec.error : "ok");
  }
  if (!window.__claudeExportNoSave) {
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([JSON.stringify(out, null, 1)], { type: "application/json" }));
    a.download = job.links_filename;
    document.body.appendChild(a); a.click(); a.remove();
    console.log("Saved " + job.links_filename + " to your Downloads folder. Go back to the terminal and press Enter.");
  }
  return out;
})();
"""


def die(msg: str, code: int = 1) -> None:
    print(f"error: {msg}", file=sys.stderr)
    sys.exit(code)


def load_json(path: Path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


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

def links_filename(created_stamp: str) -> str:
    return f"claude-export-links-{created_stamp}.json"


def find_links(arg: str | None, created_at: str, out_dir: Path, stamp: str) -> dict | None:
    paths = []
    if arg:
        paths.append(Path(arg).expanduser())
    # The browser may add " (1)" etc. if a file with that name already exists.
    paths += sorted(DOWNLOADS.glob(f"claude-export-links-{stamp}*.json"),
                    key=lambda p: p.stat().st_mtime, reverse=True)
    paths.append(out_dir / "links.json")
    for p in paths:
        if not p.is_file():
            continue
        try:
            d = load_json(p)
        except Exception:
            continue
        if d.get("format") == LINKS_FORMAT and d.get("manifest_created_at") == created_at:
            d["_path"] = p
            return d
    return None


def build_snippet(created_at: str, stamp: str, files: list[dict]) -> str:
    job = {
        "format": LINKS_FORMAT,
        "manifest_created_at": created_at,
        "links_filename": links_filename(stamp),
        "files": [{"filename": f["filename"], "export_url": f["export_url"]} for f in files],
    }
    return SNIPPET_TEMPLATE.replace("__JOB__", json.dumps(job))


def copy_to_clipboard(text: str) -> bool:
    if shutil.which("pbcopy"):
        subprocess.run(["pbcopy"], input=text.encode(), check=False)
        return True
    return False


# ---------------------------------------------------------------- main

def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("manifest", nargs="?", help="path to manifest-*.json (default: newest in ~/Downloads)")
    ap.add_argument("--links", help="path to claude-export-links-*.json (default: found in ~/Downloads)")
    ap.add_argument("--out", help="output folder (default: ~/Downloads/claude-export-<manifest time>)")
    ap.add_argument("--no-extract", action="store_true", help="keep the zips only")
    ap.add_argument("--no-wait", action="store_true", help="print the snippet and exit instead of waiting")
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
    print(f"Output:   {out_dir}")

    if mpath.resolve() != (out_dir / "manifest.json").resolve():
        shutil.copy2(mpath, out_dir / "manifest.json")

    def missing() -> list[dict]:
        return [f for f in files if not zip_ok(zip_dir / f["filename"])]

    todo = missing()
    failures: dict[str, str] = {}
    while todo:
        links = find_links(args.links, created_at, out_dir, stamp)
        if links is None:
            snippet = build_snippet(created_at, stamp, todo)
            (out_dir / "resolve-links.js").write_text(snippet, encoding="utf-8")
            copied = copy_to_clipboard(snippet)
            print()
            print(f"{len(todo)} file(s) still to download. Next steps:")
            print("  1. Open a https://claude.ai tab in the browser where you are signed in.")
            print("  2. Open DevTools: Cmd+Option+J in Chrome, Cmd+Option+C in Safari.")
            print("  3. Paste the snippet into the console and press Enter."
                  + (" It is on your clipboard." if copied else ""))
            print(f"     (It is also saved at {out_dir / 'resolve-links.js'}.)")
            print("     If the console refuses to paste, type: allow pasting")
            print(f"  4. Wait for it to save {links_filename(stamp)} to Downloads.")
            print("  Each link works once. Run the snippet once only.")
            if args.no_wait or not sys.stdin.isatty():
                print("\nThen run this script again.")
                return 2
            input("\nPress Enter when the links file is in Downloads... ")
            continue

        lpath = links["_path"]
        by_name = {r.get("filename"): r for r in links.get("files", [])}
        for f in todo:
            name = f["filename"]
            rec = by_name.get(name)
            if rec is None:
                failures[name] = "not in links file"
                continue
            url = rec.get("signed_url")
            if not url:
                failures[name] = f"link could not be resolved: {rec.get('error')}"
                continue
            if not url.startswith(SIGNED_URL_PREFIX):
                failures[name] = "unexpected signed URL host; skipped"
                continue
            print(f"Downloading {name} ...", end=" ", flush=True)
            try:
                download(url, zip_dir / name)
                print(f"{(zip_dir / name).stat().st_size:,} bytes")
            except Exception as e:
                print("FAILED")
                failures[name] = str(e)
        # Keep the links file with the export, out of the Downloads root.
        if lpath.resolve() != (out_dir / "links.json").resolve():
            shutil.move(str(lpath), out_dir / "links.json")
        break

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
        print("If a link was already used, request a new export from Claude settings.")
        print("If a signed URL expired, rerun the script. Links already used cannot be resolved again.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
