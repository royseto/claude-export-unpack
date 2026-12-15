# Brief for Claude: running a Claude account export download

The user hands you an export link like
`https://claude.ai/export/<org-uuid>/download/<token>` and asks you to download it.
Run `claude_export_download.py` for them. They should only have to sign in.

## Facts that cost a full session to learn (verified December 2026)

- Every claude.ai export link works once. That includes the emailed link and each link inside the manifest. A second try returns `export_link_used`, and the file behind it is lost unless already downloaded. Never open, fetch or "test" a link you are not about to download.
- Opening the emailed link in a browser uses it up and triggers a file download of the manifest. In the app's browser pane, that download needs a save dialog the user must answer.
- A link becomes a signed Google Cloud Storage URL through `POST https://claude.ai/api/organizations/<org>/export_signed_url/<token>?include_files=true`, called with the user's claude.ai cookies. The response is `{"signed_url": ...}`.
- Do not call that API from the terminal. Cloudflare challenges it, and Claude Code's safety classifier blocked the attempt. It only works from a signed-in claude.ai page.
- Signed storage URLs need no login and last about 2 hours. Fetch them with curl or Python, never by navigating the pane.
- A claude.ai page cannot read storage files (CORS). It also cannot `fetch` http://127.0.0.1 (Chrome's local network access block), and the clipboard API fails in the pane because the page has no focus. The script gets around all of this. The snippet moves the tab to a page the script serves on 127.0.0.1, with the links after `#`.
- The Claude in Chrome extension cannot open claude.ai. Use the app's built-in browser pane (`mcp__Claude_Browser__*`).
- The manifest is JSON: `created_at`, `total_files`, and `data_files`, a list of `{batch_index, category, part, filename, export_url}`. Observed categories: light_metadata, projects, memories, personal_finance, feedback, frames, artifact_data, claude_code_cloud, conversations. Each file is a zip.

## Steps

1. Get the manifest. The easiest way is to ask the user to open the emailed link in their own browser, which saves `manifest-*.json` to `~/Downloads`. To do it yourself instead:
   1. Open `https://claude.ai/` in the browser pane and ask the user to sign in there if needed.
   2. With `javascript_tool`, POST to the `export_signed_url` endpoint for the emailed link's org and token. Do not navigate to the link.
   3. Download the returned `signed_url` with curl into a new folder in the scratchpad.
2. Start the script in the background so it can wait for the browser:
   ```bash
   python3 -I claude_export_download.py <manifest path> --no-clipboard
   ```
   With no path it uses the newest `manifest-*.json` in `~/Downloads`. Output goes to `~/Downloads/claude-export-<YYYYMMDD-HHMMSS>/`.
3. Read `resolve-links.js` from the output folder. The script prints its path.
4. Make sure the pane tab is on a `https://claude.ai` page with the user signed in.
5. Run the file's contents with `javascript_tool` in that tab, exactly once. Its return value is only a count, such as `9 of 9 links resolved`. The tab then moves to a local page that says "Sent to the script."
6. Wait for the background script to finish. It downloads each zip, checks it, and unpacks it into `extracted/<name>/`.
7. Tell the user the output folder, how many files arrived, and any that failed.

## If something goes wrong

- If the script stopped before the handoff, the results are still in the claude.ai tab's `sessionStorage.claudeExportLinks`. Read that value with `javascript_tool`, save it to a file in the scratchpad, and rerun the script with `--links <that file>`. The script never asks again for a link that has a signed URL or a used-up error.
- `export_consumed` or `export_link_used` means the link was used. If its file was not downloaded, the user needs a new export.
- Any other link error, such as a network error or HTTP 429, is retried. A rerun writes a new `resolve-links.js` with only those links. Run it once, as in step 5.
- An HTTP 403 on download means the signed URL expired. If its link was already used, the user needs a new export.
- Rerunning is safe. Valid zips are skipped.

## Testing changes without using up links

Run the script with an old manifest whose links are all used, with `--out` pointed at a scratch folder. Run the snippet. Every file should come back as `export_consumed`, and the script should report `Received links from the browser.` and exit 1. That tests the browser-to-script handoff without touching a live export.

To test the script without a browser, copy a finished export's `manifest.json` and `zips/` to a scratch folder, delete some zips and `links.json`, and run the script with `--out` on that folder. Then POST a links payload (the same JSON the snippet builds) to the receive URL inside the new `resolve-links.js`.

The README is for people running the script themselves. Keep both files in step when the steps change.
