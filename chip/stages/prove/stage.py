"""Prove: not written yet. docs/CHIP_STAGES.md says what goes here."""
from chipsuite.stages import program

TITLE = "Prove"
ORDER = 40
TOOL = "Yosys and SBY, with Z3"
SHOWS = "For each property, that it holds in every possible run, or the shortest run that breaks it."


def tools():
    return [program("yosys", "brew install yosys"), program("sby", "https://github.com/YosysHQ/sby", ("--version",)), program("z3", "brew install z3")]
