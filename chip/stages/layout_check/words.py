"""A process's rule in plain words. The deck gives each rule a name and a short description of its own; the sentences here are made from its kind, its layers and its number."""
import re

METAL = {"li": "li1", "m1": "met1", "m2": "met2", "m3": "met3", "m4": "met4", "m5": "met5"}
CUT = {"mcon": "the contact between li1 and met1", "ct": "the contact between li1 and met1", "via": "the via between met1 and met2", "via2": "the via between met2 and met3", "via3": "the via between met3 and met4",
       "via4": "the via between met4 and met5", "licon": "the contact down to a transistor", "pad": "the opening for a bond wire", "nsm": "the seal over the chip", "poly": "a transistor's gate layer (poly)",
       "nwell": "the well under the p transistors", "diff": "a transistor's active area", "tap": "a contact to the well or the substrate"}
KINDS = (                                                               # what a description says, and the sentence: {a} and {b} are layers, {n} is the number
    (r"min(?:\.|imum)? ?3um\.?\w* spacing (?P<a>\w+)", "Wide metal needs more room: {a} is closer than {n} to a piece of {a} that is 3 µm wide or more"),
    (r"(?:min\.?|minimum/maximum|exact)(?: \w+)? width of (?P<a>[\w ]+?)(?: in areaid\.\w+)?$", "A piece of {a} hasn't the width it must have: {n}"),
    (r"min\.? (?P<a>\w+) width", "{a} is narrower than {n}"),
    (r"min\.? (?P<a>\w+) holes? area", "A hole in {a} is smaller than {n}"),
    (r"min\.? (?:(?P<a>\w+) area|area of (?P<b>\w+))", "A piece of {a} is too small: its area is less than {n}. It could come loose while the chip is made"),
    (r"min\.? (?P<a>\w+) spacing to (?P<b>\w+)", "{a} is closer than {n} to {b}"),
    (r"min\.? (?:(?P<a>\w+) spacing|(?:\w+ )?spacing between (?P<b>(?!two\b)\w+))", "Two pieces of {a} are closer than {n}, and could touch"),
    (r"min\.? (?P<a>\w+) enclosure of (?:[\d.]+um )?(?P<b>\w+).*2 opposite edges", "{a} doesn't reach {n} past {b} on two opposite sides"),
    (r"min\.? (?P<a>\w+) enclosure of (?:[\d.]+um )?(?P<b>\w+)", "{a} doesn't reach {n} past {b} on every side"),
    (r"(?P<a>\w+) must enclose (?:all )?(?P<b>\w+)", "{b} isn't covered by {a}, so the two layers may not be joined"),
    (r"(?P<b>\w+) (?:should|must be) covered by (?P<a>\w+)", "{b} isn't covered by {a}, so the two layers may not be joined"),
    (r"(?P<a>\w+) must be inside (?P<b>\w+)", "{a} reaches outside {b}, so the two layers may not be joined"),
    (r"offgrid vertex on (?P<a>[\w.]+)", "A corner of {a} isn't on the grid that the process can draw"),
    (r"non (?P<n>\d+) degree angle (?P<a>[\w.]+)", "An edge of {a} runs at an angle that isn't allowed"),
    (r"(?P<a>\w+) may not bend", "{a} may only run straight, and this piece has a bend"),
)


def layer(name) -> str:
    return METAL.get(name) or CUT.get(name) or name


def plain(rule, about) -> tuple:
    """(a sentence, whether it is ours). Where no kind fits, the deck's own words are given as they are."""
    said = re.sub(r"\s+", " ", about.split(" : ", 1)[1] if " : " in about else about).strip()
    what, _, number = said.partition(" : ")
    what = what.strip(" :")
    for kind, sentence in KINDS:
        m = re.search(kind, what, re.I)
        if m:
            got = m.groupdict()
            a, b = got.get("a") or got.get("b") or "", got.get("b") or ""
            n = re.sub(r"(?<=\d)\s*(nm|um)(2|²)?", lambda q: f" {'nm' if q[1] == 'nm' else 'µm'}{'²' if q[2] else ''}", number.strip()) or got.get("n") or ""
            if "{n}" in sentence and not n:
                break
            out = sentence.format(a=layer(a), b=layer(b), n=n)
            return out[0].upper() + out[1:] if out.startswith(("a ", "the ")) else out, True
    return f"The rule says: {said}", False


def wires_of(rule) -> str:
    """The layer, as the layout calls it, of the wires that a rule is about, or "" when it is about something else."""
    head = rule.split(".")[0].split("_")[0]
    return METAL.get(head, head if re.fullmatch(r"M\d+", head) else "")
