"""Writes tpu/colab.ipynb from tpu/capture.py and the planted programs, so the notebook needs no other file.

    python3 tpu/make_notebook.py            write it
    python3 tpu/make_notebook.py --check    is it up to date?
"""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PLANTED = HERE.parent / "perf" / "backends" / "tpu" / "planted"
FILE = HERE / "colab.ipynb"

INTRO = """# Profile a TPU

Runs small JAX programs on the TPU, records what the chip did, and gives you one zip to download.

1. **Choose a TPU.** Colab: *Runtime > Change runtime type*. Kaggle: *Settings > Accelerator*. Kaggle's has several chips, so it also tests traffic between chips.
2. **Run everything.** Colab: *Runtime > Run all*. It stops starting new programs after 15 minutes.
3. **Download the zip**, then disconnect: *Runtime > Disconnect and delete runtime*. A TPU left connected can go on using compute units.

Colab shows your compute units under *Runtime > View resources*. This notebook uses only what is already installed, asks for no sign-in or Drive access, and sends nothing anywhere."""
OWN = """## Your own function

Optional. Remove the `#` signs, put your function and its inputs in, and run this cell. It doesn't change your function."""
OWN_CODE = """# import jax, jax.numpy as jnp
#
# @jax.jit
# def my_step(x, w):
#     return jnp.tanh(x @ w)
#
# x = w = jnp.ones((4096, 4096))
# profile(my_step, x, w)
# pack(info, rows)"""


def notebook():
    cases = json.loads((PLANTED / "cases.json").read_text(encoding="utf-8"))
    files = [f for c in cases for f in (c["file"], c.get("fixed")) if f]
    programs = "PROGRAMS = {}\n" + "\n".join(f"PROGRAMS[{f!r}] = '''{(PLANTED / f).read_text(encoding='utf-8')}'''\n" for f in files)
    # the cause stays out of the notebook's output: the reader must find it from the trace
    listed = "CASES = [\n" + "\n".join(f"    {({k: c[k] for k in ('file', 'fixed', 'chips') if k in c})!r}," for c in cases) + "\n]"

    def cell(kind, text, **meta):
        out = {"cell_type": kind, "id": f"c{len(cells)}", "metadata": meta, "source": text.splitlines(keepends=True)}
        if kind == "code":
            out.update(execution_count=None, outputs=[])
        cells.append(out)
    cells = []
    cell("markdown", INTRO)
    hidden = {"cellView": "form"}
    cell("code", "#@title The profiler\n" + (HERE / "capture.py").read_text(encoding="utf-8"), **hidden)
    cell("code", "#@title The test programs\n" + programs + "\n" + listed, **hidden)
    cell("code", "info = check()\nrows = study(PROGRAMS, CASES)\nzip_file = pack(info, rows)")
    cell("markdown", OWN)
    cell("code", OWN_CODE)
    return json.dumps({"nbformat": 4, "nbformat_minor": 5, "metadata": {"accelerator": "TPU", "colab": {"name": "Profile a TPU", "provenance": []},
                       "kaggle": {"accelerator": "tpuV5e8", "dataSources": [], "isGpuEnabled": False, "isInternetEnabled": False, "language": "python", "sourceType": "notebook"},
                       "kernelspec": {"name": "python3", "display_name": "Python 3"}, "language_info": {"name": "python"}}, "cells": cells}, indent=1) + "\n"


if __name__ == "__main__":
    if "--check" in sys.argv:
        raise SystemExit(0 if FILE.exists() and FILE.read_text(encoding="utf-8") == notebook() else "tpu/colab.ipynb is out of date: run python3 tpu/make_notebook.py")
    FILE.write_text(notebook(), encoding="utf-8")
    print(FILE)
