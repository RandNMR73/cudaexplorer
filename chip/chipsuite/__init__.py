"""The chip design suite: a design is a folder of Verilog (folder.py), and each step from source to layout is a stage in chip/stages (stages.py).
docs/CHIP_SUITE.md is about using it, docs/CHIP_STAGES.md about adding a stage."""


class Refused(ValueError):
    """Something a person can put right, in a sentence. Anything else that is raised is a bug."""
