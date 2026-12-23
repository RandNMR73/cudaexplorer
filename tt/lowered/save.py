"""Writes the saved documents here from what Tenstorrent has published:   python3 tt/lowered/save.py

Reads pinned commits of tt-mlir and tt-metal from GitHub (both Apache-2.0). Nothing here was compiled on this computer except
tiles_add, whose three branches are tt-metal's own headers after the preprocessor.
"""
import html
import json
import re
import sys
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parent / "isa")]
import build as atlas  # noqa: E402
import lower  # noqa: E402

MLIR = {"repo": "https://github.com/tenstorrent/tt-mlir", "commit": "7dfb85863cb481b0ff32476ad47ee984f671acff"}
KERNEL = "tt_metal/programming_examples/eltwise_binary/kernels/compute/tiles_add.cpp"
INSTALL = "Build tt-mlir on a Linux machine, then run ttmlir-opt with --mlir-print-ir-after-all to see every pass."


def fetch(repo, at, path):
    raw = repo.replace("github.com", "raw.githubusercontent.com")
    return urllib.request.urlopen(f"{raw}/{at}/{path}", timeout=60).read().decode()


def document(name, function, forms, missing):
    """forms: (id, title, kind, language, from, page, text, note)"""
    made = [lower.form(i, title, kind, lang, up, f"tt-mlir {MLIR['commit'][:12]}", "", text.strip("\n") + "\n", "published",
                       f"Published example, not made here: {MLIR['repo']}/blob/{MLIR['commit']}/{page} (Apache-2.0).{' ' + note if note else ''}")
            for i, title, kind, lang, up, page, text, note in forms]
    doc = lower.document("Tenstorrent", "an example in tt-mlir's documentation", forms[0][5], function, made[0]["text"], made, [], [],
                         [{"title": t, "why": why, "how": how} for t, why, how in missing])
    (HERE / f"{name}.json").write_text(json.dumps(doc, indent=1, ensure_ascii=False) + "\n")


def main():
    page = "docs/src/ttnn-jit.md"
    blocks = re.findall(r"^```(\w+)\n(.*?)^```", fetch(MLIR["repo"], MLIR["commit"], page), re.M | re.S)
    python = next(b for k, b in blocks if k == "Python" and b.startswith("@ttnn_jit.jit()\ndef cosh"))
    ttir = next(b for k, b in blocks if k == "mlir" and "@cosh" in b)
    below = "tt-mlir's documentation doesn't show {} for this program."
    document("cosh", "cosh", [
        ("python", "TTNN operations in Python", "source", "python", None, page, python, ""),
        ("ttir", "TTIR", "ir", "mlir", "python", page, ttir, "Each ttnn call became one operation on whole tensors, and the number 0.5 became a tensor. The page says operations like these."),
    ], [("D2M, TTKernel and the kernels", below.format("the later levels"), INSTALL), ("Which line became which", "The page gives no locations, so none are guessed.", INSTALL)])

    text = fetch(MLIR["repo"], MLIR["commit"], page)
    python = re.search(r"^```Python\n(@ttnn_jit\.jit\(\)\ndef unary_chain.*?)^```", text, re.M | re.S)
    d2m = re.search(r"^```\n(d2m\.generic.*?)^```", text[python.end():], re.M | re.S)
    document("unary_chain", "unary_chain", [
        ("python", "TTNN operations in Python", "source", "python", None, page, python[1], ""),
        ("d2m", "D2M, after the four operations were joined", "ir", "mlir", "python", page, d2m[1], "Four operations became one kernel that works on eight tiles at a time. Tenstorrent shortened this text: “omitted” is theirs."),
    ], [("TTIR", "It comes between these two, and the page doesn't show it for this program.", INSTALL), ("TTKernel and the C++ kernels", below.format("the later levels"), INSTALL),
        ("Which line became which", "The page gives no locations, so none are guessed.", INSTALL)])

    page = "docs/src/overview.md"
    shown = {m[1]: html.unescape(m[2]) for m in re.finditer(r'<div class="code-content[^"]*" id="(\w+)">\s*<pre>\s*<code[^>]*>(.*?)</code>', fetch(MLIR["repo"], MLIR["commit"], page), re.S)}
    lines = ("Which line became which", "The page gives no locations, so none are guessed.", INSTALL)
    document("linear", "simple_linear", [
        ("ttir", "TTIR", "ir", "mlir", None, page, shown["TTIR"], "What a front end hands to tt-mlir."),
        ("ttnn", "TTNN", "ir", "mlir", "ttir", page, shown["TTNN"], "Now each tensor says where it lives and how it is laid out, and is freed when it is done with."),
    ], [("The program that ran", "TTNN runs kernels already written in tt-metal, and the page doesn't say which this one picked.", "Run it with tt-metal's profiler on a card; its report names the kernels."), lines])
    document("matmul", "simple_matmul", [
        ("d2m", "D2M", "ir", "mlir", None, page, shown["D2M"], "The first form the page shows for this program. TTIR comes before it."),
        ("ttkernel", "TTKernel", "ir", "mlir", "d2m", page, shown["TTKernel"], "One data movement kernel and one compute kernel, in the terms of tt-metal's kernel API."),
        ("ttmetal", "TTMetal", "ir", "mlir", "d2m", page, shown["TTMetal"], "The host's side: buffers, and which kernel goes to which cores. It isn't one build with the D2M above: that has a grid of 1×1, this uses 2×3 cores."),
    ], [("TTIR", "The page's TTIR is for another program, simple_linear.", INSTALL), ("The C++ kernels", "ttmlir-translate --ttkernel-to-cpp writes them; the page doesn't show them.", INSTALL), lines])

    source = fetch("https://github.com/tenstorrent/tt-metal", atlas.METAL["tag"], KERNEL)
    doc = lower.compute(source, "bh", KERNEL, atlas.fetch(lower.tt.HOME))
    doc["forms"][0].update(title="A tt-metal compute kernel", tool=f"tt-metal {atlas.METAL['tag']}", note=f"One of tt-metal's own examples: https://github.com/tenstorrent/tt-metal/blob/{atlas.METAL['tag']}/{KERNEL} (Apache-2.0).")
    (HERE / "tiles_add.json").write_text(json.dumps(doc, indent=1, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
