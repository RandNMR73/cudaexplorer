"""Turns a day's usage events into one invoice total per customer: python3 billing.py [SEED]"""
import copy
import random
import sys

PLANS = {
    "free": {"rate": 0, "included": 100, "regions": {"eu": 100, "us": 100, "asia": 120}, "discounts": [{"from": 0, "off": 0}]},
    "team": {"rate": 3, "included": 1000, "regions": {"eu": 100, "us": 95, "asia": 110}, "discounts": [{"from": 0, "off": 0}, {"from": 5000, "off": 5}]},
    "firm": {"rate": 2, "included": 5000, "regions": {"eu": 98, "us": 90, "asia": 105}, "discounts": [{"from": 0, "off": 0}, {"from": 5000, "off": 8}, {"from": 20000, "off": 12}]},
}
REGIONS = ["eu", "us", "asia"]


def events(seed, n):
    r = random.Random(seed)
    for _ in range(n):
        who = r.randrange(400)
        yield f"{who},{list(PLANS)[who % 3]},{REGIONS[r.randrange(3)]},{r.randrange(1, 900)}"


def parse(line):
    who, plan, region, units = line.split(",")
    return int(who), plan, region, int(units)


def terms(plan, region):
    """The plan's terms, adjusted for a region."""
    t = copy.deepcopy(PLANS[plan])
    t["rate"] = t["rate"] * t["regions"][region]
    return t


def discount(steps, units):
    best = 0
    for step in steps:
        for other in steps:
            if units >= step["from"] and step["off"] >= other["off"]:
                best = max(best, step["off"])
    return best


def invoices(lines):
    used, owed = {}, {}
    for line in lines:
        who, plan, region, units = parse(line)
        t = terms(plan, region)
        before = used.get(who, 0)
        used[who] = before + units
        paid = max(0, used[who] - max(before, t["included"]))
        owed[who] = owed.get(who, 0) + paid * t["rate"] * (100 - discount(t["discounts"], used[who]))
    return owed


owed = invoices(events(int(sys.argv[1]) if len(sys.argv) > 1 else 1, 60_000))
for who in sorted(owed):
    print(who, owed[who])
