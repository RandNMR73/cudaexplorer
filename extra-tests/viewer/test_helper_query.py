"""sass-isa/viewer/server/corpus.py helper_query: which search patterns the helper tests on each instruction by itself."""
import re
from pathlib import Path

ISA = Path(__file__).resolve().parents[2] / "sass-isa"

CROSSING = ["[^,]+,", "[^#]*#|.", r"\W+R", r"\D", r"MOV\s+R", r"[\s,]+", "[[:space:]]", "[,[:space:]]*#", "[\t-~]+;", r"\n",
            r"\x0a", r"\P{L}+"]
FALLING_BACK = [".*#|.", "MOV|R.*#", "(.*#)?R", r"(?:\w+,)*#", "((.*#))?R", r"R(\.\w+){2}", r"R\d{1,3}|UR",
                "(.*[)])?.", "[A-M]?.?[N-Z0-9]?.?#|.", r"R\w+(\.reuse|\.\w+)?"]
JOINED = ["MOV", "LDG|STG", "(^| )IMAD(\\.| |$)", r"IMAD\.WIDE.* R\d+", r"IADD3 \w+(\.reuse)?, \w+(\.reuse)?, RZ", "R[0-9]+",
          r"\bUR\d\b", r"c\[0x0\]\[0x28\]", r"\S+", "^NOP$", r"\\", "", None]


def test_a_pattern_that_can_read_the_same_text_again_is_tested_line_by_line(monkeypatch):
    """The helper's joined scan skips a pattern with an inline flag, and (?-x) is one that changes nothing."""
    monkeypatch.syspath_prepend(str(ISA))
    from viewer.server.corpus import helper_query
    assert [helper_query(q) for q in CROSSING + FALLING_BACK] == ["(?-x)" + q for q in CROSSING + FALLING_BACK]
    assert [helper_query(q) for q in JOINED] == JOINED
    # what is left to the joined scan matches no line end
    assert [q for q in JOINED if q and re.search(q, "\n") and not re.search(q, "")] == []
