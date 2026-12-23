"""Check the contrast of studio_tokens.css against WCAG 2.2 AA:  python3 scripts/studio_contrast.py

Text must reach 4.5 to 1 on each surface it sits on, in the dark and the light theme. Exits 1 when a pair falls short.
"""
import re
import sys
from pathlib import Path

CSS = Path(__file__).resolve().parents[1] / "studio/kernelscope/webui/studio_tokens.css"
TEXT, SURFACES = ("fg", "muted", "muted2", "accent", "info", "ok", "warn", "bad"), ("bg", "bg2", "panel", "chip")


def luminance(colour):
    parts = [int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    r, g, b = (c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in parts)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def ratio(a, b):
    hi, lo = sorted((luminance(a), luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def themes(css):
    for name in ("dark", "light"):
        block = re.search(r'\[data-theme="' + name + r'"\] \{(.*?)\n\}', css, re.S)[1]
        yield name, dict(re.findall(r"--([\w-]+): (#[0-9a-f]{6});", block))


def main():
    short = []
    for name, t in themes(CSS.read_text()):
        pairs = [(a, b) for a in TEXT for b in SURFACES] + [("on-action", "accent")]
        found = [(ratio(t[a], t[b]), a, b) for a, b in pairs]
        short += [(name, *x) for x in found if x[0] < 4.5]
        print(f"{name}: {len(found)} pairs, lowest {min(found)[0]:.2f} ({min(found)[1]} on {min(found)[2]})")
    for name, r, a, b in short:
        print(f"{name}: {a} on {b} is {r:.2f}, under 4.5")
    return 1 if short else 0


if __name__ == "__main__":
    sys.exit(main())
