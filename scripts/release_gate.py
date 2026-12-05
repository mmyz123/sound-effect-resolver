"""One-command pre-delivery gate: integrity, licence, loudness, QA and diagnosis.

Standard CLI: release_gate.py PACKDIR --target youtube [--deep]
              [--manifest PATH] [--json-out report.json] [--ffmpeg ffmpeg]
Output: JSON on stdout. Verdict PASS / WARN / FAIL with explicit blockers.
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import package_sign as PS  # noqa: E402
import license_audit as LA  # noqa: E402
import platform_targets as PT  # noqa: E402
import pack_qa as PQ  # noqa: E402
import diagnose as DG  # noqa: E402


def gate(root, target="game", deep=False, manifest=None, ffmpeg="ffmpeg"):
    checks, blockers, warnings = [], [], []

    def add(name, status, detail):
        checks.append({"name": name, "status": status, "detail": detail})
        if status == "FAIL":
            blockers.append({"check": name, "detail": detail})
        elif status == "WARN":
            warnings.append({"check": name, "detail": detail})

    try:
        sign = PS.verify(root, manifest)
        add("integrity", "PASS" if sign["verdict"] == "INTACT" else "FAIL",
            {"verdict": sign["verdict"], "declared": sign["declared"],
             "missing": sign["missing"][:8], "extra": sign["extra"][:8],
             "changed": sign["changed"][:8]})
    except Exception as e:  # noqa: BLE001
        add("integrity", "FAIL", {"error": str(e)[:180]})

    try:
        lic = LA.audit_delivery(root)
        blocking = [i for i in lic["issues"] if i.get("level") == "blocking"]
        soft = [i for i in lic["issues"] if i.get("level") != "blocking"]
        add("license", "FAIL" if blocking else ("WARN" if soft else "PASS"),
            {"audio_files": lic["audio_files"], "by_status": lic["by_status"],
             "blocking": blocking[:8], "warnings": soft[:8]})
    except Exception as e:  # noqa: BLE001
        add("license", "FAIL", {"error": str(e)[:180]})

    try:
        plat = PT.audit(ffmpeg, [root], target)
        add("platform_loudness", "PASS" if plat["ok"] else "FAIL",
            {"target": plat["target"]["name"], "lufs": plat["target"]["lufs"],
             "files": plat["files"], "passed": plat["passed"],
             "failed": plat["failed"],
             "bad": [r["file"] for r in plat["rows"] if not r["ok"]][:8]})
    except Exception as e:  # noqa: BLE001
        add("platform_loudness", "FAIL", {"error": str(e)[:180]})

    try:
        qa = PQ.audit(PQ.collect([root]), ffmpeg)
        add("pack_qa", "PASS" if qa["ok"] else "FAIL",
            {"files": qa["files"], "issue_count": qa["issue_count"],
             "issues": qa["issues"][:8], "lufs_spread": qa["lufs_spread"]})
    except Exception as e:  # noqa: BLE001
        add("pack_qa", "FAIL", {"error": str(e)[:180]})

    if deep:
        bad = []
        warn = []
        try:
            for p in PQ.collect([root]):
                d = DG.diagnose(p, target_lufs=PT.plan(target)["lufs"],
                                ffmpeg=ffmpeg)
                if d.get("verdict") == "FAIL":
                    bad.append({"file": os.path.basename(p),
                                "findings": [f["code"] for f in d["findings"]]})
                elif d.get("verdict") == "WARN":
                    warn.append({"file": os.path.basename(p),
                                 "findings": [f["code"] for f in d["findings"]]})
            add("audible_faults", "FAIL" if bad else ("WARN" if warn else "PASS"),
                {"fail": bad[:8], "warn": warn[:8]})
        except Exception as e:  # noqa: BLE001
            add("audible_faults", "FAIL", {"error": str(e)[:180]})

    verdict = "FAIL" if blockers else ("WARN" if warnings else "PASS")
    return {"ok": verdict == "PASS", "verdict": verdict, "root": os.path.abspath(root),
            "target": target, "deep": deep, "checks": checks,
            "blockers": blockers, "warnings": warnings,
            "note": "gate uses objective checks; it is not an aesthetic judgement"}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("root")
    ap.add_argument("--target", default="game", choices=sorted(PT.TARGETS))
    ap.add_argument("--deep", action="store_true")
    ap.add_argument("--manifest")
    ap.add_argument("--json-out")
    ap.add_argument("--ffmpeg", default="ffmpeg")
    a = ap.parse_args(argv)
    rep = gate(a.root, a.target, a.deep, a.manifest, a.ffmpeg)
    if a.json_out:
        os.makedirs(os.path.dirname(os.path.abspath(a.json_out)) or ".",
                    exist_ok=True)
        with open(a.json_out, "w", encoding="utf-8") as fh:
            json.dump(rep, fh, ensure_ascii=False, indent=2, sort_keys=True)
        rep["json_out"] = os.path.abspath(a.json_out)
    print(json.dumps(rep, ensure_ascii=False))
    return 0 if rep["verdict"] != "FAIL" else 1


if __name__ == "__main__":
    raise SystemExit(main())
