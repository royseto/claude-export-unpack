# claude-export-unpack

`claude_export_download.py` downloads every file of a Claude account data export into one folder and unpacks it. It needs Python 3.8 or later and nothing else.

## Steps

1. Request an export in Claude settings and wait for the email.
2. Open the email's download link in a browser where you are signed in to claude.ai. It saves `manifest-<...>.json` to Downloads.
3. Run the script:

   ```bash
   python3 claude_export_download.py
   ```

4. The script copies a JavaScript snippet to your clipboard and waits. Open a claude.ai tab, open DevTools (Cmd+Option+J in Chrome), paste the snippet into the console, and press Enter. If Chrome refuses the paste, type `allow pasting` first.
5. The tab moves to a local page that says "Sent to the script." The script then downloads and unpacks everything.

The easier way is to open this repo in Claude Code and say "download my export" with the link. [CLAUDE.md](CLAUDE.md) tells Claude how to run every step in its browser pane. You only sign in.

The result is in `~/Downloads/claude-export-<YYYYMMDD-HHMMSS>/`:

```
manifest.json      the export manifest
zips/              the original zip files
extracted/<name>/  each zip unpacked, e.g. extracted/conversations-000/conversations.json
links.json         the resolved signed URLs (they expire after about 2 hours)
resolve-links.js   the snippet from step 4
```

The folder name comes from the manifest's creation time, so the same export always goes to the same folder. Rerunning the script skips zips that are already downloaded and valid.

## Why the snippet is needed

The export format as of December 2026 works like this:

- Each claude.ai export link, the emailed one and the ones inside the manifest, works only once. A second try returns `export_link_used`.
- Opening a link calls `POST /api/organizations/<org>/export_signed_url/<token>?include_files=true`, which returns a signed Google Cloud Storage URL.
- That API call needs your claude.ai login and is behind Cloudflare, which blocks it from outside a browser. The snippet makes the calls from your signed-in tab.
- A claude.ai page can't read the storage files or send data to a local program. So the snippet moves the tab to a page the script serves on 127.0.0.1, with the links after `#`. That part of an address never leaves the browser.
- The signed storage URLs need no login. They last about 2 hours, so the script downloads them with plain HTTP.

Run the snippet once only. If a link was already used and its file is missing, request a new export.

## Options

- `python3 claude_export_download.py path/to/manifest.json` uses a specific manifest.
- `--links FILE` uses a specific links file.
- `--out DIR` writes somewhere else.
- `--no-extract` keeps the zips only.
- `--no-clipboard` doesn't copy the snippet to the clipboard.
- `--timeout MINUTES` sets how long to wait for the snippet (default 30).
