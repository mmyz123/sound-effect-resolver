#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Parallel batch resolution with deterministic output order.

Spawns worker processes for many intents. Write-back is disabled in workers
(the shared index would race); the parent emits one manifest instead. Results
are always ordered by the original query list, regardless of completion order.

  python scripts/parallel_batch.py queries.txt --out ./pack --workers 4
  python scripts/parallel_batch.py "ui click" "error buzz" --out ./pack
"""

import argparse
import csv
import json
import multiprocessing as mp
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

_WORKER = None


def _init(library, commercial, duration, use_bank, provider, realistic):
    global _WORKER
    import resolve as R
    _WORKER = (R, library, commercial, duration, use_bank, provider, realistic)


def _run(item):
    idx, query = item
    R, library, commercial, duration, use_bank, provider, realistic = _WORKER
    try:
        res = R.resolve(query, library, commercial=bool(commercial),
                        duration=float(duration), output=None,
                        provider=provider, no_write_back=True,
                        semantic=False, rebuild_embeddings=False,
                        use_bank=bool(use_bank), realistic=bool(realistic),
                        use_feedback=False)
        return {"index": idx, "query": query, "ok": bool(res.get("path")),
                "source": res.get("source"), "path": res.get("path"),
                "license": res.get("license"), "error": None}
    except Exception as e:  # noqa: BLE001
        return {"index": idx, "query": query, "ok": False, "error": str(e)}


def read_queries(items):
    out = []
    for item in items:
        if os.path.isfile(item):
            with open(item, encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line and not line.startswith("#"):
                        out.append(line)
        else:
            out.append(item)
    return out


def batch(queries, out_dir, library, workers=4, commercial=False,
          duration=5.0, use_bank=True, provider="auto", realistic=False):
    os.makedirs(out_dir, exist_ok=True)
    tasks = list(enumerate(queries))
    workers = max(1, min(workers, len(tasks) or 1))
    if workers == 1:
        _init(library, commercial, duration, use_bank, provider, realistic)
        rows = [_run(t) for t in tasks]
    else:
        with mp.Pool(workers, initializer=_init,
                     initargs=(library, commercial, duration, use_bank,
                               provider, realistic)) as pool:
            rows = pool.map(_run, tasks)
    rows.sort(key=lambda r: r["index"])
    audio_dir = os.path.join(out_dir, "audio")
    os.makedirs(audio_dir, exist_ok=True)
    copied = []
    for row in rows:
        if row.get("ok") and row.get("path") and os.path.isfile(row["path"]):
            ext = os.path.splitext(row["path"])[1] or ".wav"
            name = "cue_%03d_%s%s" % (row["index"],
                                      "".join(c if c.isalnum() else "_"
                                              for c in row["query"])[:30], ext)
            dst = os.path.join(audio_dir, name)
            shutil.copyfile(row["path"], dst)
            row["delivered"] = dst
            copied.append(dst)
        else:
            row["delivered"] = None
    manifest = os.path.join(out_dir, "manifest.csv")
    with open(manifest, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["index", "query", "ok", "source",
                                          "license", "delivered", "error"])
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k) for k in w.fieldnames})
    report = {"queries": len(queries), "workers": workers,
              "ok": sum(1 for r in rows if r["ok"]),
              "failed": sum(1 for r in rows if not r["ok"]),
              "out_dir": os.path.abspath(out_dir),
              "manifest": manifest, "rows": rows}
    with open(os.path.join(out_dir, "batch_report.json"), "w",
              encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    return report


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("queries", nargs="+")
    ap.add_argument("--out", required=True)
    ap.add_argument("--library")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--commercial", action="store_true")
    ap.add_argument("--duration", type=float, default=5.0)
    ap.add_argument("--no-bank", action="store_true")
    ap.add_argument("--provider", default="auto")
    ap.add_argument("--realistic", action="store_true")
    a = ap.parse_args(argv)
    import resolve as R
    lib = a.library or R.DEFAULT_LIBRARY
    qs = read_queries(a.queries)
    rep = batch(qs, a.out, lib, a.workers, a.commercial, a.duration,
                not a.no_bank, a.provider, a.realistic)
    print(json.dumps({k: rep[k] for k in
                      ("queries", "workers", "ok", "failed", "out_dir", "manifest")},
                     ensure_ascii=False, indent=2))
    return 0 if rep["failed"] == 0 else 2


if __name__ == "__main__":
    sys.exit(main())
