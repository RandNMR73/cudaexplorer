"""The chip design suite: a design is a folder of Verilog (folder.py), and each step from source to layout is a stage in chip/stages (stages.py).
docs/CHIP_SUITE.md is about using it, docs/CHIP_STAGES.md about adding a stage."""


class Refused(ValueError):
    """Something a person can put right, in a sentence. Anything else that is raised is a bug. `ask`, from asks(), says which field or stage puts it right: the page leads there,
    and the command line gets the words to type. So the sentence itself names neither."""

    def __init__(self, text="", ask=None):
        super().__init__(text + typed(ask))
        self.plain, self.ask = text, ask


def asks(option=None, value=None, why="", stage=None, always="") -> dict:
    """What puts a refusal or a message right. An option of this stage, or of `stage`; with a `value` that would do and `why` that one, which is only a suggestion. `stage` alone: that stage has to
    run first. `always` is the field of chip.json that says it for good."""
    return {k: v for k, v in {"option": option, "value": value, "why": why, "stage": stage, "always": always}.items() if v not in (None, "")}


def typed(ask) -> str:
    """The same for the command line."""
    if not ask or "option" not in ask:
        return ""
    value = ask.get("value", "NAME" if ask["option"] in ("top", "block") else "...")
    out = f" Run {ask['stage'].capitalize()} with {ask['option']}={value}" if "stage" in ask else f" Give {ask['option']}={value}"
    return out + (f" ({ask['why']})" if "why" in ask else "") + (f", or {ask['always']} in chip.json" if "always" in ask else "") + "."
