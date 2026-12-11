#!/usr/bin/env python3
"""cobprune -- find unused data items in a COBOL program, and take them out
without moving a single byte of the record layout.

    python cobprune.py prog.cbl                  # report (changes nothing)
    python cobprune.py prog.cbl --apply          # rewrite in place, keep prog.cbl.orig
    python cobprune.py prog.cbl --apply -o out.cbl --diff --check

What "unused" means here is decided COBOL-style, not grep-style.  An item
counts as used when its name (or an INDEXED BY name it defines) appears:

  * anywhere in the ENVIRONMENT or PROCEDURE DIVISION,
  * in another data entry that stays in the program (REDEFINES, RENAMES,
    OCCURS ... DEPENDING ON, KEY IS, ...),

and it is also used when one of its subordinates is used (including a
level-88 condition name), or when any group above it is referenced by name
(MOVE / INITIALIZE / CORRESPONDING / CALL ... USING of the group reach every
byte and every name below it).  References made from entries that cobprune
itself comments out stop counting, so it repeats until nothing changes.

What it does with an unused item:

  01 / 77 / 78 item      comment out the item and everything under it
  88 condition name      comment out (it has no storage)
  66 RENAMES             comment out (no storage)
  02-49 item in a group  rename it to FILLER, keeping every clause, so the
                         group's size and every offset stay the same

Never changed, only reported: anything in the FILE, LINKAGE, REPORT, SCREEN
or COMMUNICATION SECTION, EXTERNAL or GLOBAL items (and what is under them),
and entries that share a source line with code that stays.  When the program
has COPY or REPLACE, uses may be hidden in copybooks, so --apply refuses
unless you pass --force.

Fixed-format source only; the lexer is the one from cobreduce.  Single file,
Python 3 standard library only.
"""

import argparse
import difflib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

__version__ = "0.1.0"

# --------------------------------------------------------------------------
# Lexing (fixed-format COBOL) -- copied from cobreduce
# --------------------------------------------------------------------------

LAST_COL = 72  # area B ends here; columns 73-80 are ignored


class Tok:
    """One source token.

    kind  : 'word' | 'num' | 'str' | 'pic' | 'punct' | 'period' | 'comment'
    line  : index of the (physical) line it started on, used to keep the
            original line structure when rendering
    col   : 1-based column of the first character
    gap   : True when whitespace (or a line break) preceded it in the source
    """
    __slots__ = ("text", "kind", "line", "col", "gap")

    def __init__(self, text, kind, line, col, gap):
        self.text, self.kind, self.line, self.col, self.gap = text, kind, line, col, gap

    @property
    def up(self):
        return self.text.upper()

    def __repr__(self):
        return "Tok(%r,%s,%d:%d)" % (self.text, self.kind, self.line, self.col)


class LexError(Exception):
    pass


_NUM_RE = re.compile(r"[+-]?(?:\d+\.\d+|\.\d+|\d+)(?![\w-])")
_WORD_RE = re.compile(r"[A-Za-z0-9_](?:[A-Za-z0-9_-]*[A-Za-z0-9_])?")
_PUNCT_RE = re.compile(r"\*\*|>=|<=|==|[()=<>+\-*/:&,;]")
_STR_START_RE = re.compile(r"(?:[XxNnZzBbGgUu][Xx]?)?(?=[\"'])")


def is_free_format(text):
    return bool(re.search(r">>\s*SOURCE\s+(FORMAT\s+)?(IS\s+)?FREE", text, re.I))


def lex(text):
    """Tokenize fixed-format COBOL into a flat Tok list.

    Handles: sequence area, indicator area ('*', '/', '-' continuation,
    'D' debug lines), floating '*>' comments, PICTURE strings, string
    literals with doubled quotes and continuation, X"..", N"..".
    """
    toks = []
    pending_lit = None  # (tok, quote) of an unterminated literal awaiting '-'
    expect_pic = False
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    for li, raw in enumerate(lines):
        raw = raw.expandtabs(8)
        if len(raw) < 7:
            if raw.strip() and pending_lit is None:
                # short line with content in seq area only: ignore
                pass
            continue
        ind = raw[6]
        body = raw[7:LAST_COL]
        if ind in "*/":
            toks.append(Tok(raw[:LAST_COL].rstrip(), "comment", li, 1, True))
            continue
        if ind == "-":
            # continuation line
            stripped = body.lstrip()
            if pending_lit is not None and stripped[:1] in "\"'":
                tok, q = pending_lit
                rest = stripped[1:]
                # find closing quote
                j = 0
                closed = False
                while j < len(rest):
                    if rest[j] == q:
                        if j + 1 < len(rest) and rest[j + 1] == q:
                            j += 2
                            continue
                        closed = True
                        break
                    j += 1
                if closed:
                    tok.text += rest[: j + 1]
                    pending_lit = None
                    after = rest[j + 1:]
                    off = 7 + (len(body) - len(stripped)) + 1 + j + 1
                    _lex_body(after, li, off + 1, toks, False, [False])
                else:
                    tok.text += rest.rstrip("\n")
                continue
            # continued word / number: glue to previous token
            if toks and stripped:
                m = _WORD_RE.match(stripped)
                if m:
                    toks[-1].text += m.group(0)
                    stripped = stripped[m.end():]
                    _lex_body(stripped, li, LAST_COL, toks, True, [False])
                    continue
            _lex_body(body, li, 8, toks, True, [False])
            continue
        if pending_lit is not None:
            # literal ran to column 72 without a continuation line: close it
            tok, q = pending_lit
            tok.text = tok.text.rstrip() + q
            pending_lit = None
        if ind not in " Dd":
            ind = " "
        state = [expect_pic]
        pending_lit = _lex_body(body, li, 8, toks, True, state)
        expect_pic = state[0]
    if pending_lit is not None:
        tok, q = pending_lit
        tok.text += q
    return toks


def _lex_body(s, li, col0, toks, first_gap, state):
    """Lex one line's area A+B text. Returns (tok, quote) if a literal is
    left open at the end of the line (continued on the next line)."""
    i = 0
    n = len(s)
    gap = first_gap
    while i < n:
        c = s[i]
        if c == " ":
            gap = True
            i += 1
            continue
        col = col0 + i
        if s.startswith("*>", i):
            toks.append(Tok(s[i:].rstrip(), "comment", li, col, True))
            return None
        if state[0]:
            # PICTURE character-string: up to whitespace; a trailing '.' or
            # ',' followed by space/EOL is a separator, not part of the PIC.
            j = i
            while j < n and s[j] != " ":
                j += 1
            pic = s[i:j]
            trail = ""
            while pic and pic[-1] in ".,;" and (len(pic) == 1 or True):
                trail = pic[-1] + trail
                pic = pic[:-1]
            if pic.upper() == "IS":
                toks.append(Tok(pic, "word", li, col, gap))
                gap = False
                i += len(pic)
                continue
            toks.append(Tok(pic, "pic", li, col, gap))
            state[0] = False
            gap = False
            i += len(pic)
            continue
        m = _STR_START_RE.match(s, i)
        if m is not None and i + len(m.group(0)) < n and s[i + len(m.group(0))] in "\"'":
            pre = m.group(0)
            q = s[i + len(pre)]
            j = i + len(pre) + 1
            closed = False
            while j < n:
                if s[j] == q:
                    if j + 1 < n and s[j + 1] == q:
                        j += 2
                        continue
                    closed = True
                    break
                j += 1
            if closed:
                toks.append(Tok(s[i:j + 1], "str", li, col, gap))
                gap = False
                i = j + 1
                continue
            t = Tok(s[i:].rstrip("\n"), "str", li, col, gap)
            # keep trailing spaces of an open literal: they are significant
            t.text = s[i:]
            toks.append(t)
            return (t, q)
        if c == ".":
            if i + 1 < n and s[i + 1].isdigit():
                m = _NUM_RE.match(s, i)
                if m:
                    toks.append(Tok(m.group(0), "num", li, col, gap))
                    gap = False
                    i = m.end()
                    continue
            toks.append(Tok(".", "period", li, col, gap))
            gap = False
            i += 1
            continue
        m = _NUM_RE.match(s, i)
        if m and (c.isdigit() or (c in "+-" and (gap or not toks))):
            toks.append(Tok(m.group(0), "num", li, col, gap))
            gap = False
            i = m.end()
            continue
        m = _WORD_RE.match(s, i)
        if m:
            w = m.group(0)
            kind = "num" if w.isdigit() else "word"
            toks.append(Tok(w, kind, li, col, gap))
            if w.upper() in ("PIC", "PICTURE"):
                state[0] = True
            gap = False
            i = m.end()
            continue
        m = _PUNCT_RE.match(s, i)
        if m:
            toks.append(Tok(m.group(0), "punct", li, col, gap))
            gap = False
            i = m.end()
            continue
        # unknown character: keep it as punctuation so nothing is lost
        toks.append(Tok(c, "punct", li, col, gap))
        gap = False
        i += 1
    return None




# --------------------------------------------------------------------------
# Data division model
# --------------------------------------------------------------------------

STORAGE_SECTIONS = {"WORKING-STORAGE", "LOCAL-STORAGE"}
LOCKED_SECTIONS = {"FILE", "LINKAGE", "REPORT", "SCREEN", "COMMUNICATION"}
LEVELS = set(range(1, 50)) | {66, 77, 78, 88}

# words that can follow a level number where a data-name would otherwise be
CLAUSE_WORDS = {
    "PIC", "PICTURE", "REDEFINES", "VALUE", "VALUES", "OCCURS", "USAGE", "IS",
    "COMP", "COMP-1", "COMP-2", "COMP-3", "COMP-4", "COMP-5", "COMP-6", "COMP-X",
    "COMPUTATIONAL", "COMPUTATIONAL-1", "COMPUTATIONAL-2", "COMPUTATIONAL-3",
    "COMPUTATIONAL-4", "COMPUTATIONAL-5", "COMPUTATIONAL-X", "BINARY",
    "PACKED-DECIMAL", "DISPLAY", "INDEX", "POINTER", "PROGRAM-POINTER",
    "SIGN", "LEADING", "TRAILING", "JUST", "JUSTIFIED", "BLANK", "SYNC",
    "SYNCHRONIZED", "EXTERNAL", "GLOBAL", "RENAMES", "CONSTANT", "BASED",
    "ANY", "TYPEDEF", "NATIONAL", "FLOAT-SHORT", "FLOAT-LONG",
    "BINARY-CHAR", "BINARY-SHORT", "BINARY-LONG", "BINARY-DOUBLE",
}


class Item:
    """One data description entry (level 01-49, 66, 77, 78, 88)."""

    def __init__(self, idx, level, name_tok, first, period, section):
        self.idx = idx                  # position in Model.items
        self.level = level
        self.name_tok = name_tok        # token index of the name, or None
        self.first = first              # token index of the level number
        self.period = period            # token index of the closing period
        self.section = section          # e.g. "WORKING-STORAGE"
        self.parent = None
        self.children = []
        self.last = idx                 # index of the last item in the subtree
        self.defs = set()               # INDEXED BY names defined here
        self.external = False
        self.glob = False
        self.redefines = None           # name this entry redefines

    @property
    def is_top(self):
        return self.level in (1, 77, 78)


class Model:
    """A lexed program, its data items and every name reference."""

    def __init__(self, text):
        self.text = text
        self.toks = lex(text)
        self.items = []
        self.notes = []                 # warnings about the analysis
        self.has_copy = False
        # (token index, source) for every word that can name a data item;
        # source is None for code that always stays (procedure, environment,
        # FD/SD entries, ...) or the Item index of the data entry it sits in.
        self.refs = []
        self._build()

    # -- parsing ----------------------------------------------------------
    def _sentences(self):
        """Split the non-comment tokens into period-terminated runs."""
        cur = []
        for i, t in enumerate(self.toks):
            if t.kind == "comment":
                continue
            cur.append(i)
            if t.kind == "period":
                yield cur
                cur = []
        if cur:
            yield cur

    def _build(self):
        toks = self.toks
        division = None
        section = None
        stack = []
        for run in self._sentences():
            words = [toks[i].up for i in run if toks[i].kind != "period"]
            # division / section headers
            if len(words) >= 2 and words[1] == "DIVISION":
                division = words[0]
                section = None
                if division == "PROCEDURE":
                    # PROCEDURE DIVISION USING a b ... RETURNING c
                    for i in run[2:]:
                        self._ref(i, None)
                continue
            if words and words[0] in ("COPY", "REPLACE") or "COPY" in words:
                self.has_copy = True
            if division == "DATA":
                if len(words) == 2 and words[1] == "SECTION":
                    section = words[0]
                    stack = []
                    continue
                self._data_entry(run, section, stack)
            elif division in ("ENVIRONMENT", "PROCEDURE"):
                for i in run:
                    self._ref(i, None)
            # IDENTIFICATION DIVISION and anything before it: no references
        # subtree extents
        for it in reversed(self.items):
            if it.children:
                it.last = max(self.items[it.children[-1]].last, it.last)

    def _ref(self, i, src):
        if self.toks[i].kind == "word":
            self.refs.append((i, src))

    def _data_entry(self, run, section, stack):
        toks = self.toks
        t0 = toks[run[0]]
        level = None
        if t0.kind == "num" and t0.text.isdigit():
            level = int(t0.text)
        if level not in LEVELS:
            # FD / SD / RD / COPY / EXEC SQL / anything else: stays as is
            for i in run:
                self._ref(i, None)
            return
        name_tok = None
        k = 1
        if k < len(run) and toks[run[k]].kind == "word":
            w = toks[run[k]].up
            if w == "FILLER":
                k += 1
            elif w not in CLAUSE_WORDS:
                name_tok = run[k]
                k += 1
        period = run[-1] if toks[run[-1]].kind == "period" else None
        it = Item(len(self.items), level, name_tok, run[0], period, section)
        rest = [toks[i].up for i in run[k:]]
        it.external = "EXTERNAL" in rest
        it.glob = "GLOBAL" in rest
        for j, w in enumerate(rest):
            if w == "REDEFINES" and j + 1 < len(rest):
                it.redefines = rest[j + 1]
            if w == "INDEXED":
                m = j + 1
                if m < len(rest) and rest[m] == "BY":
                    m += 1
                while m < len(rest) and toks[run[k + m]].kind == "word" and \
                        rest[m] not in CLAUSE_WORDS and rest[m] not in (
                            "ASCENDING", "DESCENDING", "KEY", "INDEXED"):
                    it.defs.add(rest[m])
                    m += 1
        for i in run[k:]:
            self._ref(i, it.idx)
        # place it in the hierarchy
        if level in (1, 77, 78):
            stack[:] = [it]
        elif level == 88:
            # condition name: belongs to the entry right before it
            owner = next((s for s in reversed(stack) if s.level != 88), None)
            if owner is not None:
                it.parent = owner.idx
            stack.append(it)
        elif level == 66:
            root = stack[0] if stack else None
            if root is not None and root.level == 1:
                it.parent = root.idx
            stack[:] = [s for s in stack if s.level not in (66, 88)] + [it]
        else:
            while stack and (stack[-1].level in (66, 77, 78, 88) or stack[-1].level >= level):
                stack.pop()
            if stack:
                it.parent = stack[-1].idx
            stack.append(it)
        if it.parent is not None:
            self.items[it.parent].children.append(it.idx)
        self.items.append(it)

    # -- helpers ----------------------------------------------------------
    def name(self, it):
        return self.toks[it.name_tok].up if it.name_tok is not None else None

    def line(self, it):
        return self.toks[it.first].line + 1

    def ancestors(self, it):
        while it.parent is not None:
            it = self.items[it.parent]
            yield it

    def subtree(self, it):
        return self.items[it.idx:it.last + 1]

    def locked_reason(self, it):
        if it.section in LOCKED_SECTIONS:
            return "in %s SECTION" % it.section
        if it.section not in STORAGE_SECTIONS:
            return "outside WORKING-STORAGE"
        for a in [it] + list(self.ancestors(it)):
            if a.external:
                return "EXTERNAL"
            if a.glob:
                return "GLOBAL"
        return None


# --------------------------------------------------------------------------
# Analysis
# --------------------------------------------------------------------------

class Finding:
    def __init__(self, item, name, status, action, why):
        self.item, self.name, self.status, self.action, self.why = item, name, status, action, why

    def as_dict(self, m):
        it = self.item
        return {"line": m.line(it), "level": it.level, "name": self.name,
                "section": it.section, "status": self.status,
                "action": self.action, "why": self.why}


def _direct(m, named, roots, counts):
    """item index -> [(word, source)] for every reference that keeps it."""
    direct = {}
    for it in m.items:
        n = m.name(it)
        hits = []
        for w in ([n] if n else []) + sorted(it.defs):
            # a reference from inside the item's own subtree never keeps it
            hits += [(w, s) for s in named.get(w, ())
                     if s is None or (not (it.idx <= s <= it.last) and counts(it, s))]
        if hits:
            direct[it.idx] = hits
    return direct


def _used(m, direct):
    """used = referenced, or has a used subordinate, or a referenced group
    above it.  Returns item index -> reason."""
    used = {}
    for it in m.items:
        if it.idx in direct:
            used[it.idx] = "referenced"
    for it in reversed(m.items):        # subordinates come after their parent
        if it.idx in used and it.parent is not None and it.parent not in used:
            used[it.parent] = "has used subordinate %s" % (m.name(it) or "FILLER")
    for it in m.items:
        if it.idx in used:
            continue
        for a in m.ancestors(it):
            if a.idx in direct:
                used[it.idx] = "group %s is referenced" % m.name(a)
                break
    return used


def analyze(m, can_comment=lambda it: True):
    """Decide, for every named item, whether it is used and what to do.

    Returns a list of Finding (one per named data item) in source order.
    action is one of: None (used), "comment", "filler", "keep".
    """
    items = m.items
    roots = {}
    for it in items:
        roots[it.idx] = it.idx if it.parent is None else roots[it.parent]
    removed = set()     # item indices whose entries get commented out
    while True:
        named = {}
        for i, src in m.refs:
            if src is None or src not in removed:
                if src is not None and m.items[src].name_tok == i:
                    continue
                named.setdefault(m.toks[i].up, []).append(src)
        # Pass 1 ignores references from inside the same record, so a record
        # that only refers to itself (an ODO count beside its table) can die.
        # Pass 2 adds them back for records that turned out to be alive.
        direct = _direct(m, named, roots, lambda it, s: roots[s] != roots[it.idx])
        used = _used(m, direct)
        alive = {r for r in set(roots.values())
                 if r in used or m.locked_reason(items[r])}
        direct = _direct(m, named, roots,
                         lambda it, s: roots[s] != roots[it.idx] or roots[s] in alive)
        used = _used(m, direct)
        new_removed = set()
        for it in items:
            if it.idx in used or m.locked_reason(it):
                continue
            if (it.is_top or it.level in (66, 88)) and can_comment(it):
                new_removed.add(it.idx)
        # a removed subtree takes its subordinates' references with it
        expanded = set()
        for i in new_removed:
            expanded.update(range(i, items[i].last + 1))
        if expanded == removed:
            break
        removed = expanded

    findings = []
    for it in items:
        name = m.name(it)
        if name is None:
            continue
        if it.idx in used:
            findings.append(Finding(it, name, "used", None, used[it.idx]))
            continue
        lock = m.locked_reason(it)
        if not lock and it.idx not in removed:
            # unused, but some unused entry it belongs to can't be taken out
            for a in [it] + list(m.ancestors(it)):
                if (a.is_top or a.level in (66, 88)) and not can_comment(a):
                    lock = "shares a source line with other code" if a is it \
                        else "inside %s, which is kept" % (m.name(a) or "FILLER")
                    break
        if lock:
            findings.append(Finding(it, name, "unused", "keep", lock))
        elif it.is_top or it.level in (66, 88):
            findings.append(Finding(it, name, "unused", "comment",
                                    "no references" if it.level != 88
                                    else "condition name never tested or SET"))
        else:
            findings.append(Finding(it, name, "unused", "filler",
                                    "no references; keeps its bytes as FILLER"))
    return findings


# --------------------------------------------------------------------------
# Rewriting (the original text, edited line by line)
# --------------------------------------------------------------------------

TAG = "cobprune:"


def _comment_line(text):
    return ("      *" + " " + text)[:LAST_COL]


class Rewriter:
    def __init__(self, m, tag=True):
        self.m = m
        self.tag = tag
        src = m.text
        self.nl = "\r\n" if "\r\n" in src else "\n"
        self.lines = src.replace("\r\n", "\n").replace("\r", "\n").split("\n")
        self.before = {}        # line index -> comment lines to insert before it
        self.touched = set()
        # which token indices live on each line (non-comment ones)
        self.on_line = {}
        for i, t in enumerate(m.toks):
            if t.kind != "comment":
                self.on_line.setdefault(t.line, []).append(i)

    def _range_lines(self, first, last_tok):
        m = self.m
        return m.toks[first].line, m.toks[last_tok].line

    def _owns_lines(self, first, last_tok):
        a, b = self._range_lines(first, last_tok)
        for li in range(a, b + 1):
            for i in self.on_line.get(li, ()):
                if not (first <= i <= last_tok):
                    return False
        return not any(li in self.touched for li in range(a, b + 1))

    def can_comment(self, it):
        end = self.m.items[it.last].period
        return end is not None and self._owns_lines(it.first, end)

    def comment_out(self, it, label):
        m = self.m
        end = m.items[it.last].period
        if end is None:
            return "entry has no closing period"
        if not self._owns_lines(it.first, end):
            return "shares a source line with other code"
        a, b = self._range_lines(it.first, end)
        for li in range(a, b + 1):
            raw = self.lines[li].expandtabs(8)
            if len(raw) < 7 or raw[6] in "*/":
                continue
            self.lines[li] = raw[:6] + "*" + raw[7:]
            self.touched.add(li)
        if self.tag:
            self.before.setdefault(a, []).append(_comment_line(TAG + " unused " + label))
        return None

    def to_filler(self, it):
        m = self.m
        t = m.toks[it.name_tok]
        li = t.line
        raw = self.lines[li].expandtabs(8)
        code, tail = raw[:LAST_COL], raw[LAST_COL:]
        s = t.col - 1
        if code[s:s + len(t.text)].upper() != t.up:
            return "name is split across lines"
        e = s + len(t.text)
        new = "FILLER"
        if len(t.text) >= len(new):
            code = code[:s] + new.ljust(len(t.text)) + code[e:]
        else:
            need = len(new) - len(t.text)
            gap = len(code[e:]) - len(code[e:].lstrip(" "))
            rest = code[e:]
            if rest.strip() and gap - need >= 1:
                code = code[:s] + new + rest[need:]
            elif len(code.rstrip()) + need <= LAST_COL:
                code = code[:s] + new + rest
                code = code.rstrip() if not tail else code
            else:
                return "no room on the line for FILLER"
        if len(code) > LAST_COL:
            if code[LAST_COL:].strip():
                return "no room on the line for FILLER"
            code = code[:LAST_COL]
        if tail:
            code = code.ljust(LAST_COL)
        self.lines[li] = code + tail
        self.touched.add(li)
        if self.tag:
            first_line = m.toks[it.first].line
            self.before.setdefault(first_line, []).append(
                _comment_line(TAG + " FILLER was %s (unused)" % t.text))
        return None

    def text(self):
        out = []
        for li, line in enumerate(self.lines):
            out.extend(self.before.get(li, ()))
            out.append(line)
        return self.nl.join(out)


def plan(m, findings, rw):
    """Apply the findings to the source text.  Returns (new_text, findings)
    with findings whose edit could not be made turned into "keep"."""
    by_item = {f.item.idx: f for f in findings}
    covered = set()     # items already inside a commented-out subtree
    for f in findings:
        it = f.item
        if f.action == "comment":
            if it.idx in covered:
                continue
            err = rw.comment_out(it, f.name)
            if err:
                f.action, f.why = "keep", err
                continue
            covered.update(range(it.idx, it.last + 1))
            for sub in m.subtree(it)[1:]:
                g = by_item.get(sub.idx)
                if g is not None and g is not f:
                    g.action, g.why = "comment", "inside %s" % f.name
    for f in findings:
        if f.action == "filler" and f.item.idx not in covered:
            err = rw.to_filler(f.item)
            if err:
                f.action, f.why = "keep", err
    return rw.text(), findings


# --------------------------------------------------------------------------
# Checking: does the rewritten program behave the same under GnuCOBOL?
# --------------------------------------------------------------------------

def run_cobol(path, cobc, workdir, timeout=10, flags=("-debug",)):
    """Compile with cobc (runtime checks on, as cobdiff does) and run in a
    fresh directory.  Returns stdout, exit status and every file written."""
    exe = os.path.join(workdir, os.path.splitext(os.path.basename(path))[0] + ".exe")
    p = subprocess.run([cobc, "-x"] + list(flags) + ["-o", exe, path], capture_output=True,
                       text=True, errors="replace")
    if p.returncode != 0:
        return {"ok": False, "stage": "compile", "out": p.stdout + p.stderr}
    rd = os.path.join(workdir, "run-" + os.path.basename(exe))
    os.mkdir(rd)
    try:
        r = subprocess.run([exe], capture_output=True, cwd=rd, timeout=timeout,
                           stdin=subprocess.DEVNULL)
        rc, out = r.returncode, r.stdout.decode("latin-1")
    except subprocess.TimeoutExpired:
        rc, out = "timeout", ""
    files = {}
    for fn in sorted(os.listdir(rd)):
        with open(os.path.join(rd, fn), "rb") as f:
            files[fn] = f.read()
    return {"ok": True, "rc": rc, "out": out, "files": files}


def check(orig_text, new_text, filename, cobc="cobc"):
    """Compile and run both versions; return (same, message)."""
    work = tempfile.mkdtemp(prefix="cobprune-")
    try:
        res = []
        for tag, text in (("a", orig_text), ("b", new_text)):
            d = os.path.join(work, tag)
            os.mkdir(d)
            p = os.path.join(d, filename)
            with open(p, "w", encoding="latin-1", newline="") as f:
                f.write(text)
            res.append(run_cobol(p, cobc, d))
        a, b = res
        if not a["ok"]:
            return None, "the original does not compile:\n" + a["out"]
        if not b["ok"]:
            return False, "the rewritten program does not compile:\n" + b["out"]
        if (a["rc"], a["out"]) != (b["rc"], b["out"]):
            return False, "output differs (exit %s vs %s)" % (a["rc"], b["rc"])
        if a["files"] != b["files"]:
            return False, "the files the program wrote differ"
        return True, "same output, exit status and files (%d lines, %d files)" % (
            len(a["out"].splitlines()), len(a["files"]))
    finally:
        shutil.rmtree(work, ignore_errors=True)


# --------------------------------------------------------------------------
# Command line
# --------------------------------------------------------------------------

ACTION_TEXT = {"comment": "comment out", "filler": "-> FILLER", "keep": "kept", None: ""}


def report_lines(m, findings, show_all=False):
    rows = [f for f in findings if show_all or f.status != "used"]
    out = []
    if rows:
        w = max(len(f.name) for f in rows)
        for f in rows:
            out.append("%5d  %02d  %-*s  %-7s %-12s %s" % (
                m.line(f.item), f.item.level, w, f.name, f.status,
                ACTION_TEXT[f.action], f.why))
    return out


def summary(findings):
    c = {}
    for f in findings:
        c[f.action] = c.get(f.action, 0) + 1
    unused = sum(1 for f in findings if f.status == "unused")
    return ("%d data items, %d unused: %d commented out, %d turned into FILLER, %d kept"
            % (len(findings), unused, c.get("comment", 0), c.get("filler", 0),
               c.get("keep", 0)))


def prune(text, tag=True):
    """Library entry point: returns (new_text, findings, model)."""
    m = Model(text)
    rw = Rewriter(m, tag)
    findings = analyze(m, rw.can_comment)
    new, findings = plan(m, findings, rw)
    return new, findings, m


def main(argv=None):
    ap = argparse.ArgumentParser(
        prog="cobprune", description=__doc__.split("\n\n")[0],
        epilog="Exit status: 0 ok, 1 --check found a difference, 2 usage or input error.")
    ap.add_argument("source")
    ap.add_argument("--apply", action="store_true",
                    help="rewrite the program (in place, keeping SOURCE.orig, unless -o)")
    ap.add_argument("-o", "--output", help="write the rewritten program here (implies --apply)")
    ap.add_argument("--diff", action="store_true", help="print a unified diff of the rewrite")
    ap.add_argument("--json", action="store_true", help="report as JSON")
    ap.add_argument("--all", action="store_true", help="list used items too, with the reason")
    ap.add_argument("--no-tag", action="store_true",
                    help="don't add a '* cobprune:' comment line before each change")
    ap.add_argument("--force", action="store_true",
                    help="apply even though the program uses COPY or REPLACE")
    ap.add_argument("--check", action="store_true",
                    help="compile and run old and new with cobc and compare the output")
    ap.add_argument("--cobc", default=os.environ.get("COBC", "cobc"))
    ap.add_argument("--version", action="version", version="cobprune " + __version__)
    a = ap.parse_args(argv)
    if a.output:
        a.apply = True

    with open(a.source, encoding="latin-1", newline="") as f:
        text = f.read()
    if is_free_format(text):
        print("cobprune: free-format source is not supported yet", file=sys.stderr)
        return 2
    new, findings, m = prune(text, tag=not a.no_tag)
    if m.has_copy:
        m.notes.append("program uses COPY/REPLACE: copybooks are not read, so "
                       "uses inside them are not seen")

    if a.json:
        print(json.dumps({"source": a.source, "findings": [f.as_dict(m) for f in findings],
                          "notes": m.notes, "summary": summary(findings)}, indent=2))
    else:
        for line in report_lines(m, findings, a.all):
            print(line)
        for n in m.notes:
            print("note: " + n)
        print(summary(findings))

    rc = 0
    if a.diff or a.apply or a.check:
        if m.has_copy and a.apply and not a.force:
            print("cobprune: not rewriting a program that uses COPY/REPLACE "
                  "(use --force)", file=sys.stderr)
            return 2
        if a.diff:
            sys.stdout.writelines(difflib.unified_diff(
                text.splitlines(True), new.splitlines(True),
                a.source, (a.output or a.source) + " (pruned)"))
        if a.check:
            same, msg = check(text, new, os.path.basename(a.source), a.cobc)
            print("check: " + msg, file=sys.stderr)
            if same is False:
                rc = 1
        if a.apply and new != text and rc == 0:
            out = a.output or a.source
            if not a.output:
                shutil.copyfile(a.source, a.source + ".orig")
            with open(out, "w", encoding="latin-1", newline="") as f:
                f.write(new)
            print("wrote " + out, file=sys.stderr)
        elif a.apply and rc:
            print("cobprune: not writing, the check failed", file=sys.stderr)
    return rc


if __name__ == "__main__":
    sys.exit(main())
