"""Layout checks: not written yet. docs/CHIP_STAGES.md says what goes here."""
import importlib.util

from chipsuite.stages import Tool

TITLE = "Layout checks"
ORDER = 80
TOOL = "KLayout's Python package"
SHOWS = "Each place where the layout breaks a rule of the process, and whether its wiring is the same circuit as the gates."


def tools():
    spec = importlib.util.find_spec("klayout")                          # finds it without loading it
    return [Tool("klayout", spec.submodule_search_locations[0] if spec and spec.submodule_search_locations else None, "", "pip install klayout")]
