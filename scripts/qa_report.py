#!/usr/bin/env python3
"""Turn a smoke-test log into a self-contained HTML/JSON QA report."""
import argparse
import datetime
import html
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
LINE = re.compile(r"^\s*\[(PASS|FAIL|SKIP)\]\s+(.+?)(?:\s+->\s+(.*))?$")
GROUP = re.compile(r"^([A-Z]+)")


def parse(text):
    rows = []
    for line in text.splitlines():
        m = LINE.match(line)
        if not m:
            continue
        status, name, detail = m.group(1), m.group(2).strip(), (m.group(3) or "").strip()
        g = GROUP.match(name)
        rows.append({"status": status, "name": name, "detail": detail,
                     "group": g.group(1) if g else "MISC"})
    passed = sum(1 for r in rows if r["status"] == "PASS")
    failed = [r for r in rows if r["status"] == "FAIL"]
    skipped = [r for r in rows if r["status"] == "SKIP"]
    groups = {}
    for r in rows:
        groups.setdefault(r["group"], []).append(r)
    return {"rows": rows, "groups": groups,
            "summary": {"total": len(rows), "passed": passed,
                        "failed": len(failed), "skipped": len(skipped),
                        "rate": round(passed / len(rows), 4) if rows else 0.0},
            "verdict": "FAIL" if failed else "PASS" if rows else "EMPTY"}


def html_report(rep, title="SFX QA report"):
    s = rep["summary"]
    stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    out = ["<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">",
           "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">",
           "<title>%s</title><style>" % html.escape(title),
           ":root{--ok:#137333;--bad:#c5221f;--skip:#b06000;--bd:#dadce0;--bg:#f8f9fa}",
           "*{box-sizing:border-box}body{margin:0;padding:28px;background:var(--bg);",
           "font:14px/1.5 -apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;color:#202124}",
           "main{max-width:960px;margin:auto;background:#fff;padding:28px 32px;border:1px solid var(--bd);border-radius:12px}",
           "h1{margin:0 0 4px;font-size:24px}.meta{color:#5f6368;margin-bottom:20px}",
           ".cards{display:flex;gap:12px;flex-wrap:wrap;margin-bottom:22px}",
           ".card{flex:1;min-width:120px;border:1px solid var(--bd);border-radius:8px;padding:12px 16px}",
           ".card b{display:block;font-size:22px}.card span{color:#5f6368;font-size:12px}",
           ".bar{height:8px;background:#e8eaed;border-radius:4px;overflow:hidden;margin-bottom:24px}",
           ".bar i{display:block;height:100%;background:var(--ok)}",
           "details{border:1px solid var(--bd);border-radius:8px;margin-bottom:10px;padding:10px 14px}",
           "summary{cursor:pointer;font-weight:600}",
           "table{width:100%;border-collapse:collapse;margin-top:10px}",
           "td{padding:5px 8px;border-top:1px solid #f1f3f4;vertical-align:top}",
           "td:first-child{width:70px;white-space:nowrap}",
           ".PASS{color:var(--ok);font-weight:600}.FAIL{color:var(--bad);font-weight:600}",
           ".SKIP{color:var(--skip);font-weight:600}.detail{color:#5f6368;font-size:12px}",
           "</style></head><body><main>",
           "<h1>%s</h1><div class=\"meta\">%s · %d checks</div>" % (
               html.escape(title), stamp, s["total"]),
           "<div class=\"cards\">",
           "<div class=\"card\"><b class=\"%s\">%s</b><span>verdict</span></div>" % (
               rep["verdict"], rep["verdict"]),
           "<div class=\"card\"><b>%d</b><span>passed</span></div>" % s["passed"],
           "<div class=\"card\"><b class=\"FAIL\">%d</b><span>failed</span></div>" % s["failed"],
           "<div class=\"card\"><b>%d</b><span>skipped</span></div>" % s["skipped"],
           "<div class=\"card\"><b>%.1f%%</b><span>pass rate</span></div>" % (100 * s["rate"]),
           "</div><div class=\"bar\"><i style=\"width:%.1f%%\"></i></div>" % (100 * s["rate"])]
    for group in sorted(rep["groups"]):
        rows = rep["groups"][group]
        gf = sum(1 for r in rows if r["status"] == "FAIL")
        out.append("<details%s><summary>%s — %d checks%s</summary><table>" % (
            " open" if gf else "", html.escape(group), len(rows),
            " · %d failed" % gf if gf else ""))
        for r in rows:
            out.append("<tr><td class=\"%s\">%s</td><td>%s%s</td></tr>" % (
                r["status"], r["status"], html.escape(r["name"]),
                "<div class=\"detail\">%s</div>" % html.escape(r["detail"]) if r["detail"] else ""))
        out.append("</table></details>")
    out.append("</main></body></html>")
    return "\n".join(out)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("log", nargs="?", help="smoke log path; omit to read stdin")
    ap.add_argument("--run", action="store_true", help="execute smoke_test.py and capture its log")
    ap.add_argument("--out", required=True, help="output .html path")
    ap.add_argument("--json-out")
    ap.add_argument("--title", default="SFX QA report")
    a = ap.parse_args(argv)
    if a.run:
        proc = subprocess.run([sys.executable, os.path.join(HERE, "smoke_test.py")],
                              capture_output=True, text=True)
        text = proc.stdout + "\n" + proc.stderr
    elif a.log:
        text = open(a.log, encoding="utf-8", errors="replace").read()
    else:
        text = sys.stdin.read()
    rep = parse(text)
    rep["source"] = "smoke_test.py" if a.run else (a.log or "stdin")
    with open(a.out, "w", encoding="utf-8") as f:
        f.write(html_report(rep, a.title))
    rep["html"] = os.path.abspath(a.out)
    rep["bytes"] = os.path.getsize(a.out)
    if a.json_out:
        with open(a.json_out, "w", encoding="utf-8") as f:
            json.dump(rep, f, ensure_ascii=False, indent=2)
    slim = {"ok": rep["verdict"] != "FAIL", "verdict": rep["verdict"],
            "summary": rep["summary"], "html": rep["html"], "bytes": rep["bytes"]}
    print(json.dumps(slim, ensure_ascii=False))
    return 0 if rep["verdict"] != "FAIL" else 2


if __name__ == "__main__":
    raise SystemExit(main())
