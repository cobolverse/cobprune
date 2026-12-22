"""What the page runs in Pyodide, and what build.py runs to fill in the first view."""
import difflib
import json

import cobprune


def look(text):
    if cobprune.is_free_format(text):
        return json.dumps({"error": "This looks like free-format source. cobprune reads fixed format only."})
    try:
        new, findings, m = cobprune.prune(text)
    except Exception as e:  # half-typed source
        return json.dumps({"error": f"cobprune can't read this yet: {e}"})
    rows = []
    for tag, a1, a2, b1, b2 in difflib.SequenceMatcher(None, text.splitlines(), new.splitlines(), autojunk=False).get_opcodes():
        if tag != "equal":
            rows += [["-", n] for n in range(a1, a2)]
        rows += [["+" if tag != "equal" else " ", n] for n in range(b1, b2)]
    return json.dumps({
        "findings": [f.as_dict(m) for f in findings], "summary": cobprune.summary(findings), "new": new, "diff": rows,
        "notes": m.notes + (["This program uses COPY or REPLACE. cobprune doesn't read copybooks, so it won't rewrite it without --force."] if m.has_copy else [])})
