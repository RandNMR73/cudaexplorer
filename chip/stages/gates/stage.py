"""Gates: not written yet. docs/CHIP_STAGES.md says what goes here."""
from chipsuite.stages import program

TITLE = "Gates"
ORDER = 50
TOOL = "Yosys and a chip process's cell files"
SHOWS = "The cells the design becomes, their count and area for each block, and the slowest path back to its source lines."


def tools():
    return [program("yosys", "brew install yosys")]
