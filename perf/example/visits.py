"""Counts visits to a site: how many, by how many people, and the busiest pages. The example in docs/OPTIMIZE.md."""
import random

PAGES = ["/", "/docs", "/pricing", "/blog", "/login", "/search"]


def visits(n):
    r = random.Random(7)
    for _ in range(n):
        yield f"{r.randrange(9000):05d}", r.choice(PAGES), r.random()


def report(rows):
    people, pages, seconds = [], {}, 0.0
    for person, page, took in rows:
        if person not in people:
            people.append(person)
        pages[page] = pages.get(page, 0) + 1
        seconds += round(took, 3)
    return len(people), pages, seconds


people, pages, seconds = report(visits(30_000))
print("people", people)
for page, n in sorted(pages.items(), key=lambda x: (-x[1], x[0])):
    print(page, n)
print("seconds", round(seconds, 1))
