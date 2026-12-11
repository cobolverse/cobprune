import io
import os
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import cobprune  # noqa: E402

TRICKY = os.path.join(HERE, "data", "tricky.cbl")
HAVE_COBC = shutil.which(os.environ.get("COBC", "cobc")) is not None


def read(p):
    with open(p, encoding="latin-1", newline="") as f:
        return f.read()


def prog(ws, proc="           STOP RUN.", extra=""):
    return "\n".join([
        "       IDENTIFICATION DIVISION.",
        "       PROGRAM-ID. T.",
        "       DATA DIVISION.",
        extra,
        "       WORKING-STORAGE SECTION.",
    ] + ws + ["       PROCEDURE DIVISION."] + proc.split("\n")) + "\n"


def actions(text):
    _, findings, _ = cobprune.prune(text)
    return {f.name: f.action for f in findings}


class Analysis(unittest.TestCase):
    def test_tricky(self):
        a = actions(read(TRICKY))
        expect = {
            # used, one way or another
            "WS-FS": None, "WS-MAX": None, "WS-COUNT": None, "WS-COUNT-THREE": None,
            "WS-REC": None, "WS-A": None, "WS-SUB": None, "WS-SUB-2": None,
            "WS-WHOLE": None, "WS-W1": None, "WS-W2": None,     # via the group
            "WS-BASE": None, "WS-OVER": None, "WS-OVER-2": None,
            "WS-P1": None, "WS-P3": None, "WS-ODO-N": None, "WS-ODO-T": None,
            "WS-TAB": None, "WS-TAB-E": None, "OUT-REC": None, "OUT-UNUSED": None,
            "WS-ONE": None,
            # taken out
            "WS-DEAD": "comment", "WS-DEAD-77": "comment", "WS-DEAD-78": "comment",
            "WS-COUNT-ZERO": "comment", "WS-SUB-1-ON": "comment",
            "WS-LONE": "comment", "WS-LONE-R": "comment", "WS-REN": "comment",
            "WS-CHAIN-A": "comment", "WS-CHAIN-B": "comment", "WS-CHAIN-B1": "comment",
            # renamed in place
            "WS-B": "filler", "X": "filler", "WS-SUB-1": "filler",
            "WS-OVER-1": "filler", "WS-P2": "filler",
            # left alone
            "WS-EXT": "keep", "WS-TWO": "keep",
        }
        for k, v in expect.items():
            self.assertEqual(a.get(k, "missing"), v, k)

    def test_index_name_keeps_table(self):
        a = actions(prog(["       01 T.", "          05 E PIC 9 OCCURS 3 INDEXED BY IX."],
                         "           SET IX TO 1\n           STOP RUN."))
        self.assertIsNone(a["T"])
        self.assertIsNone(a["E"])

    def test_initialize_and_corresponding_keep_names(self):
        a = actions(prog(["       01 G.", "          05 G1 PIC 9.", "          05 G2 PIC 9.",
                          "       01 H.", "          05 G1 PIC 9.", "          05 G2 PIC 9."],
                         "           INITIALIZE G\n"
                         "           MOVE CORRESPONDING G TO H\n           STOP RUN."))
        self.assertEqual(set(a.values()), {None})

    def test_linkage_and_global_kept(self):
        text = prog(["       01 W PIC 9 GLOBAL."], extra="\n".join([
            "       LINKAGE SECTION.", "       01 L PIC 9."]))
        # LINKAGE after WORKING-STORAGE is the normal order; put it there
        text = text.replace("       LINKAGE SECTION.\n       01 L PIC 9.\n", "")
        text = text.replace("       PROCEDURE DIVISION.",
                            "       LINKAGE SECTION.\n       01 L PIC 9.\n"
                            "       PROCEDURE DIVISION.")
        _, findings, _ = cobprune.prune(text)
        why = {f.name: (f.action, f.why) for f in findings}
        self.assertEqual(why["W"], ("keep", "GLOBAL"))
        self.assertEqual(why["L"], ("keep", "in LINKAGE SECTION"))

    def test_fixpoint_through_redefines(self):
        a = actions(prog(["       01 A PIC X(4).", "       01 B REDEFINES A PIC 9(4).",
                          "       01 C REDEFINES A PIC X(4)."],
                         "           DISPLAY C\n           STOP RUN."))
        self.assertEqual(a, {"A": None, "B": "comment", "C": None})

    def test_reference_from_own_subtree_does_not_count(self):
        a = actions(prog(["       01 G.", "          05 N PIC 9.",
                          "          05 E PIC X OCCURS 1 TO 5 DEPENDING ON N."]))
        self.assertEqual(a, {"G": "comment", "N": "comment", "E": "comment"})


class Rewrite(unittest.TestCase):
    def test_report_only_changes_nothing(self):
        d = tempfile.mkdtemp()
        try:
            p = os.path.join(d, "t.cbl")
            shutil.copy(TRICKY, p)
            with redirect_stdout(io.StringIO()):
                self.assertEqual(cobprune.main([p]), 0)
            self.assertEqual(read(p), read(TRICKY))
            self.assertFalse(os.path.exists(p + ".orig"))
        finally:
            shutil.rmtree(d)

    def test_apply_in_place_keeps_orig(self):
        d = tempfile.mkdtemp()
        try:
            p = os.path.join(d, "t.cbl")
            shutil.copy(TRICKY, p)
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                self.assertEqual(cobprune.main([p, "--apply"]), 0)
            self.assertEqual(read(p + ".orig"), read(TRICKY))
            self.assertIn("05 FILLER           PIC X(4) VALUE \"BBBB\".", read(p))
        finally:
            shutil.rmtree(d)

    def test_second_run_finds_nothing_more(self):
        new, _, _ = cobprune.prune(read(TRICKY))
        again, findings, _ = cobprune.prune(new)
        self.assertEqual(again, new)
        self.assertFalse([f for f in findings if f.action in ("comment", "filler")])

    def test_sequence_area_and_columns_73_80_survive(self):
        text = prog(["000100 01 D PIC 9.",
                     "000200 01 G.".ljust(72) + "IDENT001",
                     "000300    05 K PIC 9.".ljust(72) + "IDENT002",
                     "000400    05 U PIC 9.".ljust(72) + "IDENT003"],
                    "           DISPLAY K\n           STOP RUN.")
        new, _, _ = cobprune.prune(text, tag=False)
        lines = new.split("\n")
        self.assertIn("000100*01 D PIC 9.", lines)
        u = [l for l in lines if l.startswith("000400")][0]
        self.assertEqual(u[:72].rstrip(), "000400    05 FILLER PIC 9.")
        self.assertEqual(u[72:], "IDENT003")

    def test_short_name_without_room_is_kept(self):
        last = "          05 U PIC X(40) VALUE \"" + "Y" * 38 + "\"."
        self.assertEqual(len(last), 72)
        line = "       01 G.\n          05 K PIC 9.\n" + last
        text = prog(line.split("\n"), "           DISPLAY K\n           STOP RUN.")
        _, findings, _ = cobprune.prune(text)
        f = [f for f in findings if f.name == "U"][0]
        self.assertEqual((f.action, f.why), ("keep", "no room on the line for FILLER"))

    def test_crlf_kept(self):
        text = prog(["       01 D PIC 9."]).replace("\n", "\r\n")
        new, _, _ = cobprune.prune(text)
        self.assertNotIn("\n", new.replace("\r\n", ""))
        self.assertIn("      *01 D PIC 9.\r\n", new)

    def test_copy_refuses_apply_without_force(self):
        d = tempfile.mkdtemp()
        try:
            p = os.path.join(d, "t.cbl")
            with open(p, "w") as f:
                f.write(prog(["       01 D PIC 9.", "       COPY CUSTREC."]))
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                self.assertEqual(cobprune.main([p, "--apply"]), 2)
                self.assertEqual(cobprune.main([p, "--apply", "--force"]), 0)
        finally:
            shutil.rmtree(d)

    def test_free_format_refused(self):
        d = tempfile.mkdtemp()
        try:
            p = os.path.join(d, "t.cbl")
            with open(p, "w") as f:
                f.write(">>SOURCE FORMAT FREE\nIDENTIFICATION DIVISION.\n")
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                self.assertEqual(cobprune.main([p]), 2)
        finally:
            shutil.rmtree(d)


@unittest.skipUnless(HAVE_COBC, "GnuCOBOL (cobc) not installed")
class WithGnuCOBOL(unittest.TestCase):
    def test_tricky_behaves_the_same(self):
        text = read(TRICKY)
        new, _, _ = cobprune.prune(text)
        same, msg = cobprune.check(text, new, "tricky.cbl")
        self.assertTrue(same, msg)

    def test_examples_behave_the_same(self):
        ex = os.path.join(os.path.dirname(HERE), "examples")
        for name in sorted(os.listdir(ex)):
            if name.endswith(".cbl") and not name.endswith(".pruned.cbl"):
                text = read(os.path.join(ex, name))
                new, _, _ = cobprune.prune(text)
                same, msg = cobprune.check(text, new, name)
                self.assertTrue(same, name + ": " + msg)
                with open(os.path.join(ex, name[:-4] + ".pruned.cbl"),
                          encoding="latin-1", newline="") as f:
                    self.assertEqual(f.read(), new, name + ": stored .pruned.cbl is stale")


if __name__ == "__main__":
    unittest.main()
