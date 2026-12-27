"""Untrusted COBOL must not make the parser expand or backtrack without bound."""
import time

from app.pipeline.cobol_syntax import _picture
from app.pipeline.extraction import extract


def test_huge_repeats_and_floating_signs_are_cheap():
    started = time.monotonic()
    assert _picture("9(9999)" * 2000)[0] == "other"
    assert _picture("+" * 999 + "X")[0] == "other"
    assert _picture("++++9.99") == ("edited", True, 4, 2)
    assert _picture("+9")[0] != "edited" or _picture("+9")[2] == 1
    assert time.monotonic() - started < 5


def test_items_that_reuse_each_other_do_not_expand_exponentially():
    names = [f"WS-V{n}" for n in range(6)]
    steps = "".join(f"    COMPUTE {b} = " + " + ".join([a] * 40) + "\n" for a, b in zip(names, names[1:]))
    source = ("IDENTIFICATION DIVISION.\nPROGRAM-ID. BOMB.\nDATA DIVISION.\nWORKING-STORAGE SECTION.\n"
              "01 WS-LINE PIC X(20).\n" + "".join(f"01 {n} PIC 9(9).\n" for n in names)
              + "PROCEDURE DIVISION.\n    ACCEPT WS-LINE\n    COMPUTE WS-V0 = FUNCTION NUMVAL(WS-LINE)\n"
              + steps + "    DISPLAY WS-V5\n    STOP RUN.\n")
    started = time.monotonic()
    extract(source)
    assert time.monotonic() - started < 10
