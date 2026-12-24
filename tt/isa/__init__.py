"""The Tensix instruction atlas: what facts.json holds, and words to fields and back."""
import functools
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent


@functools.cache
def facts():
    return json.loads((HERE / "facts.json").read_text())


def fields(chip, name):
    """The fields to edit. The docs' come first, since ttsim leaves out those of instructions it doesn't have."""
    c = facts()["instructions"][name]["chips"][chip]
    if c is None:
        raise ValueError(f"{chip} has no {name}.")
    docs = c["encodings"]["docs"]
    return [{"name": f["name"], "opcode": f["opcode"], "fields": f["fields"]} for f in docs] or \
        [{"name": n, "opcode": o, "fields": c["encodings"]["ttsim"]} for n, o in zip(c["macros"] or [name], c["opcodes"])]


def encode(chip, name, values, form=0):
    """The 32-bit word for named field values. Fields left out are 0, or their fixed value."""
    f = fields(chip, name)[form]
    known = {x["name"] for x in f["fields"] if "value" not in x}
    if set(values) - known:
        raise ValueError(f"{name} has no {', '.join(sorted(set(values) - known))}. It has {', '.join(sorted(known)) or 'no fields'}.")
    word = f["opcode"] << 24
    for x in f["fields"]:
        v = x.get("value", values.get(x["name"], 0))
        if not 0 <= v < 1 << x["width"]:
            raise ValueError(f"{x['name']} takes 0 to {(1 << x['width']) - 1}.")
        word |= v << x["low"]
    return word


def decode(chip, word):
    """Every reading of a word: [(name, form, {field: value}, bits no field names)]. More than one where a mode gives bits another meaning."""
    out = []
    for name, x in facts()["instructions"].items():
        if x["chips"][chip] is None or word >> 24 not in x["chips"][chip]["opcodes"]:
            continue
        for i, f in enumerate(fields(chip, name)):
            if f["opcode"] != word >> 24:
                continue
            take = {x["name"]: word >> x["low"] & (1 << x["width"]) - 1 for x in f["fields"]}
            if any(x.get("value", take[x["name"]]) != take[x["name"]] for x in f["fields"]):
                continue
            named = sum((1 << x["width"]) - 1 << x["low"] for x in f["fields"])
            out.append((name, i, {x["name"]: take[x["name"]] for x in f["fields"] if "value" not in x}, word & 0xFFFFFF & ~named))
    return out
