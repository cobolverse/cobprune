#!/usr/bin/env python3
"""Build the GitHub Pages site: python3 site/build.py [--out _site]

The page runs cobprune.py itself, in Pyodide. This fills in the examples so there is something
to see before that loads, and has cobprune check each rewrite with GnuCOBOL (needs cobc).
"""
import argparse
import json
import pathlib
import shutil
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(ROOT), str(HERE)]
import cobprune  # noqa: E402
import engine  # noqa: E402

PAGE = ["index.html", "kit.css", "theme.css", "kit.js", "app.js", "engine.py", "fonts"]
EXAMPLES = [("payroll.cbl", "examples/payroll.cbl"), ("tricky.cbl", "tests/data/tricky.cbl")]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="_site")
    out = pathlib.Path(ap.parse_args().out).resolve()
    shutil.rmtree(out, ignore_errors=True)
    (out / "data").mkdir(parents=True)
    for name in PAGE:
        (shutil.copytree if (HERE / name).is_dir() else shutil.copy)(HERE / name, out / name)
    shutil.copy(ROOT / "cobprune.py", out)

    examples = []
    for name, path in EXAMPLES:
        text = (ROOT / path).read_text()
        result = json.loads(engine.look(text))
        same, message = cobprune.check(text, result["new"], name)
        if not same:
            sys.exit(f"{name}: {message}")
        examples.append({"name": name, "text": text, "result": result, "check": message})
    commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    (out / "data/site.json").write_text(json.dumps({"commit": commit, "examples": examples}))
    print(f"built {out}: " + "; ".join(e["result"]["summary"] for e in examples))


if __name__ == "__main__":
    main()
