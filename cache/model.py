"""One cache simulator for every chip: which level answers each access, and why the ones that miss do.

    run(memory, accesses, enter=None, regions=(), coherent=True, buckets=64) -> dict

`memory` is the list in a chip's file (cache/FORMAT.md). `accesses` gives (time, unit, address, bytes, "r"|"w"|"a", site) in the order they happen; a unit
is a core, a wave or a warp, "a" an atomic. Nothing here knows a chip by name. All of it is modelled, also when the addresses were measured.

Why a miss happened, asked in this order:
  first      this cache never had the line (or sector)
  taken      another unit wrote to the line, so it was thrown out here
  pushed     an inclusive level below dropped it, so this one had to
  conflict   a cache of the same size that could put any line anywhere, and drops the one unused longest, would still have it
  capacity   that cache wouldn't have it either
"""
from __future__ import annotations

import random
import re
from bisect import bisect_right
from collections import OrderedDict

REASONS = ("first", "taken", "pushed", "conflict", "capacity")
SCALE = {"b": 1, "byte": 1, "bytes": 1, "kb": 1 << 10, "kib": 1 << 10, "mb": 1 << 20, "mib": 1 << 20, "gb": 1 << 30, "gib": 1 << 30}
STORES = ("cache", "tlb", "buffer")                         # what can miss. The rest (scratchpad, main) always answers


class Refused(ValueError):
    """The memory can't be simulated as it is described. The text says why."""


def value(level, name, default=None):
    """A field's value, whether it is written plainly or as {"value", "unit", "kind", "source"}. Bytes for sizes."""
    x = level.get(name)
    if not isinstance(x, dict):
        return default if x is None else x
    v = x.get("value")
    if v is None:
        return default
    return v * SCALE.get(str(x.get("unit", "")).lower(), 1) if isinstance(v, (int, float)) and not isinstance(v, bool) else v


def shape(level):
    """{"line", "sets", "ways", "sector", "size", "guessed"} of a cache, or None when too little is known. A TLB's size may be given in pages."""
    line, size, ways, sets = (value(level, k) for k in ("line", "size", "ways", "sets"))
    if isinstance(level.get("size"), dict) and str(level["size"].get("unit", "")).lower() in ("pages", "entries", "lines") and size and line:
        size *= line
    whole = lambda x: isinstance(x, (int, float)) and not isinstance(x, bool) and x == int(x) and x > 0  # noqa: E731
    if not whole(line):
        return None
    line, guessed = int(line), False
    if isinstance(ways, str) and re.match(r"full", ways, re.I):
        ways, sets = None, 1
    if not whole(size):
        if not (whole(ways) and whole(sets)):
            return None
        size = line * ways * sets
    lines = int(size) // line
    if whole(ways) and not whole(sets):
        sets = lines / ways
    elif whole(sets) and not whole(ways):
        ways = lines / sets
    elif not whole(ways):
        ways, sets, guessed = lines, 1, True                # no ways known: any line anywhere, so no conflict can show
    if not (whole(ways) and whole(sets)) or int(ways) * int(sets) != lines:
        raise Refused(f"{level.get('id')}: {size:,} bytes in lines of {line} aren't {sets:g} sets of {ways:g} ways.")
    sector = value(level, "sector") or line
    if not whole(sector) or line % int(sector):
        raise Refused(f"{level.get('id')}: a line of {line} bytes can't have sectors of {sector}.")
    return {"line": line, "sets": int(sets), "ways": int(ways), "sector": int(sector), "size": lines * line, "guessed": guessed}


def _yes(x, *words):
    return x is True or isinstance(x, str) and x.lower() in words


class _Tally:
    """Counts for one level, site or region."""
    __slots__ = ("accesses", "hits", "reasons", "passed", "apart")

    def __init__(self):
        self.accesses = self.hits = self.passed = self.apart = 0
        self.reasons = dict.fromkeys(REASONS, 0)

    def out(self):
        return {"accesses": self.accesses, "hits": self.hits, "misses": sum(self.reasons.values()), "reasons": dict(self.reasons), "passed": self.passed, "false_sharing": self.apart}


class _Level:
    """One entry of `memory`, with all its instances."""

    def __init__(self, spec, regions, buckets):
        self.id, self.kind, self.spec = spec["id"], spec.get("kind", "cache"), spec
        s = shape(spec) if self.kind in STORES else None
        self.real, self.shape = s is not None, s
        self.count, self.shared = value(spec, "count"), value(spec, "shared_by")
        self.next, self.above = None, []
        self.all, self.sites, self.regions = _Tally(), {}, [_Tally() for _ in range(regions + 1)]
        self.fetched = self.used = self.read = self.written = self.evictions = self.thrown = self.lucky = self.upgrades = self.near = 0
        self.instances, self.where, self.taken, self.pushed = {}, {}, {}, {}
        self.held = [0] * (regions + 1)
        if not s:
            return
        self.line, self.sets, self.ways, self.sector = s["line"], s["sets"], s["ways"], s["sector"]
        self.per = self.line // self.sector
        self.whole = (1 << self.per) - 1
        self.through = _yes(value(spec, "write"), "through", "write-through") or self.kind == "tlb"
        keep = value(spec, "allocate")
        self.keeps = not (keep is False or isinstance(keep, str) and re.match(r"(read|no|none)\b", keep, re.I))
        inc = value(spec, "inclusive")
        self.inclusive, self.exclusive = _yes(inc, "inclusive", "yes"), isinstance(inc, str) and inc.lower() in ("exclusive", "victim")
        policy = str(value(spec, "replacement") or "").lower()
        self.ever = False                                     # whether it dropped a line at all, in the call that fills it too
        self.known = bool(re.search(r"lru|fifo|random|round", policy))
        self.policy = "plru" if re.search(r"p(seudo)?-?\s?lru|tree", policy) and not self.ways & (self.ways - 1) and self.ways > 1 else "fifo" if re.search("fifo|round", policy) else "random" if "random" in policy else "lru"
        self.by_set = {"accesses": [0] * self.sets, "misses": [0] * self.sets, "conflict": [0] * self.sets}
        self.full = self.sets == 1 and (self.policy == "lru" or s["guessed"])    # it is its own comparison, or nobody knows how lines are placed

    def clear(self):
        """Forget the counts, and keep what is held."""
        self.all, self.sites, self.regions = _Tally(), {}, [_Tally() for _ in self.regions]
        self.fetched = self.used = self.read = self.written = self.evictions = self.thrown = self.lucky = self.upgrades = self.near = 0
        if self.real:
            self.by_set = {k: [0] * self.sets for k in self.by_set}
            for box in self.instances.values():
                for way in box.sets:
                    for e in way.values():
                        e[2] = 0

    def index(self, core):
        if self.count == 1 or self.kind == "main":
            return 0
        return core // int(self.shared) if isinstance(self.shared, (int, float)) and self.shared else core

    def at(self, i):
        if i not in self.instances:
            self.instances[i] = _Instance(self, i)
        return self.instances[i]


class _Instance:
    def __init__(self, level, i):
        self.i = i
        self.sets = [OrderedDict() for _ in range(level.sets)]   # ordered: taking the oldest out of a plain dict gets slower with every one taken
        # line -> [valid sectors, dirty bytes, used bytes, region, way]; the one to drop comes first
        self.shadow = OrderedDict()                          # the same size, any line anywhere: line -> valid sectors
        self.seen = {}                                       # line -> sectors it ever had
        self.tree = [0] * level.sets if level.policy == "plru" else None
        self.drawn = [[] for _ in range(level.sets)] if level.policy == "random" else None    # the lines of each set in a list, to draw one from


def _spread(mask, sector):
    """Sectors to bytes."""
    if mask == 1:
        return (1 << sector) - 1
    out, one, i = 0, (1 << sector) - 1, 0
    while mask:
        if mask & 1:
            out |= one << i
        mask >>= 1
        i += sector
    return out


def _ones(x):
    return bin(x).count("1")


class _Sim:
    def __init__(self, memory, enter, regions, coherent, buckets):
        self.regions = sorted((int(lo), int(hi), name) for name, lo, hi in regions)
        self.starts, self.order = [r[0] for r in self.regions], [r[2] for r in self.regions]
        ids = [m["id"] for m in memory]
        if len(set(ids)) != len(ids):
            raise Refused("Two levels have the same id.")
        self.levels = {m["id"]: _Level(m, len(regions), buckets) for m in memory}
        for m in memory:
            to = m.get("next")
            if to is None:
                continue
            if to not in self.levels:
                raise Refused(f"{m['id']}: its next level, {to}, isn't in the list.")
            self.levels[m["id"]].next = self.levels[to]
            self.levels[to].above.append(self.levels[m["id"]])
        for x in self.levels.values():
            seen, y = set(), x
            while y:
                if y.id in seen:
                    raise Refused(f"{x.id}: its next levels go round in a circle.")
                seen.add(y.id)
                y = y.next
            if x.real and x.exclusive and (x.per > 1 or any(a.real and (a.line != x.line or a.per > 1) for a in x.above)):
                raise Refused(f"{x.id}: a level that lives from what the one above drops needs whole lines of the same size as that one's.")
        self.deep = False
        self.coherent, self.enter, self.chains, self.rng = coherent, enter, {}, random.Random(1)
        data = [x for x in self.levels.values() if x.kind != "tlb" and value(x.spec, "holds") != "instructions"]
        self.data = [x for x in data if x.real]
        self.tops = [x for x in data if not any(a in data for a in x.above)]
        self.tlbs = [x for x in self.levels.values() if x.kind == "tlb" and x.real and value(x.spec, "holds") != "instructions"]
        self.tlb_tops = [x for x in self.tlbs if not any(a in self.tlbs for a in x.above)]
        if not self.tops:
            raise Refused("No level holds data.")

    # ------------------------------------------------ where a unit goes in

    def chain(self, unit):
        if unit in self.chains:
            return self.chains[unit]
        core, to = (int(unit) if isinstance(unit, int) or str(unit).isdigit() else len(self.chains)), self.enter
        if isinstance(to, dict):
            to = to.get(unit)
        if isinstance(to, (tuple, list)):
            to, core = to
        if to is None:
            if len(self.tops) > 1:
                raise Refused("This chip has more than one way into its memory: say which with enter, one of " + ", ".join(x.id for x in self.tops) + ".")
            to = self.tops[0].id
        if to not in self.levels:
            raise Refused(f"There is no level {to}.")
        path, x = [], self.levels[to]
        while x:
            if x.real or x.kind not in STORES:
                path.append((x, x.at(x.index(core)) if x.real else None))
            x = x.next
        below = [l.id for l, _ in path]
        tlb, y = [], next((t for t in self.tlb_tops if value(t.spec, "for") in (to, *below)), None) or next((t for t in self.tlb_tops if value(t.spec, "for") is None), None)
        while y:
            if y.real and y.kind == "tlb":
                tlb.append((y, y.at(y.index(core))))
            y = y.next
        self.chains[unit] = path, tlb
        return self.chains[unit]

    def region(self, address):
        i = bisect_right(self.starts, address) - 1
        return i if i >= 0 and address < self.regions[i][1] else len(self.regions)

    # ------------------------------------------------ one request to one level

    def ask(self, path, k, address, size, write, site, region):
        """`size` bytes from level k of the path, and on from there what it doesn't have. Gives back bytes that come up dirty (from an exclusive level)."""
        if k >= len(path):
            return 0
        level, box = path[k]
        if box is None:                                     # memory, or plain SRAM: always there
            self.deep = True
            for t in self.tallies(level, site, region):
                t.accesses += 1
                t.hits += 1
            if write:
                level.written += size
            else:
                level.read += size
            return 0
        up, end, L = 0, address + size, level.line
        while address < end:
            line = address // L
            part = min(end, (line + 1) * L) - address
            up |= self.touch(path, k, level, box, line, address - line * L, part, write, site, region)
            address += part
        return up

    @staticmethod
    def tallies(level, site, region):
        t = level.sites.get(site)
        if t is None:
            t = level.sites[site] = _Tally()
        return level.all, t, level.regions[region]

    def touch(self, path, k, level, box, line, offset, size, write, site, region):
        n = line % level.sets
        way, bytes_ = box.sets[n], ((1 << size) - 1) << offset
        need = level.whole if level.per == 1 else ((1 << ((offset + size - 1) // level.sector + 1)) - 1) & ~((1 << offset // level.sector) - 1)
        entry, tallies = way.get(line), self.tallies(level, site, region)
        for t in tallies:
            t.accesses += 1
        level.by_set["accesses"][n] += 1
        there = box.shadow.get(line, 0) if not level.full else 0
        lack = need & ~entry[0] if entry else need
        if not lack:
            for t in tallies:
                t.hits += 1
            if not level.full and need & ~there:
                level.lucky += 1
            entry[2] |= bytes_
            if level.policy == "lru":
                way.move_to_end(line)
            elif level.policy == "plru":
                self.point(level, box, n, entry[4])
            if level.exclusive and k:                       # it moves up
                self.shade(level, box, line, 0, gone=True)
                return self.leave(level, box, n, line, 0)
            self.shade(level, box, line, need)
            if write:
                self.store(path, k, level, entry, line, offset, size, bytes_, site, region)
            return 0
        if write and not level.keeps and not entry:         # it doesn't keep what is only written
            for t in tallies:
                t.passed += 1
            level.written += size
            if k + 1 < len(path):
                self.ask(path, k + 1, line * level.line + offset, size, True, site, region)
            return 0
        lost = level.taken.get(line)
        why = self.reason(level, box, line, lack, lost, there)
        apart = why == "taken" and not lost[box.i] & bytes_
        for t in tallies:
            t.reasons[why] += 1
            t.apart += apart
        level.by_set["misses"][n] += 1
        level.by_set["conflict"][n] += why == "conflict"
        if lost and box.i in lost:
            del lost[box.i]
        if level.pushed:
            level.pushed.get(box.i, set()).discard(line)
        dirty = 0
        if k + 1 < len(path):                               # fetch what is lacking, in runs of sectors
            i = 0
            while lack >> i:
                if lack >> i & 1:
                    j = i
                    while lack >> j & 1:
                        j += 1
                    got = self.ask(path, k + 1, line * level.line + i * level.sector, (j - i) * level.sector, False, site, region)
                    if got:
                        dirty |= got
                    i = j
                i += 1
        count = _ones(lack) * level.sector
        level.fetched += count
        level.read += count
        if level.exclusive and k:                           # it only passes by, and comes back when the level above drops it
            level.used += min(count, size)
            box.seen[line] = box.seen.get(line, 0) | lack
            return 0
        entry = way.get(line)                               # an inclusive level below may have dropped it meanwhile
        if entry:
            entry[0] |= lack
            entry[1] |= dirty
            entry[2] |= bytes_
            if level.policy == "lru":
                way.move_to_end(line)
        else:
            entry = self.place(path, k, level, box, n, line, lack, dirty, region)
            entry[2] = bytes_
        box.seen[line] = box.seen.get(line, 0) | lack
        self.shade(level, box, line, lack | need)
        if write:
            self.store(path, k, level, entry, line, offset, size, bytes_, site, region)
        return 0

    @staticmethod
    def reason(level, box, line, lack, lost, there):
        if lack & ~box.seen.get(line, 0):
            return "first"
        if lost and box.i in lost:
            return "taken"
        if level.pushed and line in level.pushed.get(box.i, ()):
            return "pushed"
        return "capacity" if lack & ~there else "conflict"

    def store(self, path, k, level, entry, line, offset, size, bytes_, site, region):
        if level.through:
            level.written += size
            if level.kind != "tlb" and k + 1 < len(path):
                self.ask(path, k + 1, line * level.line + offset, size, True, site, region)
        else:
            entry[1] |= bytes_

    # ------------------------------------------------ coming and going

    def shade(self, level, box, line, sectors, gone=False):
        """The comparison cache sees the same: any line anywhere, the one unused longest goes."""
        if level.full:
            return
        s = box.shadow
        old = s.pop(line, 0)
        if gone:
            return
        s[line] = old | sectors
        if len(s) > level.sets * level.ways:
            del s[next(iter(s))]

    @staticmethod
    def point(level, box, n, way):
        """Tree pseudo-LRU: every node on the way to `way` points to the other side."""
        t, node, span = box.tree[n], 1, level.ways
        while span > 1:
            span //= 2
            right = way & span
            t = t & ~(1 << node) if right else t | 1 << node
            node = node * 2 + (1 if right else 0)
        box.tree[n] = t

    def victim(self, level, box, n):
        way = box.sets[n]
        if level.policy == "random":
            return box.drawn[n][int(self.rng.random() * len(box.drawn[n]))]
        if level.policy == "plru":
            node, span, at = 1, level.ways, 0
            while span > 1:
                span //= 2
                right = box.tree[n] >> node & 1
                at |= span if right else 0
                node = node * 2 + right
            return next(x for x, e in way.items() if e[4] == at)
        return next(iter(way))

    def place(self, path, k, level, box, n, line, sectors, dirty, region):
        way, slot = box.sets[n], None
        if len(way) >= level.ways:
            old = self.victim(level, box, n)
            slot = way[old][4]
            level.evictions += 1
            level.ever = True
            self.drop(path, k, level, box, n, old)
        if level.policy == "plru":
            if slot is None:
                slot = next(i for i in range(level.ways) if all(e[4] != i for e in way.values()))
            self.point(level, box, n, slot)
        if level.policy == "random":
            slot = len(box.drawn[n])
            box.drawn[n].append(line)
        entry = way[line] = [sectors, dirty, 0, region, slot]
        level.where.setdefault(line, set()).add(box.i)
        level.held[region] += 1
        return entry

    def leave(self, level, box, n, line, keep=None):
        """Takes a line out; gives back its dirty bytes."""
        entry = box.sets[n].pop(line)
        if level.policy == "random":                         # the last of the list takes its place
            last = box.drawn[n].pop()
            if last != line:
                box.drawn[n][entry[4]] = last
                box.sets[n][last][4] = entry[4]
        level.where[line].discard(box.i)
        level.held[entry[3]] -= 1
        level.used += _ones(entry[2])
        return entry[1]

    def drop(self, path, k, level, box, n, line):
        """Out it goes: written back if it changed, and handed on if the level below lives from what this one drops."""
        entry = box.sets[n][line]
        valid, region = entry[0], entry[3]
        dirty = self.leave(level, box, n, line)
        if level.inclusive:
            dirty |= self.push(level, box, line)
        if k + 1 < len(path):
            below = path[k + 1][0]
            if dirty or below.real and below.exclusive:
                self.put(path, k + 1, line * level.line, level, valid, dirty, region)
        if dirty:
            level.written += self.moved(level, dirty)

    @staticmethod
    def moved(level, dirty):
        """Bytes a write-back moves: whole sectors."""
        one, n = (1 << level.sector) - 1, 0
        while dirty:
            n += level.sector if dirty & one else 0
            dirty >>= level.sector
        return n

    def push(self, level, box, line):
        """An inclusive level lost a line: every copy above it goes too."""
        lo, hi, dirty = line * level.line, (line + 1) * level.line, 0
        todo = list(level.above)
        while todo:
            x = todo.pop()
            todo += x.above
            if not x.real or x.kind == "tlb":
                continue
            for u in range(lo // x.line, (hi - 1) // x.line + 1):
                for i in list(x.where.get(u, ())):
                    if self.under(x, i, level) != box.i:
                        continue
                    inst = x.instances[i]
                    dirty |= self.shift(self.leave(x, inst, u % x.sets, u), u * x.line - lo)
                    self.shade(x, inst, u, 0, gone=True)
                    x.pushed.setdefault(i, set()).add(u)
        return dirty

    @staticmethod
    def under(x, i, level):
        """Which instance of `level` lies below instance i of x."""
        core = i * int(x.shared) if isinstance(x.shared, (int, float)) and x.shared else i
        return level.index(core)

    @staticmethod
    def shift(mask, by):
        return mask << by if by >= 0 else mask >> -by

    def put(self, path, k, address, above, valid, dirty, region):
        """What the level above drops arrives here. It isn't an access of the program's, so it changes what is held and not the counts."""
        level, box = path[k]
        if box is None:
            level.written += self.moved(above, dirty)
            return
        here, end = _spread(valid, above.sector), address + above.line
        a = address
        while a < end:
            line, offset = a // level.line, a % level.line
            part = min(end - a, level.line - offset)
            m, cut = (1 << part) - 1, a - address
            has, new = (here >> cut & m) << offset, (dirty >> cut & m) << offset
            a += part
            if not (has if level.exclusive else new):
                continue
            n, sectors = line % level.sets, 0
            for i in range(level.per):
                if (has | new) >> i * level.sector & ((1 << level.sector) - 1):
                    sectors |= 1 << i
            entry = box.sets[n].get(line)
            if not entry and not level.keeps and not level.exclusive:
                level.written += _ones(new)
                if k + 1 < len(path):
                    self.put(path, k + 1, line * level.line, level, sectors, new, region)
                continue
            if entry:
                entry[0] |= sectors
                if level.policy == "lru":
                    box.sets[n].move_to_end(line)
            else:
                entry = self.place(path, k, level, box, n, line, sectors, 0, region)
            self.shade(level, box, line, sectors)
            box.seen[line] = box.seen.get(line, 0) | sectors
            if level.through:
                level.written += self.moved(level, new)
                if new and k + 1 < len(path):
                    self.put(path, k + 1, line * level.line, level, sectors, new, region)
            else:
                entry[1] |= new

    # ------------------------------------------------ other units

    def others(self, path, address, size, write):
        """Before unit's access: a write throws the line out of every cache that isn't on its way; a read has a changed copy written back first."""
        mine = {level.id: box.i for level, box in path if box}
        for level in self.data:
            if value(level.spec, "coherent") is False or not level.where:
                continue
            for line in range(address // level.line, (address + size - 1) // level.line + 1):
                lo = max(address, line * level.line)
                bytes_ = ((1 << min(address + size, (line + 1) * level.line) - lo) - 1) << lo - line * level.line
                if write and line in level.taken:
                    for i in level.taken[line]:
                        if i != mine.get(level.id):
                            level.taken[line][i] |= bytes_
                there = level.where.get(line)
                if not there or len(there) == 1 and mine.get(level.id) in there:
                    continue
                n = line % level.sets
                for i in [i for i in there if i != mine.get(level.id)]:
                    box = level.instances[i]
                    entry = box.sets[n][line]
                    if not write and not entry[1]:
                        continue
                    way = self.down(level, i)
                    region, valid = entry[3], entry[0]
                    dirty, entry[1] = entry[1], 0
                    if write:
                        self.leave(level, box, n, line)
                        self.shade(level, box, line, 0, gone=True)
                        level.taken.setdefault(line, {})[i] = bytes_
                        level.thrown += 1
                    if dirty:
                        level.written += self.moved(level, dirty)
                        if len(way) > 1:
                            self.put(way, 1, line * level.line, level, valid, dirty, region)
                if write and mine.get(level.id) in there:
                    level.upgrades += 1

    def down(self, level, i):
        core, path, x = i * int(level.shared) if isinstance(level.shared, (int, float)) and level.shared else i, [], level
        while x:
            if x.real or x.kind not in STORES:
                path.append((x, x.at(x.index(core)) if x.real else None))
            x = x.next
        return path


def run(memory, accesses, enter=None, regions=(), coherent=True, buckets=64, skip=0):
    """Every access through the levels. `enter`: the id of the level a unit starts at, or {unit: id or (id, index)}, for a chip with more than one kind of core.
    `regions`: (name, first address, address after the last) of each array. `coherent` False: no unit's write is seen by another's cache, as in many GPUs.
    `skip`: the first so many accesses only fill the caches and aren't counted."""
    sim = _Sim(memory, enter, regions, coherent, buckets)
    count = moved = 0
    step, shots, last = 1, [], None
    units = set()
    for time, unit, address, size, kind, site in accesses:
        path, tlb = sim.chain(unit)
        address, size, write = int(address), int(size), kind != "r"
        if size <= 0:
            raise Refused(f"Access {count} is of {size} bytes.")
        region = sim.region(address)
        if tlb:
            was = tlb[0][0].all.hits
            asked = tlb[0][0].all.accesses
            sim.ask(tlb, 0, address, size, False, site, region)
            lost = tlb[0][0].all.accesses - asked - (tlb[0][0].all.hits - was)
        units.add(unit)
        if coherent and len(units) > 1:
            sim.others(path, address, size, write)
        sim.deep = False
        sim.ask(path, 0, address, size, write, site, region)
        if tlb and lost and not sim.deep:
            tlb[0][0].near += lost
        if skip:
            skip -= 1
            if not skip:
                for x in sim.levels.values():
                    x.clear()
            continue
        count, moved, last = count + 1, moved + size, time
        if count % step == 0:
            shots.append((time, {x.id: list(x.held) for x in sim.levels.values() if x.real}))
            if len(shots) >= 2 * buckets:
                shots, step = shots[1::2], step * 2
    out = []
    for level in sim.levels.values():
        if not level.all.accesses and not level.real:
            out.append({"id": level.id, "kind": level.kind, "simulated": False, **_Tally().out(), "sites": {}, "regions": {}})
            continue
        one = {"id": level.id, "kind": level.kind, "simulated": True, "instances": max(1, len(level.instances)), **level.all.out(),
               "sites": {s: t.out() for s, t in level.sites.items()}, "regions": {(sim.order + ["other"])[i]: t.out() for i, t in enumerate(level.regions) if t.accesses},
               "bytes_in": level.read, "bytes_out": level.written}
        if level.real:
            left = sum(_ones(e[2]) for box in level.instances.values() for way in box.sets for e in way.values())
            one.update(line=level.line, sector=level.sector, ways=level.ways, fetched=level.fetched, used=min(level.used + left, level.fetched) if level.kind != "tlb" else None,
                       evictions=level.evictions, near=level.near, rule_known=level.known, ever_dropped=level.ever, thrown_out=level.thrown, upgrades=level.upgrades, lucky=level.lucky, policy=level.policy, sets={"count": level.sets, **level.by_set},
                       conflicts_known=not level.shape["guessed"], over_time=[[t, h[level.id]] for t, h in shots])
        out.append(one)
    return {"kind": "modelled", "accesses": count, "bytes": moved, "units": len(units), "names": sim.order + ["other"], "until": last, "levels": out, "left_out": _left_out(sim, units)}


def _left_out(sim, units):
    out = ["Prefetchers: every line comes because the program asked for it, so a real chip may miss less on steady steps.",
           "Time: each access is finished before the next begins, and two misses in flight for one line count as a miss and a hit."]
    real = [x for x in sim.levels.values() if x.real and x.all.accesses]    # a level nothing asked has nothing to excuse
    for x in sim.levels.values():
        if x.kind in STORES and not x.real:
            out.append(f"{x.id}: its size or its line isn't known, so it isn't simulated. What it would catch goes on to the next level.")
    for x in real:
        if x.shape["guessed"]:
            out.append(f"{x.id}: how many ways it has isn't known. Any line may go anywhere in it, so a conflict can't show.")
        elif x.kind != "tlb" and x.sets * x.line > 4096:
            out.append(f"{x.id}: the set comes from the address as given. If the chip uses the physical address or mixes its bits, other lines meet there.")
        if not x.known:
            out.append(f"{x.id}: which line it drops isn't known. The one unused longest is dropped here.")
        elif x.policy == "random":
            out.append(f"{x.id}: which line it drops is drawn at random, so another run may count a little differently.")
    if len(units) > 1:
        out.append("How the units' accesses mix is as they were given." + ("" if sim.coherent else " No unit's write reaches another unit's cache here."))
    return out
