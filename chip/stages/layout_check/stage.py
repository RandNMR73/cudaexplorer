"""Layout checks: not written yet. docs/CHIP_STAGES.md says what goes here."""
from chipsuite.stages import OWN, Tool

TITLE = "Layout checks"
ORDER = 80
TOOL = "KLayout's Python package"
SHOWS = "Each place where the layout breaks a rule of the process, and whether its wiring is the same circuit as the gates."


def tools():
    here = next(iter((OWN / "klayout").glob("lib/python*/site-packages/klayout")), None)          # with a Python of its own: OWN/klayout/bin/python
    return [Tool("klayout", str(here) if here else None, "", "pip install klayout, into a Python environment at ~/.local/share/chip-tools/klayout")]
