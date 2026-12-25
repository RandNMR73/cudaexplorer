# This fork's shell

This is a fork of [ademeure/cudaexplorer](https://github.com/ademeure/cudaexplorer) with a redesigned interface, and a
[CPU explorer](CPU_EXPLORER.md), an [AMD GPU explorer](../amd/README.md) and a [Tenstorrent explorer](../tt/README.md) beside it, an [RTL explorer](PERF_RTL.md) and a [chip designer](CHIP.md). Everything the tool does is upstream's work, under upstream's licenses.

## How it is layered

The redesign is an added layer, so upstream merges stay small:

| File | What it holds |
| --- | --- |
| `studio/kernelscope/webui/studio_tokens.css` | palette, type and metrics, shared with the other two; `python3 scripts/studio_contrast.py` checks its contrast |
| `studio/kernelscope/webui/studio.css` | the shell: header, rail, pane frames, Execution |
| `studio/kernelscope/webui/studio.js` | the few controls that move |
| the end of `sass-isa/viewer/atlas.css` | the same greys for the ISA Atlas |

Upstream's own files change in four places: `index.html` loads the layer, `panes.js` asks which way the pane bar runs when a
pane is dropped on it and when it sizes the dock, and `welcome.js` says where its button is now.

## What moved

| Upstream | Here |
| --- | --- |
| Pane bar, a second row under the header | a rail on the left, icon over name; click, double-click and drag work as before |
| Advanced menu, saved layouts, Workspace | the rail, with layouts and Workspace at its foot |
| Interface size, in the header | the last row of the **?** menu |
| Welcome button | the first row of the **?** menu, where upstream also has it |
| Tooltips button | an icon beside the command palette |
| A colour for each pane's frame | neutral frames; colour is kept for state and data |

Nothing was dropped. A phone keeps upstream's layout. The paper, dusk, ember and high-contrast themes keep upstream's colours.

## The pages as one

`CALLED` in `cpu/control.py` has each page's name, a line about it and its place. The server writes the bar, the title and the heading from it, and
`python3 explorer.py status --json` gives `names` and `about` to other programs. A new page needs one row there and an empty
`<nav class="kinds"></nav>` in its header; `explorer_tests/test_pages.py` fails without them. Every page has `?` for help, `⌘K` for commands and for the
other pages, and `◐` for light and dark. Each follows the system, and a change in one is in all of them at once.

## Build a kernel of your own from the GPU page

`/ide/` is a recording, and Build says so. *Build your own kernel…* starts a studio that compiles (`uv run local.py --cpu`, see [local.md](local.md)). On a
Mac its compiler runs in your own Modal account, which bills it. The page shows the account and the price, and starts nothing until you agree to both.
It stops only a studio it started. `gpu/studio_here.py` does this.

## See it without CUDA

    python3 studio/recorded/serve.py

It serves the real interface from this checkout with recorded replies for upstream's example kernel. A few of upstream's sentences promise what only
its own site has, such as free runs on its GPU; `serve.py` replaces those. Nothing compiles or
runs in it, and a call that was not recorded says so. For a studio that compiles, see [local.md](local.md): x86-64 Linux with
the CUDA toolkit, or a Mac with a Modal account, which bills for its container.

## Merge upstream

    git fetch upstream && git merge upstream/main
