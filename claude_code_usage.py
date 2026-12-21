#!/usr/bin/env python3
"""Count Claude Code token usage from local transcripts. No model calls.

Reads the JSONL transcripts Claude Code writes under ~/.claude/projects (and
any mirror folders you pass with --root), keeps the assistant records in a date
range, and writes stable CSV tables plus a short Markdown summary.

    python3 claude_code_usage.py                      # last 7 days
    python3 claude_code_usage.py --since 2026-12-14 --until 2026-12-20
    python3 claude_code_usage.py --prompts            # also first prompts per session

Output goes to ./out/<YYYYMMDD>-cc-usage/ unless --out is given. The out/
folder is gitignored. Outputs hold project paths and, with --prompts, your
prompts, so treat them as private.

The script fails loudly (exit 2) when a transcript record does not look the way
it expects, so a format change shows up as an error instead of a quiet
undercount. Use --lenient to report those problems and go on.
"""
import argparse
import collections
import csv
import datetime as dt
import glob
import json
import os
import re
import sys

# USD per million tokens, from https://platform.claude.com/docs/en/about-claude/pricing
# (checked Dec 20, 2026). Columns: input, 5m cache write, 1h cache write,
# cache read, output. Used only as a weight to compare usage across models.
# Claude plan limits are not published in these units.
PRICES = {
    "claude-fable-5-2": (8, 10, 16, 0.20, 40),
    "claude-opus-5-5": (4, 5, 8, 0.20, 20),
    "claude-opus-5": (5, 6.25, 10, 0.50, 25),
    "claude-opus-4-8": (5, 6.25, 10, 0.50, 25),
    "claude-sonnet-5-5": (2, 2.5, 4, 0.10, 10),
    "claude-sonnet-5": (2, 2.5, 4, 0.20, 10),
    "claude-haiku-5-5": (0.10, 0.125, 0.20, 0.01, 0.50),
    "claude-haiku-5-5@long": (0.50, 0.625, 1, 0.05, 2.50),  # prompt over 100k tokens
    "claude-haiku-4-5": (1, 1.25, 2, 0.10, 5),
}
SKIP_MODELS = {"<synthetic>"}  # local placeholders with zero usage

USAGE_KEYS = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens")

CALL_FIELDS = [
    "timestamp", "day", "project", "session", "agent", "agent_type", "model",
    "requested_model", "effort", "entrypoint", "input", "cache_write_5m",
    "cache_write_1h", "cache_read", "output", "thinking", "context", "web_searches",
    "cost_equiv_usd",
]
SUM_FIELDS = ["calls", "input", "cache_write_5m", "cache_write_1h", "cache_read", "output",
              "thinking", "cost_equiv_usd"]


class FormatError(Exception):
    pass


def base_model(model):
    return re.sub(r"\[.*\]$", "", model or "")


def price_key(model, context):
    m = base_model(model)
    if m == "claude-haiku-5-5" and context > 100_000:
        return "claude-haiku-5-5@long"
    return m


def cost(model, row):
    p = PRICES.get(price_key(model, row["context"]))
    if p is None:
        return None
    return (row["input"] * p[0] + row["cache_write_5m"] * p[1] + row["cache_write_1h"] * p[2]
            + row["cache_read"] * p[3] + row["output"] * p[4]) / 1e6


def project_label(cwd, folder):
    if not cwd:
        return "(no cwd) " + folder
    home = os.path.expanduser("~")
    if re.search(r"/(T|tmp)/tmp[^/]*$", cwd) or cwd.startswith("/private/var/folders/"):
        return "(temp dir)"
    if "/scratchpad" in cwd or "/scratch-workspaces/" in cwd:
        return "(scratch)"
    cwd = re.sub(r"/\.claude/worktrees/[^/]+.*$", "", cwd)
    if cwd.startswith(home):
        cwd = "~" + cwd[len(home):]
    return cwd


def file_identity(path):
    """Return (session_id, agent_id) from a transcript path."""
    parts = path.split(os.sep)
    name = os.path.splitext(parts[-1])[0]
    if len(parts) >= 3 and parts[-2] == "subagents":
        return parts[-3], name.removeprefix("agent-")
    return name, ""


def agent_type(path):
    meta = os.path.splitext(path)[0] + ".meta.json"
    if os.path.exists(meta):
        try:
            with open(meta) as f:
                return json.load(f).get("agentType", "")
        except (OSError, ValueError):
            return "(bad meta)"
    return ""


def text_of(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        out = []
        for b in content:
            if isinstance(b, dict) and b.get("type") == "text":
                out.append(b.get("text", ""))
            elif isinstance(b, dict) and b.get("type") == "tool_result":
                return ""  # tool results are not prompts
        return "\n".join(out)
    return ""


def parse_file(path, start, end, problems, want_prompts):
    """Yield call rows; also return session info (title, prompts)."""
    session, agent = file_identity(path)
    a_type = agent_type(path) if agent else ""
    folder = path.split(os.sep)[-4 if agent else -2]
    rows = {}
    info = {"title": "", "prompts": [], "cwd": ""}
    with open(path, errors="replace") as f:
        lines = f.readlines()
    for n, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            d = json.loads(line)
        except ValueError:
            if n == len(lines):
                continue  # last line may be mid-write
            problems.append(f"{path}:{n}: not JSON")
            continue
        if not isinstance(d, dict) or "type" not in d:
            problems.append(f"{path}:{n}: record without type")
            continue
        t = d["type"]
        if d.get("cwd") and not info["cwd"]:
            info["cwd"] = d["cwd"]
        if t == "custom-title":
            info["title"] = d.get("customTitle") or info["title"]
        if t == "user" and want_prompts and not agent and len(info["prompts"]) < 3 and not d.get("isMeta"):
            txt = text_of((d.get("message") or {}).get("content")).strip()
            if txt:
                info["prompts"].append(txt[:600])
        if t != "assistant":
            continue
        m = d.get("message")
        if not isinstance(m, dict) or "model" not in m:
            problems.append(f"{path}:{n}: assistant record without message.model")
            continue
        if m["model"] in SKIP_MODELS:
            continue
        u = m.get("usage")
        if not isinstance(u, dict) or any(k not in u for k in USAGE_KEYS):
            problems.append(f"{path}:{n}: assistant record without the usual usage keys")
            continue
        ts = d.get("timestamp")
        if not ts:
            problems.append(f"{path}:{n}: assistant record without timestamp")
            continue
        when = dt.datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone()
        if not (start <= when.date() <= end):
            continue
        key = m.get("id") or d.get("requestId")
        if not key:
            problems.append(f"{path}:{n}: assistant record without message.id or requestId")
            continue
        cc = u.get("cache_creation") or {}
        cw = u["cache_creation_input_tokens"] or 0
        cw1h = cc.get("ephemeral_1h_input_tokens", 0) or 0
        cw5m = cc.get("ephemeral_5m_input_tokens", cw - cw1h) or 0
        row = {
            "timestamp": when.isoformat(timespec="seconds"),
            "day": when.date().isoformat(),
            "project": project_label(d.get("cwd"), folder),
            "session": session,
            "agent": agent or "(main)",
            "agent_type": a_type,
            "model": base_model(m["model"]),
            "requested_model": d.get("requestedModel", ""),
            "effort": d.get("effort", ""),
            "entrypoint": d.get("entrypoint", ""),
            "input": u["input_tokens"] or 0,
            "cache_write_5m": cw5m,
            "cache_write_1h": cw1h,
            "cache_read": u["cache_read_input_tokens"] or 0,
            "output": u["output_tokens"] or 0,
            "thinking": (u.get("output_tokens_details") or {}).get("thinking_tokens", 0) or 0,
            "web_searches": (u.get("server_tool_use") or {}).get("web_search_requests", 0) or 0,
        }
        row["context"] = row["input"] + cw + row["cache_read"]
        rows[key] = row  # streamed records repeat; the last one has final usage
    return rows, (session, info)


def summarize(calls, keys):
    groups = collections.OrderedDict()
    for c in calls:
        k = tuple(c[x] for x in keys)
        g = groups.setdefault(k, dict({x: 0 for x in SUM_FIELDS}, max_context=0))
        g["calls"] += 1
        for x in SUM_FIELDS[1:]:
            g[x] += c[x] or 0
        g["max_context"] = max(g["max_context"], c["context"])
    out = []
    for k, g in groups.items():
        r = dict(zip(keys, k))
        r.update(g)
        r["cost_equiv_usd"] = round(r["cost_equiv_usd"], 2)
        out.append(r)
    out.sort(key=lambda r: -r["cost_equiv_usd"])
    return out


def write_csv(path, rows, fields):
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def main():
    today = dt.date.today()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--since", type=dt.date.fromisoformat, default=today - dt.timedelta(days=6),
                    help="first local day, YYYY-MM-DD (default: 6 days ago)")
    ap.add_argument("--until", type=dt.date.fromisoformat, default=today,
                    help="last local day, YYYY-MM-DD (default: today)")
    ap.add_argument("--root", action="append",
                    help="transcript folder; repeatable (default: ~/.claude/projects)")
    ap.add_argument("--out", help="output folder (default: out/<YYYYMMDD>-cc-usage)")
    ap.add_argument("--prompts", action="store_true",
                    help="also write sessions_prompts.jsonl with titles and first prompts")
    ap.add_argument("--lenient", action="store_true", help="report format problems but do not fail")
    a = ap.parse_args()

    roots = [os.path.expanduser(r) for r in (a.root or ["~/.claude/projects"])]
    out = a.out or os.path.join(os.path.dirname(os.path.abspath(__file__)), "out",
                                today.strftime("%Y%m%d") + "-cc-usage")
    cutoff = dt.datetime.combine(a.since, dt.time()).timestamp() - 86400

    problems, calls_by_key, sessions = [], {}, {}
    files = 0
    for root in roots:
        if not os.path.isdir(root):
            sys.exit(f"error: no such folder {root}")
        for path in glob.glob(os.path.join(root, "**", "*.jsonl"), recursive=True):
            if os.path.getmtime(path) < cutoff:
                continue  # not written since before the range
            files += 1
            rows, (sid, info) = parse_file(path, a.since, a.until, problems, a.prompts)
            calls_by_key.update(rows)  # same message id from a mirror counts once
            s = sessions.setdefault(sid, {"title": "", "prompts": [], "cwd": ""})
            for k in s:
                s[k] = s[k] or info[k]

    if problems:
        print(f"{len(problems)} format problem(s):", file=sys.stderr)
        for p in problems[:20]:
            print("  " + p, file=sys.stderr)
        if not a.lenient:
            sys.exit(2)
    calls = sorted(calls_by_key.values(), key=lambda r: r["timestamp"])
    if not calls:
        sys.exit(f"error: no assistant records between {a.since} and {a.until} in {files} file(s); "
                 "check --root, the dates, or a transcript format change")

    unpriced = collections.Counter()
    for c in calls:
        c["cost_equiv_usd"] = cost(c["model"], c)
        if c["cost_equiv_usd"] is None:
            unpriced[c["model"]] += 1
            c["cost_equiv_usd"] = 0.0
    os.makedirs(out, exist_ok=True)
    write_csv(os.path.join(out, "calls.csv"), calls, CALL_FIELDS)
    tables = {
        "by_day": ["day"],
        "by_project": ["project"],
        "by_model": ["model"],
        "by_effort": ["model", "effort"],
        "by_entrypoint": ["entrypoint"],
        "by_agent_type": ["agent_type", "model"],
        "by_session": ["session", "project"],
        "by_subagent": ["session", "agent", "agent_type", "model"],
    }
    results = {}
    for name, keys in tables.items():
        rows = summarize(calls, keys)
        if name == "by_session":
            for r in rows:
                r["title"] = sessions.get(r["session"], {}).get("title", "")
        if name == "by_subagent":
            rows = [r for r in rows if r["agent"] != "(main)"]
        extra = ["title"] if name == "by_session" else []
        write_csv(os.path.join(out, name + ".csv"), rows, keys + extra + SUM_FIELDS + ["max_context"])
        results[name] = rows
    if a.prompts:
        with open(os.path.join(out, "sessions_prompts.jsonl"), "w") as f:
            for r in results["by_session"]:
                s = sessions.get(r["session"], {})
                f.write(json.dumps({"session": r["session"], "project": r["project"],
                                    "cost_equiv_usd": r["cost_equiv_usd"], "calls": r["calls"],
                                    "title": s.get("title", ""), "prompts": s.get("prompts", [])}) + "\n")

    total = sum(c["cost_equiv_usd"] for c in calls)
    lines = [f"# Claude Code usage, {a.since} to {a.until}", "",
             f"{len(calls)} API calls from {files} transcript file(s). Cost-equivalent uses API list "
             f"prices as a weight; it is not what you paid. Total: ${total:,.2f}.", ""]
    if unpriced:
        lines += ["Models with no price (counted as $0): " +
                  ", ".join(f"{m} ({n})" for m, n in unpriced.items()), ""]
    for name, keys in [("by_model", ["model"]), ("by_effort", ["model", "effort"]),
                       ("by_project", ["project"]), ("by_agent_type", ["agent_type", "model"]),
                       ("by_day", ["day"])]:
        lines += [f"## {name.replace('_', ' ')}", "",
                  "| " + " | ".join(keys) + " | calls | cache read | cache write | output | cost-eq $ | share |",
                  "|" + "---|" * (len(keys) + 6)]
        for r in results[name][:15]:
            share = r["cost_equiv_usd"] / total * 100 if total else 0
            lines.append("| " + " | ".join(str(r[k]) or "-" for k in keys) +
                         f" | {r['calls']:,} | {r['cache_read']:,} | {r['cache_write_5m'] + r['cache_write_1h']:,}"
                         f" | {r['output']:,} | {r['cost_equiv_usd']:,.2f} | {share:.0f}% |")
        lines.append("")
    with open(os.path.join(out, "summary.md"), "w") as f:
        f.write("\n".join(lines))
    print(f"{len(calls)} calls, cost-equivalent ${total:,.2f}. Wrote {out}")


if __name__ == "__main__":
    main()
