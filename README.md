# claude-export-unpack

An unofficial tool that downloads every file of a Claude account data export into one folder. It checks each file and unpacks it. Use it for a backup, or to work with your conversations as JSON.

This project is not made by Anthropic and is not affiliated with it. It relies on how claude.ai exports behaved in December 2026, which isn't a documented API and may change without notice.

## Do you need this?

Claude exports used to arrive as a single zip. If yours did, you don't need this tool. Unzip the file.

As of December 2026, the emailed link gives you a small JSON manifest instead. The manifest lists several zips, one per kind of data, and each zip has its own download link. This tool handles that format. The kinds seen so far are conversations, projects, memories, artifact_data, claude_code_cloud, frames, feedback, personal_finance, reflections and light_metadata.

For an export with only a few files, you could instead paste each `export_url` from the manifest into your browser's address bar, one at a time. That avoids the console step below, but it hasn't been tested. Also, a mistyped or repeated link is lost. The script is most useful when there are many files, or when you want each zip checked, unpacked and safe to resume.

## Read this first

**Every export link works once.** That includes the link in the email and each link inside the manifest. A second try returns `export_link_used`, and the only fix is to request a new export. Don't open a link just to check it.

**One step runs code in your signed-in claude.ai tab.** You paste a JavaScript snippet into the browser's DevTools console. Code you run there acts as you on claude.ai. Never paste console code you haven't read, from this project or anywhere else. The script saves the snippet to `resolve-links.js` so you can read it first. It is about 40 lines and does only this:

1. For each link in your manifest, it calls claude.ai's own export endpoint from your tab and gets back a temporary download URL.
2. It keeps a copy of the results in that tab's `sessionStorage`, in case the script isn't running.
3. It moves the tab to a page the script serves on `127.0.0.1`, with the results after `#` in the address. That part of an address is never sent to any server. The local page hands the results to the script.

The snippet sends nothing to any other site. The download URLs it returns need no login and expire after about 2 hours, so treat the output folder's `links.json` as private until then.

## Requirements

- Python 3.8 or later. The script uses only the standard library.
- Chrome, signed in to claude.ai. Other Chromium-based browsers should work but haven't been tested.
- macOS was the only system tested. On macOS the script also copies the snippet to your clipboard with `pbcopy`. Elsewhere, open `resolve-links.js` and copy it yourself.

## Steps

1. Request an export in Claude's settings and wait for the email.
2. Open the email's download link in Chrome while signed in to claude.ai. It saves `manifest-<...>.json` to your Downloads folder.
3. Run the script:

   ```bash
   python3 claude_export_download.py
   ```

   With no arguments it uses the newest `manifest-*.json` in `~/Downloads`.
4. The script writes `resolve-links.js` to its output folder, copies it to the clipboard on macOS, and waits. Read the snippet.
5. In a Chrome tab on claude.ai, open the DevTools console with Cmd+Option+J on macOS or Ctrl+Shift+J on Windows and Linux. Paste the snippet and press Enter, once. If the browser refuses the paste, type `allow pasting` and press Enter first.
6. The tab moves to a local page that says "Sent to the script." The script then downloads and unpacks everything.

These steps were tested end to end in desktop Chrome on macOS in December 2026.

## Using it with Claude

The repo includes [SKILL.md](skills/claude-export-download/SKILL.md), which tells Claude how to run the script and recover from errors. Expect to do the browser steps yourself: opening the emailed link (step 2) and pasting the snippet into Chrome's console (step 5). Claude can run the script and report the results.

Claude can't reliably run the snippet for you. In December 2026, the Claude desktop app's built-in browser refused to run JavaScript on claude.ai pages from a Claude session, and the Claude in Chrome extension can't open claude.ai at all. An earlier version of this tool did run the snippet in the desktop app's browser pane, but that path no longer passes, so don't count on it.

## What you get

The result is in `~/Downloads/claude-export-<YYYYMMDD-HHMMSS>/`:

```
manifest.json      the export manifest
zips/              the original zip files
extracted/<name>/  each zip unpacked, e.g. extracted/conversations-000/conversations.json
links.json         the temporary download URLs (they expire after about 2 hours)
resolve-links.js   the snippet from step 4
```

The folder name comes from the manifest's creation time, so the same export always goes to the same folder. Rerunning the script is safe. It skips zips that are already downloaded and valid, and folders that are already unpacked.

## Why a browser snippet is needed

- Opening an export link calls `POST /api/organizations/<org>/export_signed_url/<token>?include_files=true`, which returns a signed Google Cloud Storage URL.
- That call needs your claude.ai login and is behind Cloudflare, which blocks it from outside a browser. The snippet makes the calls from your signed-in tab.
- A claude.ai page can't read the storage files, and it can't send data to a program on your computer. So the snippet moves the tab to the script's local page, which can.
- The signed storage URLs need no login, so the script downloads them with plain HTTP right away.

## If something goes wrong

- If the script wasn't running when the snippet finished, the results are still in the claude.ai tab. Run `copy(sessionStorage.claudeExportLinks)` in its console, save the clipboard to a file, and rerun the script with `--links FILE`.
- `export_link_used` or `export_consumed` means that link was used. If its zip wasn't downloaded, request a new export.
- Other link errors, such as a network error or HTTP 429, are retried. Rerun the script and run the new snippet. It only asks for those links.
- HTTP 403 on a download means the signed URL expired. Its link was already used, so request a new export.

## Options

- `python3 claude_export_download.py path/to/manifest.json` uses a specific manifest.
- `--links FILE` loads results saved from the browser tab first.
- `--out DIR` writes somewhere else.
- `--no-extract` keeps the zips only.
- `--no-clipboard` doesn't copy the snippet to the clipboard.
- `--timeout MINUTES` sets how long to wait for the snippet (default 30).

## Testing changes without using up links

Run the script with an old manifest whose links are all used, with `--out` pointed at a scratch folder. Run the snippet. Every file should come back as `export_consumed`, and the script should print `Received links from the browser.` and exit 1. That tests the browser-to-script handoff without touching a live export.

To test the script without a browser, copy a finished export's `manifest.json` and `zips/` to a scratch folder, delete some zips and `links.json`, and run the script with `--out` on that folder. Then POST a links payload (the same JSON the snippet builds) to the receive URL inside the new `resolve-links.js`.

## Claude Code usage counter

`claude_code_usage.py` is a second, separate tool. It reads the JSONL transcripts that Claude Code writes under `~/.claude/projects` and totals token use for a date range. It makes no model calls.

```bash
python3 claude_code_usage.py --since 2026-12-14 --until 2026-12-20
```

It writes CSV tables by day, project, model, effort, agent type, session and subagent, with cache reads and cache writes kept separate, plus a `summary.md`. Output goes to `out/`, which is gitignored. Pass `--root` more than once to add a mirror folder; a call that appears in two folders counts once. `--prompts` also writes each session's title and first prompts, for tagging sessions by task.

The cost-equivalent column weights tokens by API list prices so models can be compared. It is not what a Claude plan charges. The price table is at the top of the script.

The script stops with exit code 2 if a transcript record doesn't look as expected, so a format change shows up as an error rather than an undercount. `--lenient` reports the problems and goes on. It was tested on Claude Code transcripts from December 2026, on macOS.

The outputs contain your folder paths, and with `--prompts` your prompts. Keep them private.

## License

MIT. See [LICENSE](LICENSE).
