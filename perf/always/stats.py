"""Slower, faster, or can't tell. Standard library only, Python 3.9.

The noise of a computer isn't a bell curve: it has a floor, a long tail, and moments when everything is slow. So the main test only uses the order of the numbers
(Mann and Whitney's for two separate sets, Wilcoxon's for runs taken in turns), with a range for the ratio from the same test. Where runs were taken one after the other, neighbours
look alike; `calm` then joins them into blocks first, because ten runs in one bad minute are not ten witnesses.

    ratio(a, b, paired)        b over a: the middle, and a range that holds the true ratio 99 times in 100
    judge(a, b, ...)           {verdict, why, ...}
    rare(a, b)                 whether some runs are far slower than the usual, more often on one side
    each(rows)                 many things at once, such as functions, each with its own verdict and few false ones among all of them
"""
from __future__ import annotations

import functools
import math
import statistics

SURE = 0.01                     # how often two equal versions may be called different by the main test
SURE_RARE = 0.005               # and by the test for rare slow runs
LEAST = {"beside": 0.02, "alone": 0.10, "count": 0.002}      # the smallest difference that counts: times taken in turns, times from different moments, and counts of instructions
RARE_LEAST = 20                 # runs on each side before rare ones are looked at
UNSURE = "can't tell"


# --- the two rank tests: how many of the smallest (and largest) differences to leave out of the range ---

@functools.lru_cache(256)
def _whitney(n, m, alpha) -> int:
    """The largest k with P(U < k) <= alpha / 2 when nothing differs."""
    if n * m > 1600:
        z = statistics.NormalDist().inv_cdf(1 - alpha / 2)
        return max(0, math.floor(n * m / 2 - z * math.sqrt(n * m * (n + m + 1) / 12) - 0.5))
    # ways[u]: how many ways to mix the two sets give u pairs in order. The product of (1 - q^(m+i)) / (1 - q^i), i = 1 to n
    ways = [1] + [0] * (n * m)
    for i in range(1, n + 1):
        for u in range(n * m, m + i - 1, -1):
            ways[u] -= ways[u - m - i]
        for u in range(i, n * m + 1):
            ways[u] += ways[u - i]
    whole, k, seen = math.comb(n + m, n), 0, 0
    while k <= n * m and (seen + ways[k]) * 2 <= alpha * whole:
        seen += ways[k]
        k += 1
    return k


@functools.lru_cache(256)
def _wilcoxon(n, alpha) -> int:
    """The largest k with P(W < k) <= alpha / 2 when nothing differs."""
    most = n * (n + 1) // 2
    if n > 60:
        z = statistics.NormalDist().inv_cdf(1 - alpha / 2)
        return max(0, math.floor(most / 2 - z * math.sqrt(n * (n + 1) * (2 * n + 1) / 24) - 0.5))
    ways = [1] + [0] * most
    for i in range(1, n + 1):
        for w in range(most, i - 1, -1):
            ways[w] += ways[w - i]
    k = seen = 0
    while k <= most and (seen + ways[k]) * 2 <= alpha * 2 ** n:
        seen += ways[k]
        k += 1
    return k


def ratio(a, b, paired=False, alpha=SURE):
    """b over a. None when a value isn't above zero. low and high are None when there are too few to say anything at this certainty."""
    if not a or not b or min(a) <= 0 or min(b) <= 0:
        return None
    x, y = [math.log(v) for v in a], [math.log(v) for v in b]
    if paired:
        d = _few([q - p for p, q in zip(x, y)])
        rows, k = sorted((d[i] + d[j]) / 2 for i in range(len(d)) for j in range(i, len(d))), _wilcoxon(len(d), alpha)
    else:
        x, y = _few(x), _few(y)
        rows, k = sorted(q - p for p in x for q in y), _whitney(len(x), len(y), alpha)
    return {"value": math.exp(statistics.median(rows)), "low": math.exp(rows[k - 1]) if k else None, "high": math.exp(rows[-k]) if k else None}


def _few(v, most=400):
    """At most 400 of them, evenly from the whole: more pairs than that change nothing and take long."""
    return v if len(v) <= most else [v[i * len(v) // most] for i in range(most)]


# --- neighbours that look alike ---

def alike(v) -> float:
    """How much each value is like the one before it, from 0 to 1, by rank so that one large value doesn't decide it."""
    n = len(v)
    if n < 8:
        return 0.0
    order = sorted(range(n), key=lambda i: v[i])
    r = [0.0] * n
    i = 0
    while i < n:
        j = i
        while j + 1 < n and v[order[j + 1]] == v[order[i]]:
            j += 1
        for k in range(i, j + 1):
            r[order[k]] = (i + j) / 2
        i = j + 1
    m = (n - 1) / 2
    whole = sum((x - m) ** 2 for x in r)
    return max(0.0, sum((r[i] - m) * (r[i + 1] - m) for i in range(n - 1)) / whole) if whole else 0.0


def calm(v) -> tuple:
    """(values, how many were joined into each). Runs in the order they happened; neighbours are joined, by their middle, until they no longer look alike."""
    size = 1
    now = list(v)
    while len(now) >= 8 and alike(now) > 1.3 / math.sqrt(len(now)):
        size *= 2
        now = [statistics.median(v[i:i + size]) for i in range(0, len(v) - size + 1, size)]
    return now, size


# --- the verdict ---

def judge(a, b, paired=False, kind="beside", limit=0.0, alpha=SURE, least=None) -> dict:
    """What b is against a: `slower`, `faster` or `can't tell`, with the reason. Values in the order they were taken; paired: a[i] and b[i] ran next to each other, in random order.

    kind: `beside` for times taken in turns, `alone` for times of different moments, `count` for instructions. `limit` 0.03 also asks whether it is more than 3% slower: `beyond`.
    `within` is the largest difference that could be there and not be seen, so that `can't tell` still says something.
    """
    least = LEAST[kind] if least is None else least
    joined = 1
    if paired and min(a, default=0) > 0 and min(b, default=0) > 0:
        d, joined = calm([math.log(y / x) for x, y in zip(a, b)])         # a slow stretch hits both of a pair, but what is left can still drift
        if joined > 1:
            a, b = [1.0] * len(d), [math.exp(x) for x in d]
    elif not paired:
        (a, i), (b, j) = calm(a), calm(b)
        joined = max(i, j)
    r = ratio(a, b, paired, alpha)
    out = {"verdict": UNSURE, "why": "", "ratio": r, "runs": [len(a), len(b)], "joined": joined, "limit": limit, "beyond": None, "within": None}
    if r is None or r["low"] is None:
        need = 8 if paired else 5
        out["why"] = (f"Too few runs: it takes at least {need} on each side to be this sure." if joined == 1 else
                      f"Runs next to each other look alike, so they count as only {min(len(a), len(b))} on each side.")
        return out
    lo, hi = r["low"], r["high"]
    out["within"] = max(hi - 1, 1 - lo, 0.0)
    if limit:
        out["beyond"] = True if lo > 1 + limit else False if hi <= 1 + limit else None
    if lo > 1 and r["value"] >= 1 + least:
        out["verdict"], out["why"] = "slower", "The whole range is above 1."
    elif hi < 1 and r["value"] <= 1 / (1 + least):
        out["verdict"], out["why"] = "faster", "The whole range is below 1."
    elif lo > 1 or hi < 1:
        more = abs(r["value"] - 1)
        out["why"] = (f"The times differ by about {more:.1%}, more than chance. But the runs are from different moments, when the state of the computer alone can do that, so under {least:.0%} gives no verdict. "
                      "guard and bisect run both versions in turns and can tell." if kind == "alone" else f"There is a difference of about {more:.2%}, too small to count: under {least:.1%}.")
    else:
        out["why"] = f"The difference is inside the noise. If there is one, it is under {max(out['within'], 0.0001):.2%}."
    return out


# --- a slowdown in a few runs only, which leaves the middle where it was ---

def rare(a, b, alpha=SURE_RARE):
    """Runs far above the usual, counted on both sides. Where `far` begins comes from all runs together, so equal versions are treated alike (Fisher's exact test). None with too few runs."""
    n, m = len(a), len(b)
    if min(n, m) < RARE_LEAST:
        return None
    every = sorted([*a, *b])
    mid = statistics.median(every)
    usual = statistics.median(abs(v - mid) for v in every) * 1.4826
    first = mid + max(6 * usual, 0.05 * mid)
    # small pauses that every version has would hide a few very slow runs, so those are also counted by themselves; each count gets its part of alpha
    lines = [first] + [v for v in (1.5 * mid,) if v > first]
    return min((_far(a, b, every, line, mid, alpha, len(lines)) for line in lines), key=lambda r: r["p"])


def _far(a, b, every, line, mid, alpha, tests):
    n, m = len(a), len(b)
    x, y = sum(v > line for v in a), sum(v > line for v in b)
    k = x + y
    out = {"verdict": UNSURE, "line": line, "before": [x, n], "after": [y, m], "p": 1.0, "usual": mid, "slow": None}
    if not k or k > (n + m) / 3:
        return out

    def chance(i):
        return math.exp(_choose(n, k - i) + _choose(m, i) - _choose(n + m, k)) if 0 <= k - i <= n and i <= m else 0.0
    more, less = sum(chance(i) for i in range(y, k + 1)), sum(chance(i) for i in range(0, y + 1))
    p = min(1.0, 2 * min(more, less) * tests)
    return {**out, "verdict": UNSURE if p > alpha else "slower" if more < less else "faster", "p": p, "slow": statistics.median(v for v in every if v > line)}


def _choose(n, k):
    return math.lgamma(n + 1) - math.lgamma(k + 1) - math.lgamma(n - k + 1)


# --- many at once ---

def _beta(x, a, b) -> float:
    """The regularised incomplete beta function, by its continued fraction."""
    if x <= 0 or x >= 1:
        return 0.0 if x <= 0 else 1.0
    if x > (a + 1) / (a + b + 2):
        return 1 - _beta(1 - x, b, a)
    front = math.exp(math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log(1 - x)) / a
    tiny = 1e-300
    c, d = 1.0, 1 - (a + b) * x / (a + 1)
    d = 1 / (d if abs(d) > tiny else tiny)
    h = d
    for i in range(1, 300):
        for num in (i * (b - i) * x / ((a + 2 * i - 1) * (a + 2 * i)), -(a + i) * (a + b + i) * x / ((a + 2 * i) * (a + 2 * i + 1))):
            d = 1 + num * d
            d = 1 / (d if abs(d) > tiny else tiny)
            c = 1 + num / c
            c = c if abs(c) > tiny else tiny
            h *= c * d
        if abs(c * d - 1) < 1e-12:
            break
    return front * h


def student(t, df) -> float:
    """Two-sided p of Student's t."""
    return _beta(df / (df + t * t), df / 2, 0.5) if math.isfinite(t) else 0.0


@functools.lru_cache(512)
def _wide(p, df) -> float:
    """The t that a value stays under in size with probability 1 - p."""
    lo, hi = 0.0, 1e4
    for _ in range(60):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if student(mid, df) > p else (lo, mid)
    return hi


def mean_change(a, b, paired=False):
    """The change of the mean, its error, and its p (Welch's test, or the paired one). For amounts that are sums over many samples, which do come out near a bell curve."""
    if paired:
        d = [y - x for x, y in zip(a, b)]
        n = len(d)
        if n < 4:
            return None
        se, df, change = statistics.stdev(d) / math.sqrt(n), n - 1, statistics.fmean(d)
    else:
        n, m = len(a), len(b)
        if min(n, m) < 3:
            return None
        va, vb = statistics.variance(a) / n, statistics.variance(b) / m
        se, change = math.sqrt(va + vb), statistics.fmean(b) - statistics.fmean(a)
        df = (va + vb) ** 2 / (va ** 2 / (n - 1) + vb ** 2 / (m - 1)) if va + vb else n + m - 2
    p = student(change / se, df) if se else (0.0 if change else 1.0)
    return {"before": statistics.fmean(a), "after": statistics.fmean(b), "change": change, "error": se * _wide(0.05, round(df, 1)) if se else 0.0, "p": p}


def each(rows, paired=False, alpha=SURE, least=0.0) -> dict:
    """rows: {name: (values before, values after)}. The change of each, and `sure` for those that hold when all are looked at together (Holm's rule): in `alpha` of the cases where nothing
    changed, one or more is wrongly called sure. `least`: a change below this, in the rows' unit, is never called sure."""
    out = {k: c for k, (a, b) in rows.items() if (c := mean_change(a, b, paired))}
    left, ok = len(out), True
    for k in sorted(out, key=lambda k: out[k]["p"]):
        ok = ok and out[k]["p"] * left <= alpha
        out[k]["sure"] = ok and abs(out[k]["change"]) >= least
        left -= 1
    return out
