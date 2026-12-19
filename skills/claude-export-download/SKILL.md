---
name: claude-export-download
description: Download a Claude account data export from its emailed link with claude_export_download.py, in the Claude desktop app's browser pane. Use when the user says download my export or gives a claude.ai/export/... link.
---

# Download a Claude account export

The user gives you an export link like `https://claude.ai/export/<org-uuid>/download/<token>` and asks you to download it. Run `claude_export_download.py` from this repo for them. They should only have to sign in.

## Where this works

- It needs the Claude desktop app's built-in browser pane (its tools are named `Claude_Browser__*`), plus a shell on the same computer where the pane runs.
- The Claude in Chrome extension can't open claude.ai. A cloud session with no browser pane can't do the browser step either. If you have no pane, tell the user and give them the manual steps in README.md.
- Find the script beside this skill's repo root (`../../claude_export_download.py` from this file). If the repo isn't on the computer, clone it first.

## Facts that cost a full session to learn (verified December 2026)

- Every export link works once. That includes the emailed link and each link inside the manifest. A second try returns `export_link_used`, and the file behind it is lost unless already downloaded. Never open, fetch or "test" a link you are not about to download.
- Opening the emailed link in a browser uses it up and downloads the manifest. In the app's browser pane, that download needs a save dialog the user must answer.
- A link becomes a signed Google Cloud Storage URL through `POST https://claude.ai/api/organizations/<org>/export_signed_url/<token>?include_files=true`, called with the user's claude.ai cookies. The response is `{"signed_url": ...}`.
- Don't call that API from the terminal. Cloudflare challenges it, and Claude Code's safety classifier blocked the attempt. It only works from a signed-in claude.ai page.
- Signed storage URLs need no login and last about 2 hours. Fetch them with curl or Python, never by navigating the pane.
- A claude.ai page can't read storage files (CORS). It also can't `fetch` http://127.0.0.1 (Chrome's local network access block), and the clipboard API fails in the pane because the page has no focus. The script works around all of this. The snippet moves the tab to a page the script serves on 127.0.0.1, with the links after `#`.
- The manifest is JSON: `created_at`, `total_files`, and `data_files`, a list of `{batch_index, category, part, filename, export_url}`. Observed categories: light_metadata, projects, memories, personal_finance, feedback, frames, artifact_data, claude_code_cloud, conversations. Each file is a zip.

## Steps

1. Get the manifest. The easiest way is to ask the user to open the emailed link in their own browser, which saves `manifest-*.json` to `~/Downloads`. To do it yourself instead:
   1. Open `https://claude.ai/` in the browser pane and ask the user to sign in there if needed.
   2. With the pane's JavaScript tool, POST to the `export_signed_url` endpoint for the emailed link's org and token. Don't navigate to the link.
   3. Download the returned `signed_url` with curl into a new, empty folder.
2. Start the script in the background so it can wait for the browser:
   ```bash
   python3 -I claude_export_download.py <manifest path> --no-clipboard
   ```
   With no path it uses the newest `manifest-*.json` in `~/Downloads`. Output goes to `~/Downloads/claude-export-<YYYYMMDD-HHMMSS>/`.
3. Read `resolve-links.js` from the output folder. The script prints its path. Check that it only calls `/api/organizations/.../export_signed_url/...` and then moves the tab to the `http://127.0.0.1:<port>/` URL the script printed.
4. Make sure the pane tab is on a `https://claude.ai` page with the user signed in.
5. Run the file's contents with the pane's JavaScript tool in that tab, exactly once. Its return value is only a count, such as `9 of 9 links resolved`. The tab then moves to a local page that says "Sent to the script."
6. Wait for the background script to finish. It downloads each zip, checks it, and unpacks it into `extracted/<name>/`.
7. Tell the user the output folder, how many files arrived, and any that failed.

## If something goes wrong

- If the script stopped before the handoff, the results are still in the claude.ai tab's `sessionStorage.claudeExportLinks`. Read that value with the JavaScript tool, save it to a file, and rerun the script with `--links <that file>`. The script never asks again for a link that has a signed URL or a used-up error.
- `export_consumed` or `export_link_used` means the link was used. If its file wasn't downloaded, the user needs a new export.
- Any other link error, such as a network error or HTTP 429, is retried. A rerun writes a new `resolve-links.js` with only those links. Run it once, as in step 5.
- An HTTP 403 on download means the signed URL expired. Its link was already used, so the user needs a new export.
- Rerunning is safe. Valid zips are skipped.

## Privacy

The export holds the user's own data, possibly including sensitive categories such as personal_finance. Don't open, summarize or copy any extracted file unless the user asks. Report only file names, counts and sizes.

When you change the script's steps, update README.md too.
