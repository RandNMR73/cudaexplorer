"""The AMD instruction data: what facts.json holds. build.py says how it was made."""
import functools
import json
from pathlib import Path


@functools.cache
def facts():
    """{llvm, chips, instructions: {name: {kind, chips: {chip: {forms: [[encoding, operands, bytes]], latency}}}}, alias, unreached}.

    `latency` is cycles in LLVM's scheduling table, or None: a model, never a measurement. `alias` maps each chip's older names to today's.
    `unreached` lists names the assembler has for a chip and no operands were found for."""
    return json.loads((Path(__file__).resolve().parent / "facts.json").read_text())


def look(chip, name):
    """What is known of an instruction on a chip, by any of its names, or None."""
    f = facts()
    name = f["alias"][chip].get(name, name)
    got = f["instructions"].get(name, {}).get("chips", {}).get(chip)
    return got and {"name": name, "kind": f["instructions"][name]["kind"], **got}
