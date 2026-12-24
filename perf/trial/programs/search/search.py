"""Ranks a set of notes against some questions: python3 search.py [SEED]"""
import math
import random
import sys

STOP = ["the", "a", "of", "and", "to", "in", "is", "it", "on", "for", "as", "with"]
WORDS = [a + b for a in ("ka", "lo", "mi", "ne", "ru", "so", "ta", "vi") for b in ("ra", "le", "mo", "ni", "pu", "sha", "ton", "ver", "wick", "zen")] + STOP


def notes(seed, n):
    r = random.Random(seed)
    for i in range(n):
        text = ""
        for _ in range(r.randrange(20, 90)):
            text += r.choice(WORDS) + " "
        yield i, text


class Index:
    def __init__(self):
        self.lengths, self.found, self.recent = {}, {}, []

    def add(self, note, text):
        words = [w for w in text.split() if w not in STOP]
        self.lengths[note] = len(words)
        for w in words:
            at = self.found.setdefault(w, {})
            at[note] = at.get(note, 0) + 1
        self.recent.append(note)
        if len(self.recent) > 50:
            self.recent.pop(0)

    @property
    def average(self):
        return sum(self.lengths.values()) / len(self.lengths)

    def weight(self, word):
        n = len(self.found.get(word, ()))
        return math.log(1 + (len(self.lengths) - n + 0.5) / (n + 0.5))

    def score(self, note, word):
        times = self.found[word][note]
        spread = 0.25 + 0.75 * self.lengths[note] / self.average
        return self.weight(word) * times * 2.2 / (times + 1.2 * spread)

    def ask(self, question, most=5):
        totals = {}
        for word in question.split():
            if word in STOP:
                continue
            for note in sorted(self.found.get(word, ())):
                totals[note] = totals.get(note, 0.0) + self.score(note, word)
        for note in self.recent:
            if note in totals:
                totals[note] *= 1.05
        return sorted(totals.items(), key=lambda x: (-x[1], x[0]))[:most]


seed = int(sys.argv[1]) if len(sys.argv) > 1 else 1
index = Index()
for note, text in notes(seed, 1500):
    index.add(note, text)
r = random.Random(seed + 1)
for _ in range(25):
    question = " ".join(r.choice(WORDS) for _ in range(4))
    print(question, "->", " ".join(f"{note}:{score:.6f}" for note, score in index.ask(question)))
