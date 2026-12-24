"""Timing and power: not written yet. docs/CHIP_STAGES.md says what goes here."""
from chipsuite.stages import program

TITLE = "Timing and power"
ORDER = 60
TOOL = "OpenSTA, which comes with OpenROAD"
SHOWS = "The fastest clock the gates allow, the slack of each path, and the power of a simulated run: estimates for a named process."


def tools():
    return [program("sta", "https://github.com/The-OpenROAD-Project/OpenSTA")]
