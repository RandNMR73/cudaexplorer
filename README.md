> **This is a fork** of [ademeure/cudaexplorer](https://github.com/ademeure/cudaexplorer), with [a redesigned interface](docs/STUDIO_SHELL.md), a [CPU explorer](docs/CPU_EXPLORER.md) for ARM and x86 (C, C++ and Python), an [AMD GPU explorer](amd/README.md) and a [Tenstorrent explorer](tt/README.md). [Raspberry Pi and microcontrollers](docs/EMBEDDED.md) have a page too. An [instruction atlas](docs/CPU_ATLAS.md) looks up instructions for [any hardware that brings its own](isa/ADDING_AN_ISA.md). [Chip facts](docs/CHIPS.md) lists what each chip is made of, and measures any few instructions on this Mac. A [chip design suite](docs/CHIP_SUITE.md) checks and simulates your own Verilog. To see why a program or function is slow: `python3 explorer.py why FILE`, and `--help` has the other common tasks. All the pages start with `python3 explorer.py` on a Mac (the AMD and Tenstorrent ones also need Homebrew's llvm). The NVIDIA GPU one shows a recorded example, since compiling CUDA needs NVIDIA's Linux toolkit. The rest of this page is upstream's.

# CUDA Explorer

CUDA Explorer is the world's most over-engineered CUDA editor and the first unofficial NVIDIA SASS assembler that's feature-complete and (hopefully) production-grade. If you’ve used the excellent Compiler Explorer, this is basically the “CUDA Assembly Singularity Feature Creep Edition” version of that!

Try it at [www.cudaexplorer.com](https://cudaexplorer.massivelyexponential.com) which will always be free to use. You can also explore the ISA visually in the [SASS Encyclopedia](https://www.cudaexplorer.com/isa/#arch:sm_120a/F2FP/v:F2FP_023E/view:browse). This repository is what you need to run your own private instance on Modal or on your own computer, it includes nearly everything except the code to generate JSON files for new ISAs. Rubin is not fully supported but will be soon - if you are interested, feel free to get in touch.

To demonstrate the benefits of writing GPU assembly directly, I’m also releasing the [fastest B200 megakernels](https://github.com/ademeure/b200-llama1b-megakernel) ever for Llama 3.2 1B. It is the first to achieve the true HW Speed of Light at more than 3000 tokens/s on a single GPU using the full ~7.5TB/s of DRAM bandwidth. And just in case the speed of light isn’t enough, lossless compression of BF16 exponents pushes it to 3750 tok/s with an ‘effective’ bandwidth of 9.3TB/s. And also [GPT2 124M at 11,000 tok/s](https://github.com/ademeure/b200-llama1b-megakernel/) because why not?

The IDE comes with examples and documentation, but honestly I'd recommend just exploring for yourself and asking your favorite agent if there's anything you don't understand :)

<p align="center">
  <img src="docs/cudaexplorer.webp" width="600">
</p>

## Deploy your own on Modal

Everything runs in your own [Modal](https://modal.com/) account, including the IDE, the compiler, both MCP servers and the GPUs, which start on demand. You need Git, [uv](https://docs.astral.sh/uv/getting-started/installation/) and a Mac or Linux computer. Full documentation in the [Modal guide](docs/modal.md).

```sh
git clone https://github.com/ademeure/cudaexplorer && cd cudaexplorer
uv run deploy.py
```

It signs you in to Modal if you aren't already, installs everything in less than 3 minutes and gives you a link (copied to your clipboard). The link works once and expires within ten minutes, so it's fine that it shows in your terminal.

```sh
git pull && uv run deploy.py       # update to latest version (or for initial deployment)
uv run deploy.py open              # a new sign-in link for next time or other browser
uv run deploy.py stop              # stop everything and keep your projects
uv run deploy.py restart           # start it again, with fresh containers
uv run deploy.py idle 10           # Modal CPU for IDE up for 10 minutes instead of 3
uv run deploy.py --kernelbox-only  # KernelBox MCP server only for basic CLI & agent access
```

Modal bills you for what you use, the CPU containers are cheap and you can use any GPU, by default it uses the L4 at $0.74 per hour. Everything scales to zero when idle, you can set a 'keep warm' of up to a few minutes if you want faster response times at higher cost.

## Run it on your own computer

You need a clone and [uv](https://docs.astral.sh/uv/getting-started/installation/). The
servers are for one trusted user and listen only on your computer. Ctrl+C stops them.

### The IDE and the ISA Viewer, on Linux or a Mac

```sh
uv run local.py
```

This starts the IDE at http://127.0.0.1:8764/ and the ISA Viewer at http://127.0.0.1:8765/ (setup takes a few minutes).

- **x86-64 Linux** needs [CUDA 13.5.37](docs/local.md#install-cuda-13537), which you can install without root next to another version. If you have a NVIDIA GPU and a kernel that [can sandbox it](docs/local.md#landlock), you can also run kernels directly in the IDE.
- **An Apple silicon Mac** needs [Modal](https://modal.com/), because NVIDIA's compiler only runs on Linux. The first start puts the compiler in a small container there, which bills a few cents an hour while you build and stops when you do.

### Just the ISA Viewer

```sh
uv run local.py --viewer  # runs on your computer without any GPU or CUDA
```

Open http://127.0.0.1:8765/ to look up instructions and search for how they are used in more than 30,000 compiled kernels.

## The rest of the documentation

Claude wrote these so I'd recommend pointing your agent at them if necessary: [FAQ](docs/FAQ.md), [local guide](docs/local.md) for [opening a Linux server's IDE over SSH](docs/local.md#open-the-linux-ui-over-ssh), [working offline](docs/local.md#prepare-once-and-work-offline), the [GPU requirements](docs/local.md#run-on-a-dedicated-gpu-server), [the Mac](docs/local.md#run-the-ide-on-a-mac), a small [offline editor](docs/local.md#edit-and-compare-files-offline), and [self-hosting guide](docs/self-hosting.md) for several users.

## Architecture support

The [assembler](docs/assembler.md) covers `sm_75`, `sm_80`, `sm_89`, `sm_90a`, `sm_100a`, `sm_103a` and
`sm_120a`. The primary targets are `sm_100a`, `sm_103a`, `sm_120a` with other versions receiving significantly less testing.

Vera Rubin (`sm_107a`) supports ordinary CUDA compilation and disassembly only. If you are interested in full support, feel free to get in touch!

## The Blackwell Microarchitecture Wiki

I'm releasing a small teaser for the [uarch wiki](uarch-wiki/README.md) today along with some of the original [experiment logs](measured/uarch-wiki-raw/README.md) from Claude Opus 5.5 on tensors cores.

I have honestly been very impressed with what Opus 5.5 is capable of when working directly with SASS: my personal theory is that there is so much bad PTX and so much incorrect microbenchmarking in the pre-training dataset that giving the agent a very different kind of environment *sometimes* pushes it out of distribution in a *very* good way - however, I've also had Opus make extremely silly mistakes, so 'out of distribution' is very much a double-edged sword!

The full wiki will be released next week before Christmas!

## Thanks

The excellent [Compiler Explorer](https://github.com/compiler-explorer/compiler-explorer) was obviously a huge inspiration for this project: it was so good in some ways that I ended up using it a lot of the time despite its limitations, and in July 2026 I decided to build something for myself focused specifically on CUDA development with native support for AI agents. Several months and a lot of feature creep later, I started feeling bad for keeping it to myself, and here we are... :)

The SASS assembler started in May 2026 and was inspired by a long lineage of [unofficial NVIDIA GPU assemblers](https://github.com/ademeure/ademeure.github.io/blob/master/NVIDIA-Microarchitecture-Sources.md#assemblers--disassemblers--friends) and started by reusing a significant amount of code from [CuAssembler](https://github.com/cloudcores/CuAssembler), [nv_isa_solver](https://github.com/kuterd/nv_isa_solver), and [cudaparsers](https://github.com/VivekPanyam/cudaparsers) which are all great and each pushed the boundary of what was publicly available at the time. 

But I wanted something much closer to production-grade and usable for more complex kernels; something a single person could never have done in a reasonable amount of time before the singularity. Relatively little of their code is left at this point and it is only a very small percentage of the total complexity, but I am very grateful to all of these projects for being open source and helping make this possible, thank you!

## License

[MIT](LICENSE), with [Apache 2.0](cudaparsers/LICENSE) for the part that grew out of cudaparsers. More information is available in [credits and notices](THIRD_PARTY_NOTICES.md).
