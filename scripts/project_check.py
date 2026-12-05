#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Offline consistency audit for the sound-effect-resolver repository.

Checks the things that silently drift when tools are added: script syntax,
MCP registry completeness, CLI route targets, SKILL.md tool enumeration,
regression baseline constant, section numbering, .skill package contents and
the installed user-level copy. No network, no third-party dependencies.
"""

import argparse
import ast
import hashlib
import json
import re
import shutil
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PACKAGE = ROOT / "sound-effect-resolver.skill"
USER_COPY = Path.home() / ".workbuddy" / "skills" / "sound-effect-resolver"

_ONES = ("zero", "one", "two", "three", "four", "five", "six", "seven",
         "eight", "nine", "ten", "eleven", "twelve", "thirteen", "fourteen",
         "fifteen", "sixteen", "seventeen", "eighteen", "nineteen")
_TENS = ("", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy",
         "eighty", "ninety")


def number_to_words(n):
    """Small English number writer used for the SKILL.md tool count."""
    if not 0 <= n < 1000:
        return str(n)
    if n < 20:
        return _ONES[n]
    if n < 100:
        return _TENS[n // 10] + ("-" + _ONES[n % 10] if n % 10 else "")
    head = _ONES[n // 100] + " hundred"
    tail = n % 100
    if not tail:
        return head
    return head + " and " + number_to_words(tail)


def _ignored(rel):
    parts = rel.parts
    if "__pycache__" in parts or rel.name.endswith(".pyc"):
        return True
    if rel.name == PACKAGE.name:
        return True
    if any(p.startswith(".") and p != ".gitkeep" for p in parts):
        return True
    return False


def _rel_files(base):
    out = {}
    for path in sorted(base.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(base)
        if _ignored(rel):
            continue
        out[str(rel).replace("\\", "/")] = path
    return out


def _md5(path):
    h = hashlib.md5()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _result(name, ok, detail=""):
    return {"name": name, "ok": bool(ok), "detail": str(detail)}


def check_runtime(root=ROOT):
    """Preflight the interpreter the audit itself is running under."""
    problems = []
    try:
        import numpy as np
        version = np.__version__
    except Exception as exc:  # pragma: no cover - environment dependent
        version = "missing"
        problems.append("numpy unavailable: %s" % exc)
    ffmpeg = shutil.which("ffmpeg")
    detail = "python %s, numpy %s, ffmpeg %s" % (
        sys.version.split()[0], version, ffmpeg or "optional/missing")
    return _result("runtime", not problems,
                   detail if not problems else "; ".join(problems) + " | " + detail)


def check_syntax(root=ROOT):
    errors = []
    files = sorted((root / "scripts").glob("*.py"))
    for path in files:
        try:
            ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        except SyntaxError as exc:
            errors.append("%s:%s %s" % (path.name, exc.lineno, exc.msg))
    return _result("python syntax", not errors,
                   "%d scripts ok" % len(files) if not errors else "; ".join(errors))


def check_unused_imports(root=ROOT):
    """AST-based sweep; opt out with `# noqa` or the explicit allowlist."""
    intentional = {"validate_seds.py"}  # jsonschema import doubles as a probe
    problems = []
    scanned = 0
    for path in sorted((root / "scripts").glob("*.py")):
        if path.name in intentional:
            continue
        source = path.read_text(encoding="utf-8")
        lines = source.splitlines()
        tree = ast.parse(source, filename=str(path))
        scanned += 1
        imports = {}
        for node in ast.walk(tree):
            aliases = []
            if isinstance(node, ast.Import):
                aliases = node.names
            elif isinstance(node, ast.ImportFrom):
                aliases = [a for a in node.names if a.name != "*"]
            for alias in aliases:
                name = alias.asname or alias.name.split(".")[0]
                imports[name] = node.lineno
        used = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
        for name, lineno in sorted(imports.items(), key=lambda item: item[1]):
            if name in used or name == "annotations":
                continue
            if "noqa" in lines[lineno - 1].lower():
                continue
            problems.append("%s:%d %s" % (path.name, lineno, name))
    return _result("unused imports", not problems,
                   "%d scripts clean" % scanned if not problems
                   else "; ".join(problems[:10]))


def check_missing_imports(root=ROOT):
    """Catch module names used as `mod.attr` / `mod(...)` but never imported.

    Only a curated set of module names is watched, so local variables named
    `csv` or `wave` do not create false positives.
    """
    watched = {"json", "math", "os", "re", "shutil", "subprocess", "sys",
               "wave", "struct", "time", "csv", "hashlib", "argparse",
               "tempfile", "random", "statistics", "datetime", "contextlib",
               "io", "base64", "cmath", "urllib", "uuid", "numpy", "np",
               "zipfile", "ast", "pathlib"}
    problems = []
    scanned = 0
    for path in sorted((root / "scripts").glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        scanned += 1
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imported.add(alias.asname or alias.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom):
                for alias in node.names:
                    imported.add(alias.asname or alias.name)
        used = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
                if node.value.id in watched:
                    used.add(node.value.id)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                if node.func.id in watched:
                    used.add(node.func.id)
        for name in sorted(used - imported):
            problems.append("%s: %s" % (path.name, name))
    return _result("missing imports", not problems,
                   "%d scripts ok" % scanned if not problems
                   else "; ".join(problems[:10]))


def check_registry(root=ROOT):
    sys.path.insert(0, str(root / "scripts"))
    import mcp_server as server

    problems = []
    tools = server.TOOLS
    for name, spec in tools.items():
        if not spec.get("description"):
            problems.append("missing description: " + name)
        schema = spec.get("inputSchema")
        if not isinstance(schema, dict) or schema.get("type") != "object":
            problems.append("bad inputSchema: " + name)
        if not callable(spec.get("handler")):
            problems.append("missing handler: " + name)
    listed = server.dispatch({"jsonrpc": "2.0", "id": 1,
                              "method": "tools/list", "params": {}})
    names = [t["name"] for t in listed.get("result", {}).get("tools", [])]
    if len(names) != len(set(names)):
        problems.append("duplicate names in tools/list")
    if set(names) != set(tools):
        problems.append("tools/list differs from TOOLS registry")
    return _result("mcp registry", not problems,
                   "%d tools" % len(tools) if not problems else "; ".join(problems))


def check_cli(root=ROOT):
    sys.path.insert(0, str(root / "scripts"))
    import sfx

    names = [name for name, _target in sfx.ROUTES]
    problems = []
    dupes = sorted({n for n in names if names.count(n) > 1})
    if dupes:
        problems.append("duplicate routes: " + ", ".join(dupes))
    missing = [name for name in names
               if not (root / "scripts" / (name + ".py")).is_file()]
    if missing:
        problems.append("route target missing: " + ", ".join(missing))
    return _result("cli router", not problems,
                   "%d routes" % len(names) if not problems else "; ".join(problems))


def check_docs(root=ROOT, tool_count=None):
    sys.path.insert(0, str(root / "scripts"))
    import mcp_server as server

    problems = []
    tools = set(server.TOOLS)
    if tool_count is None:
        tool_count = len(tools)
    skill = (root / "SKILL.md").read_text(encoding="utf-8")
    match = re.search(r"Expose ([A-Za-z and\-]+) tools \((.*?)\) over MCP",
                      skill, re.S)
    if not match:
        problems.append("SKILL.md MCP tool paragraph not found")
    else:
        words = match.group(1).strip()
        expected_words = number_to_words(tool_count)
        if words != expected_words:
            problems.append("SKILL.md says '%s', expected '%s'" %
                            (words, expected_words))
        documented = set(re.findall(r"`([a-z0-9_]+)`", match.group(2)))
        if documented != tools:
            extra = sorted(documented - tools)
            missing = sorted(tools - documented)
            if extra:
                problems.append("doc-only tools: " + ", ".join(extra))
            if missing:
                problems.append("undocumented tools: " + ", ".join(missing))
        if "exposing %s tools" % expected_words not in skill:
            problems.append("SKILL.md module-list wording out of date")
    sections = (root / "references" / "workflow-extensions.md").read_text(
        encoding="utf-8")
    nums = [int(n) for n in re.findall(r"^### (\d+)\.", sections, re.M)]
    if nums and sorted(set(nums)) != list(range(min(nums), max(nums) + 1)):
        problems.append("workflow-extensions section numbers not continuous")
    return _result("documentation", not problems,
                   "%d tools documented" % tool_count if not problems
                   else "; ".join(problems))


def check_baseline(root=ROOT, tool_count=None):
    sys.path.insert(0, str(root / "scripts"))
    import mcp_server as server

    if tool_count is None:
        tool_count = len(server.TOOLS)
    text = (root / "scripts" / "smoke_test.py").read_text(encoding="utf-8")
    problems = []
    match = re.search(r"^EXPECTED_MCP_TOOLS\s*=\s*(\d+)", text, re.M)
    if not match:
        problems.append("smoke_test.py has no EXPECTED_MCP_TOOLS constant")
    elif int(match.group(1)) != tool_count:
        problems.append("baseline %s != registry %d" %
                        (match.group(1), tool_count))
    bare = set(re.findall(r"len\(MCP\d*\.TOOLS\)\s*==\s*(\d+)", text))
    if bare - {str(tool_count)}:
        problems.append("hardcoded tool counts remain: " +
                        ", ".join(sorted(bare - {str(tool_count)})))
    return _result("regression baseline", not problems,
                   "baseline %d" % tool_count if not problems
                   else "; ".join(problems))


def check_package(root=ROOT):
    if not PACKAGE.exists():
        return _result("skill package", False, "package not found")
    with zipfile.ZipFile(PACKAGE) as archive:
        entries = set(archive.namelist())
    expected = set(_rel_files(root))
    problems = []
    missing = sorted(expected - entries)
    extra = sorted(entries - expected)
    if missing:
        problems.append("not packaged (%d): %s" %
                        (len(missing), ", ".join(missing[:5])))
    if extra:
        problems.append("stale entries (%d): %s" %
                        (len(extra), ", ".join(extra[:5])))
    bad = sorted(n for n in entries
                 if "__pycache__" in n or n.endswith(".pyc"))
    if bad:
        problems.append("cache files in package: " + ", ".join(bad[:5]))
    for required in ("SKILL.md", "scripts/mcp_server.py", "scripts/sfx.py",
                     "scripts/smoke_test.py", "scripts/project_check.py"):
        if required not in entries:
            problems.append("required entry missing: " + required)
    return _result("skill package", not problems,
                   "%d packaged files" % len(entries) if not problems
                   else "; ".join(problems))


def check_user_copy(root=ROOT, enabled=True):
    if not enabled:
        return _result("user-level copy", True, "skipped")
    if not USER_COPY.is_dir():
        return _result("user-level copy", False, "not installed")
    src_files = _rel_files(root)
    problems = []
    checked = 0
    for rel, path in sorted(src_files.items()):
        if not (rel.startswith(("scripts/", "references/", "designs/",
                                "library/")) or rel == "SKILL.md"):
            continue
        target = USER_COPY / rel
        checked += 1
        if not target.is_file() or _md5(path) != _md5(target):
            problems.append("out of sync: " + rel)
    return _result("user-level copy", not problems,
                   "%d files identical" % checked if not problems
                   else "; ".join(problems[:8]))


def run_all(root=ROOT, include_user_copy=True):
    root = Path(root)
    syntax = check_syntax(root)
    registry = check_registry(root)
    count = len(_load_tools(root)) if registry["ok"] else None
    checks = [
        check_runtime(root),
        syntax,
        check_unused_imports(root),
        check_missing_imports(root),
        registry,
        check_cli(root),
        check_docs(root, count),
        check_baseline(root, count),
        check_package(root),
        check_user_copy(root, include_user_copy),
    ]
    return {"ok": all(c["ok"] for c in checks), "checks": checks}


def _load_tools(root):
    sys.path.insert(0, str(Path(root) / "scripts"))
    import mcp_server as server
    return server.TOOLS


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(ROOT), help="project root")
    ap.add_argument("--no-copy", action="store_true",
                    help="skip user-level copy comparison")
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    args = ap.parse_args(argv)
    report = run_all(args.root, include_user_copy=not args.no_copy)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        for item in report["checks"]:
            print("[%s] %s: %s" % ("PASS" if item["ok"] else "FAIL",
                                   item["name"], item["detail"]))
        print("\n==== PROJECT CHECK: %s ====" %
              ("PASS" if report["ok"] else "FAIL"))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
