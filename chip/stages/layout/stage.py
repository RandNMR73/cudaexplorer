"""Layout: not written yet. docs/CHIP_STAGES.md says what goes here."""
from chipsuite.stages import program

TITLE = "Layout"
ORDER = 70
TOOL = "OpenROAD"
SHOWS = "The floorplan, where each cell sits, the clock tree, the wires, and where they are crowded."


def tools():
    return [program("openroad", "https://github.com/The-OpenROAD-Project/OpenROAD", ("-version",))]
