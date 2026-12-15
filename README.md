# claude-export-unpack

Use this to get a complete local copy of your Claude account data, such as for a backup or to work with your conversations as JSON.

`claude_export_download.py` downloads every file of a Claude account data export into one folder, checks each one, and unpacks it. It needs Python 3.8 or later and nothing else.

## Which exports this is for

Claude exports used to arrive as a single zip. If yours did, you don't need this tool. Unzip the file.

As of December 2026, an export arrives as a small JSON manifest that lists several zips, one per kind of data. Each zip has its own download link. This tool handles that format. The kinds seen so far are conversations, projects, memories, artifact_data, claude_code_cloud, frames, feedback, personal_finance and light_metadata.

## Before you start: every link works once

Each export link works only once. That includes the link in the email and each link inside the manifest. A second try returns `export_link_used`, and the only fix is to request a new export. Don't open a link to "check" it.

## Steps

The browser handoff was tested on macOS in the Claude desktop app's browser pane, which is Chromium. Desktop Chrome should behave the same, but these exact steps haven't been run in it.

1. Request an export in Claude settings and wait for the email.
2. Open the email's download link in Chrome while signed in to claude.ai. It saves `manifest-<...>.json` to Downloads.
3. Run the script:

   ```bash
   python3 claude_export_download.py
   ```

4. The script saves a JavaScript snippet to `resolve-links.js` in its output folder, copies it to the clipboard on macOS, and waits. Read the snippet before you run it. It calls claude.ai's own export endpoint for each link and then moves the tab to a page the script serves on 127.0.0.1. It sends nothing anywhere else.
5. Open a claude.ai tab and open the DevTools console with Cmd+Option+J (Ctrl+Shift+J on Windows and Linux). Paste the snippet and press Enter. If Chrome refuses the paste, type `allow pasting` first.
6. The tab moves to a local page that says "Sent to the script." The script then downloads and unpacks everything.

You can also open this repo in the Claude desktop app's Code tab and say "download my export" with the link. [CLAUDE.md](CLAUDE.md) tells Claude how to run every step in the app's built-in browser pane, and you only sign in. This needs the desktop app. The Claude Code CLI and the Claude in Chrome extension can't open claude.ai this way.

## What you get

The result is in `~/Downloads/claude-export-<YYYYMMDD-HHMMSS>/`:

```
manifest.json      the export manifest
zips/              the original zip files
extracted/<name>/  each zip unpacked, e.g. extracted/conversations-000/conversations.json
links.json         the resolved signed URLs (they expire after about 2 hours)
resolve-links.js   the snippet from step 4
```

The folder name comes from the manifest's creation time, so the same export always goes to the same folder. Rerunning the script is safe. It skips zips that are already downloaded and valid, and folders that are already unpacked.

## Is the script worth it?

For a small export you could instead copy each `export_url` from the manifest into Chrome's address bar, one at a time. That avoids DevTools, but it hasn't been tested here, and a mistyped or repeated link is lost. The script is worth it when there are many files, or when you want each zip checked, unpacked, and safe to resume.

## Why the snippet is needed

- Opening an export link calls `POST /api/organizations/<org>/export_signed_url/<token>?include_files=true`, which returns a signed Google Cloud Storage URL.
- That call needs your claude.ai login and is behind Cloudflare, which blocks it from outside a browser. The snippet makes the calls from your signed-in tab.
- A claude.ai page can't read the storage files or send data to a local program. So the snippet moves the tab to a page the script serves on 127.0.0.1, with the links after `#`. That part of an address never leaves the browser.
- The signed storage URLs need no login. They last about 2 hours, so the script downloads them with plain HTTP right away.

## If something goes wrong

- If the script wasn't running when the snippet finished, the links are still in the claude.ai tab. Run `copy(sessionStorage.claudeExportLinks)` in its console, save the clipboard to a file, and rerun the script with `--links FILE`.
- `export_link_used` or `export_consumed` means that link was used. If its zip wasn't downloaded, request a new export.
- Other link errors, such as a network error or HTTP 429, are retried. Rerun the script and run the new snippet. It only asks for those links.
- HTTP 403 on a download means the signed URL expired. If its link was already used, request a new export.

## Options

- `python3 claude_export_download.py path/to/manifest.json` uses a specific manifest.
- `--links FILE` loads resolved links saved from the browser tab first.
- `--out DIR` writes somewhere else.
- `--no-extract` keeps the zips only.
- `--no-clipboard` doesn't copy the snippet to the clipboard.
- `--timeout MINUTES` sets how long to wait for the snippet (default 30).
