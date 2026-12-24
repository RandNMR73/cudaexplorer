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

## See it without CUDA

    python3 studio/recorded/serve.py

It serves the real interface from this checkout with recorded replies for upstream's example kernel. Nothing compiles or
runs in it, and a call that was not recorded says so. For a studio that compiles, see [local.md](local.md): x86-64 Linux with
the CUDA toolkit, or a Mac with a Modal account, which bills for its container.

## Merge upstream

    git fetch upstream && git merge upstream/main
