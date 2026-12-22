# cobprune

**[cobolverse.github.io/cobprune](https://cobolverse.github.io/cobprune/)**: prune your own program in the page.

Finds the data items a COBOL program never uses, and takes them out without
moving a single byte of any record.

"Unused" is easy to get wrong in COBOL. A field can be used through its parent
group, a `REDEFINES`, a `RENAMES`, a level-88 condition or an
`OCCURS ... DEPENDING ON`, without its name ever appearing in the code. And
deleting a field from the middle of a record shifts everything after it, which
breaks group `MOVE`s, file records and anything passed to another program.
cobprune works with that in mind: it reports first, rewrites only what is
provably dead, and turns unused fields inside a record into `FILLER` of the
same size instead of deleting them.

Single file, Python 3 standard library only. Fixed-format source.

## Report

```console
$ python cobprune.py examples/payroll.cbl
    7  05  WS-EMP-ID         unused  -> FILLER    no references; keeps its bytes as FILLER
    9  05  WS-EMP-DEPT       unused  -> FILLER    no references; keeps its bytes as FILLER
   12  88  WS-ON-LEAVE       unused  comment out  condition name never tested or SET
   13  88  WS-TERMINATED     unused  comment out  condition name never tested or SET
   16  05  WS-EMP-FAX        unused  -> FILLER    no references; keeps its bytes as FILLER
   20  05  WS-PAY-OLD-BONUS  unused  -> FILLER    no references; keeps its bytes as FILLER
   21  01  WS-PAY-ALT        unused  comment out  no references
   22  05  WS-PAY-RAW        unused  comment out  inside WS-PAY-ALT
   23  01  WS-TAX-TABLE      unused  comment out  no references
   ...
   28  77  WS-PAGE-NO        unused  comment out  no references
27 data items, 14 unused: 10 commented out, 4 turned into FILLER, 0 kept
```

The report changes nothing. `--all` lists the used items too, with the reason
each one counts as used; `--json` gives the same as JSON.

## Apply

```console
$ python cobprune.py examples/payroll.cbl -o payroll.pruned.cbl --diff --check
...
check: same output, exit status and files (2 lines, 0 files)
wrote payroll.pruned.cbl
```

```diff
        01 WS-EMPLOYEE.
-          05 WS-EMP-ID           PIC 9(6)      VALUE 104233.
+      * cobprune: FILLER was WS-EMP-ID (unused)
+          05 FILLER              PIC 9(6)      VALUE 104233.
           05 WS-EMP-NAME         PIC X(20)     VALUE "DIJKSTRA, E".
 ...
           05 WS-EMP-STATUS       PIC X         VALUE "A".
              88 WS-ACTIVE                      VALUE "A".
-             88 WS-ON-LEAVE                    VALUE "L".
+      * cobprune: unused WS-ON-LEAVE
+      *      88 WS-ON-LEAVE                    VALUE "L".
 ...
-       01 WS-TAX-TABLE.
-          05 WS-TAX-ROW OCCURS 5 TIMES INDEXED BY WS-TAX-IX.
-             10 WS-TAX-LIMIT     PIC 9(6).
-             10 WS-TAX-RATE      PIC V999.
+      * cobprune: unused WS-TAX-TABLE
+      *01 WS-TAX-TABLE.
+      *   05 WS-TAX-ROW OCCURS 5 TIMES INDEXED BY WS-TAX-IX.
+      *      10 WS-TAX-LIMIT     PIC 9(6).
+      *      10 WS-TAX-RATE      PIC V999.
```

Without `-o`, `--apply` rewrites the file in place and keeps `SOURCE.orig`.
Only the touched lines change: indentation, sequence numbers in columns 1-6,
columns 73-80 and line endings stay as they were. `--no-tag` leaves out the
`* cobprune:` comment lines.

`--check` compiles the old and new program with `cobc -debug`, runs both in a
fresh directory and compares stdout, exit status and every file written. If
they differ, nothing is written and the exit status is 1.

```
python cobprune.py SOURCE [--apply] [-o OUT] [--diff] [--check] [--json] [--all]
                          [--no-tag] [--force] [--cobc CMD]
```

## What counts as used

An item is **used** when

- its name, or an `INDEXED BY` name it defines, appears in the ENVIRONMENT or
  PROCEDURE DIVISION (qualified or not; a name used anywhere keeps every item
  with that name);
- another data entry that stays in the program names it (`REDEFINES`,
  `RENAMES`, `OCCURS ... DEPENDING ON`, `KEY IS`, ...);
- one of its subordinates is used, a level-88 condition name included;
- a group above it is referenced by name. `MOVE`, `INITIALIZE`,
  `CORRESPONDING`, `DISPLAY` and `CALL ... USING` of a group reach every byte
  and every name below it, so nothing under a referenced group is touched.

References from entries that cobprune comments out stop counting, so it
repeats until nothing changes: an `01` that is only redefined by another unused
`01` goes with it, and a count used only as the `DEPENDING ON` of a dead table
goes with the table. A record that only refers to itself (a count beside its
own table) can die too.

## What it does with an unused item

| Item | Action | Why it's safe |
|---|---|---|
| `01` / `77` / `78` | comment out the item and everything under it | it's a separate block of storage |
| level `88` | comment out | no storage |
| level `66` | comment out | no storage |
| `02`-`49` inside a group | rename to `FILLER`, every clause kept | same size, same offsets, same `VALUE` |

Reported but never changed:

- anything in the FILE, LINKAGE, REPORT, SCREEN or COMMUNICATION SECTION
  (other programs, files and screens see those layouts);
- `EXTERNAL` and `GLOBAL` items and everything under them;
- entries that share a source line with code that stays, and names with no
  room on the line for the word `FILLER`.

If the program has `COPY` or `REPLACE`, uses inside copybooks can't be seen,
so the report carries a note and `--apply` refuses unless you pass `--force`.

## How it was checked

`fuzz.py` generates programs with
[crustsmith](https://github.com/cobolverse/crustsmith) or
[cobsmith](https://github.com/cobolverse/cobsmith), plants extra unused data of
every shape above in them (whole records, 77s, 78s, 88s, `RENAMES`,
`REDEFINES` pairs, `INDEXED BY` tables, `DEPENDING ON` chains, unused fields
inside live records), prunes them, and compares old and new:

- under GnuCOBOL: stdout, exit status and files written must match, and the
  pruned program must compile;
- under [cobol2rust](https://github.com/cobolverse/cobol2rust), through
  `cobdiff.classify` from [cobreduce](https://github.com/cobolverse/cobreduce):
  the cobdiff verdict must not change, and the Rust program's output must match.

```console
$ python fuzz.py --gen ../crustsmith/target/release/crustsmith --seeds 1000
$ python fuzz.py --gen ../cobsmith/cobsmith.py --seeds 400 --plant lite --rust
$ python fuzz.py --corpus ../cobol2rust/examples --plant lite --rust
```

Results on GnuCOBOL 3.1.2 (Dec 11, 2026):

| Corpus | Programs | Commented out | FILLER | Failures |
|---|---|---|---|---|
| crustsmith, planted | 1000 | 17188 | 380 | 0 |
| crustsmith, as generated | 500 | 1083 | 0 | 0 |
| cobsmith, planted | 500 | 8598 | 235 | 0 |
| cobsmith, lite planted, + cobol2rust | 400 | 3744 | 165 | 0 |
| cobsmith, as generated, + cobol2rust | 200 | 369 | 0 | 0 |
| cobol2rust's own examples, + cobol2rust | 15 | 86 | 1 | 0 |

`--plant lite` plants only what cobol2rust accepts (no 66/78, `REDEFINES`,
`INDEXED BY` or `DEPENDING ON`). 17 of cobol2rust's 32 examples don't compile
under GnuCOBOL 3.1.2 and were skipped. Failing programs are kept in
`fuzz-failures/`.

## Limits

- Fixed format only; free-format source is refused.
- Copybooks are not read (see above).
- Programs that walk memory past the end of one `01` into the next (an
  out-of-range subscript, pointer arithmetic, a `CALL` that writes more than it
  was given) depend on what is next to what, and commenting out an `01`
  changes that. `cobc -debug`, which `--check` and `fuzz.py` use, catches the
  subscript case.
- Several programs in one file share one name space, which only makes the
  tool keep more.
- Tested on GnuCOBOL 3.1.2 only.

## Files

| File | What it is |
|---|---|
| `cobprune.py` | the tool |
| `fuzz.py` | the differential check above |
| `examples/` | `payroll.cbl` and its pruned version |
| `tests/` | unit tests (`python -m unittest discover -s tests`); `tests/data/tricky.cbl` has one of each hard case |

The fixed-format lexer comes from cobreduce.
