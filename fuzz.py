#!/usr/bin/env python3
"""fuzz.py -- check that cobprune never changes what a program does.

For every seed: generate a program (crustsmith or cobsmith), optionally plant extra
unused data in it (so every kind of rewrite gets exercised), prune it, then
compare the original and the pruned program

  * under GnuCOBOL (cobc -debug): stdout, exit status and every file written
    must be identical, and the pruned program must compile;
  * under cobol2rust (second oracle, through cobreduce's cobdiff.classify):
    where both versions compile to Rust, the Rust outputs must be identical
    too, and cobdiff's verdict (same / diff / reject ...) must not change.

    python fuzz.py --gen ../crustsmith/target/release/crustsmith --seeds 500
    python fuzz.py --gen ../cobsmith/cobsmith.py --seeds 300 --plant lite --rust
    python fuzz.py --corpus ../cobol2rust/examples --plant none --rust

Exit status 0 when every program passed.  Failing programs are kept in
--keep (default fuzz-failures/).
"""

import argparse
import concurrent.futures as cf
import importlib.util
import os
import random
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import cobprune  # noqa: E402


# --------------------------------------------------------------------------
# Planting unused data
# --------------------------------------------------------------------------

def _entry(level, text, indent):
    return " " * 7 + " " * indent + "%02d %s" % (level, text)


def plant(text, rnd, lite=False):
    """Insert unused data items of every shape cobprune handles.  Returns
    the new text (still a valid program: nothing planted is referenced).
    lite=True plants only what cobol2rust accepts (no 66/78, REDEFINES,
    INDEXED BY or OCCURS DEPENDING ON)."""
    m = cobprune.Model(text)
    lines = text.split("\n")
    inserts = {}            # line index -> lines to insert *before* it
    ws = None
    for i, l in enumerate(lines):
        if l.strip().upper().startswith("WORKING-STORAGE SECTION"):
            ws = i
            break
    if ws is None:
        return text
    n = [0]

    def nm(kind):
        n[0] += 1
        return "UNU-%s-%d" % (kind, n[0])

    blocks = []
    # standalone items
    blocks.append([_entry(1, "%s PIC 9(4) VALUE %d." % (nm("NUM"), rnd.randint(0, 9999)), 0)])
    blocks.append([_entry(77, "%s PIC X(5) VALUE \"HELLO\"." % nm("TXT"), 0)])
    g = nm("GRP")
    if lite:
        blocks.append([_entry(1, g + ".", 0),
                       _entry(5, "%s PIC X(3) VALUE \"ABC\"." % nm("A"), 3),
                       _entry(88, "%s VALUE \"ABC\"." % nm("C88"), 6),
                       _entry(5, "%s PIC 9(3) VALUE 7." % nm("B"), 3)])
    else:
        blocks += _full_blocks(nm, rnd, g)
    rnd.shuffle(blocks)
    top = [l for blk in blocks for l in blk]
    return _plant_rest(m, text, lines, inserts, ws, top, nm, rnd, lite)


def _full_blocks(nm, rnd, g):
    blocks = []
    blocks.append([_entry(78, "%s VALUE %d." % (nm("K"), rnd.randint(1, 99)), 0)])
    # a whole unused record with conditions, a table and a RENAMES
    a, b = nm("A"), nm("B")
    blocks.append([_entry(1, g + ".", 0),
                   _entry(5, "%s PIC X(3) VALUE \"ABC\"." % a, 3),
                   _entry(88, "%s VALUE \"ABC\"." % nm("C88"), 6),
                   _entry(5, "%s PIC 9(3) VALUE 7." % b, 3),
                   _entry(5, "%s PIC 9 OCCURS 4 INDEXED BY %s." % (nm("T"), nm("IX")), 3),
                   _entry(5, "FILLER PIC X(2) VALUE \"ZZ\".", 3),
                   _entry(66, "%s RENAMES %s THRU %s." % (nm("REN"), a, b), 0)])
    # a pair: unused item and an unused redefinition of it
    base = nm("BASE")
    blocks.append([_entry(1, "%s PIC X(6) VALUE \"BASE01\"." % base, 0),
                   _entry(1, "%s REDEFINES %s PIC 9(6)." % (nm("RED"), base), 0)])
    # an OCCURS DEPENDING ON chain that only dies once its table dies
    cnt = nm("CNT")
    blocks.append([_entry(1, "%s PIC 9 VALUE 3." % cnt, 0),
                   _entry(1, nm("ODO") + ".", 0),
                   " " * 10 + "05 %s PIC X OCCURS 1 TO 9" % nm("E"),
                   " " * 22 + "DEPENDING ON %s." % cnt])
    return blocks


def _plant_rest(m, text, lines, inserts, ws, top, nm, rnd, lite):
    inserts.setdefault(ws + 1, []).extend(top)

    # unused children inside existing groups, and 88s under used items
    for it in m.items:
        if it.section != "WORKING-STORAGE" or it.level == 88:
            continue
        if it.children and rnd.random() < 0.6:
            first = m.items[it.children[0]]
            if first.level in (66, 88) or it.redefines or _redefined(m, it) or \
                    any(x.redefines for x in m.subtree(it)):
                continue
            col = m.toks[first.first].col
            lines_at = m.toks[first.first].line
            inserts.setdefault(lines_at, []).append(
                " " * (col - 1) + "%02d %s PIC X(2) VALUE \"QQ\"." % (first.level, nm("KID")))
        elif not it.children and m.name(it) and rnd.random() < 0.4 and \
                not it.level == 78 and it.period is not None:
            col = m.toks[it.first].col
            after = m.toks[it.period].line + 1
            inserts.setdefault(after, []).append(
                " " * (col + 2) + "88 %s VALUE ZERO." % nm("Q88"))
    out = []
    for i, l in enumerate(lines):
        out.extend(inserts.get(i, ()))
        out.append(l)
    return "\n".join(out)


def _redefined(m, it):
    n = m.name(it)
    return n is not None and any(x.redefines == n for x in m.items)


# --------------------------------------------------------------------------
# Oracles
# --------------------------------------------------------------------------

def load_cobdiff(path):
    if not path or not os.path.exists(path):
        return None
    spec = importlib.util.spec_from_file_location("cobdiff", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def one(seed, a):
    work = tempfile.mkdtemp(prefix="cobprune-fuzz-")
    try:
        if isinstance(seed, str):          # a corpus file
            name = os.path.basename(seed)
            with open(seed, encoding="latin-1") as f:
                orig = f.read()
        else:
            gen = os.path.join(work, "gen")
            os.mkdir(gen)
            cmd = [sys.executable, a.gen] if a.gen.endswith(".py") else [a.gen]
            subprocess.run(cmd + ["--seed", str(seed), "--programs", "1", "--outdir", gen]
                           + a.gen_flags.split(), capture_output=True, check=True)
            name = os.listdir(gen)[0]
            with open(os.path.join(gen, name), encoding="latin-1") as f:
                orig = f.read()
        if a.plant != "none":
            orig = plant(orig, random.Random(str(seed)), lite=a.plant == "lite")
        new, findings, m = cobprune.prune(orig)
        acts = {}
        for f in findings:
            acts[f.action] = acts.get(f.action, 0) + 1
        res = {"seed": seed, "name": name, "acts": acts, "fail": None, "rust": None,
               "skip": None}
        same, msg = cobprune.check(orig, new, name, a.cobc)
        if same is None:
            res["skip"] = "the original does not compile under cobc"
        elif not same:
            res["fail"] = "gnucobol: " + msg.splitlines()[0]
        elif a.rust and a.cobdiff_mod:
            cd = a.cobdiff_mod
            o = cd.Opts(cobol2rust=a.cobol2rust, cobc=a.cobc)
            r = []
            for tag, text in (("a", orig), ("b", new)):
                d = os.path.join(work, tag)
                os.mkdir(d)
                p = os.path.join(d, name)
                with open(p, "w", encoding="latin-1") as f:
                    f.write(text)
                r.append(cd.classify(p, o))
            sa, sb = r[0]["status"], r[1]["status"]
            res["rust"] = (sa, sb)
            if sa != sb:
                res["fail"] = "cobdiff status changed: %s -> %s" % (sa, sb)
            elif "rust" in r[0] and r[0].get("rust") != r[1].get("rust"):
                res["fail"] = "rust output differs"
        if res["fail"] and a.keep:
            os.makedirs(a.keep, exist_ok=True)
            base = os.path.join(a.keep, "seed%s" % os.path.basename(str(seed)))
            with open(base + ".orig.cbl", "w", encoding="latin-1") as f:
                f.write(orig)
            with open(base + ".pruned.cbl", "w", encoding="latin-1") as f:
                f.write(new)
        return res
    finally:
        shutil.rmtree(work, ignore_errors=True)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--gen", help="generator: the crustsmith binary or cobsmith.py")
    ap.add_argument("--corpus", help="directory of .cbl/.cob programs to use instead")
    ap.add_argument("--seeds", type=int, default=100)
    ap.add_argument("--start", type=int, default=1)
    ap.add_argument("--gen-flags", default="",
                    help="extra crustsmith flags, e.g. --no-files (cobol2rust has no SORT)")
    ap.add_argument("--plant", choices=["full", "lite", "none"], default="full",
                    help="plant extra unused data first (lite: only what cobol2rust accepts)")
    ap.add_argument("--rust", action="store_true",
                    help="also compare under cobol2rust, through cobdiff (slower)")
    ap.add_argument("--cobdiff", default=os.path.join(HERE, "..", "cobreduce", "cobdiff.py"))
    ap.add_argument("--cobol2rust", default=os.environ.get("COBOL2RUST"))
    ap.add_argument("--cobc", default=os.environ.get("COBC", "cobc"))
    ap.add_argument("-j", "--jobs", type=int, default=os.cpu_count() or 2)
    ap.add_argument("--keep", default="fuzz-failures")
    a = ap.parse_args(argv)
    a.cobdiff_mod = load_cobdiff(a.cobdiff) if a.rust else None
    if not (a.gen or a.corpus):
        ap.error("give --gen or --corpus")
    if a.rust and not a.cobdiff_mod:
        print("fuzz: --rust needs cobreduce's cobdiff.py (--cobdiff)", file=sys.stderr)
        return 2

    totals, fails, rust, skipped = {}, [], {}, 0
    with cf.ThreadPoolExecutor(a.jobs) as ex:
        if a.corpus:
            work = sorted(os.path.join(a.corpus, f) for f in os.listdir(a.corpus)
                          if f.lower().endswith((".cbl", ".cob")))
        else:
            work = list(range(a.start, a.start + a.seeds))
        futs = [ex.submit(one, s, a) for s in work]
        for fu in cf.as_completed(futs):
            r = fu.result()
            if r["skip"]:
                skipped += 1
                continue
            for k, v in r["acts"].items():
                totals[k] = totals.get(k, 0) + v
            if r["rust"]:
                rust[r["rust"]] = rust.get(r["rust"], 0) + 1
            if r["fail"]:
                fails.append(r)
                print("FAIL %s (%s): %s" % (r["seed"], r["name"], r["fail"]))
    print("%d programs, %d failed, %d skipped (original doesn't compile under cobc)"
          % (len(work), len(fails), skipped))
    print("items: %d used, %d commented out, %d turned into FILLER, %d unused but kept"
          % (totals.get(None, 0), totals.get("comment", 0), totals.get("filler", 0),
             totals.get("keep", 0)))
    if rust:
        print("cobol2rust (cobdiff status before -> after): " + ", ".join(
            "%s->%s x%d" % (k[0], k[1], v) for k, v in sorted(rust.items())))
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
