# Welcome
id: source-1
title: Welcome to CUDA Explorer
notice: This is a self-hosted workspace.
update: quiet
---
:::register
Use **Register** to start your own workspace.
:::

[Get the source code on GitHub](https://github.com/ademeure/cudaexplorer) to run your own instance on Modal or on your own computer. The public website [www.cudaexplorer.com](https://www.cudaexplorer.com) may have slightly more documentation, such as the tutorial video.

[Open the ISA Viewer](viewer:) to look up every SASS instruction, its operands and its encoding.

[Read the GPU microarchitecture wiki](https://github.com/ademeure/cudaexplorer/tree/main/uarch-wiki) for instruction timing, memory behavior and practical tuning notes.

Press **Build** and select a line of CUDA. The SASS pane highlights the instructions it produced. You can do this without a GPU.

In **demo_saxpy_fma**, pin the current build with **ref**. Replace the multiply and add with the commented **FFMA**, build again and open **diff**. Which instruction disappeared? On Turing, start with **demo_plans_timing** and compare its two CUDA implementations.

:::preview
You can explore this example without an account. Log in to edit and save kernels.
:::

:::compile-only
Paste a single CUDA file and press **Build**. The preview does not save your source.{share: To keep a kernel for 7
days or show it to someone, press **Share**. It makes a public link, and anyone who has the link can see, edit and
compile a copy of your code for those 7 days.}

Log in to run a kernel or edit a project with multiple files.
:::

With a GPU, choose a reference beside **Run** to compare outputs. **Perf** measures the kernel. Open **Warp timeline** to see where a warp waited. {gpu:The configured GPU is {gpu}.}

Vera Rubin supports CUDA compilation and disassembly only.

Modal charges the owner for CPU and GPU work.

[Guide](guide.html) · [Inline SASS](sassref.html) · [Launch plans](planref.html) · [Pair with an agent](pair.html) · [ISA viewer](viewer:)

:::theme
Choose a theme.
:::

# Public introduction
title: Welcome to CUDA Explorer [BETA]
notice: This is the introduction of www.cudaexplorer.com.
---
CUDA Explorer is the world's most over-engineered CUDA editor and the first unofficial NVIDIA SASS assembler that's
feature-complete and (maybe probably kinda) production-grade. If you’ve used Compiler Explorer, this is basically the
“CUDA Assembly Singularity Feature Creep Edition” version of that!

This server is 100% free and you can compile your kernels. Your
kernels will not be looked at in any way, but there might be bugs and/or vulnerabilities{*:or maybe
you’re reading this from the near future and the very concept of working encryption is funny to you :)} so please don't
run anything confidential! Everything is open source so you can just deploy your own instance locally or through Modal:
[www.github.com/ademeure/cudaexplorer/](https://github.com/ademeure/cudaexplorer)

— [Aroun Demeure](https://www.github.com/ademeure), 17th of December 2026

![CUDA Explorer with a demo kernel's SASS open and its SM Latency Model drawing one warp, cycle by cycle](welcome.png)

##+ Why build this?

I had three goals for this project:
1. Build the ultimate kernel development environment I wish I had on past projects for my own use (& hopefully benefit
  others too!)
2. Push the boundaries of AI-first development (aka not bothering to read the code) by focusing only on the highest
  and lowest levels of abstraction (english & assembly).
3. Understand NVIDIA’s microarchitecture so deeply that it’d be kind of pointless to join NVIDIA, saving myself a lot
  of unnecessary employment (why be paid for something when you can just do it for free?)

I didn’t really succeed at any of those goals (okay maybe
the 3rd one) but I did succeed at throwing an
absurd number of tokens at the problem, and in the end that’s all that really matters.

## Documentation {small:(I didn’t read it but Claude tells me it’s good)}

[Guide](guide.html) · [Inline SASS reference](sassref.html) · [Launch plan reference](planref.html) · [Pair with an agent](pair.html) · [SASS ISA Viewer](viewer:)

[My GPU MODE talk: Introduction to SASS & GPU Microarchitecture (2024)](https://www.youtube.com/watch?v=we3i5VuoPWk)

## Let's explore!

:::theme
Choose a **theme**:
:::
- Learn about every SASS instruction in the ISA Atlas at
  [www.cudaexplorer.com/isa](https://www.cudaexplorer.com/isa).
- Discover the secrets of NVIDIA’s GPUs (AI-first but human-verified) on the
  [uarch wiki](https://github.com/ademeure/cudaexplorer/tree/main/uarch-wiki).
- Collaborate in real-time with a LLM using Pair With An Agent, also known as
  [Cyborg Mode](https://www.cudaexplorer.com/ide/pair.html).
- Open the **SASS pane**’s **SM Latency Model** to see one warp execute, cycle by cycle.
- **Run** checks correctness, **Perf** times the kernel, **Warp Timeline** shows where the stalls are even for
  warp-specialized kernels, while **CUDA Trace** and **SASS Trace** record every single value to help debug the most
  complicated kernels.

# About
title: About CUDA Explorer
---
CUDA Explorer maps CUDA source to the instructions the compiler generated. Inspect builds side by side, then use a GPU to check results and measure changes.

# Login page
title: CUDA Explorer
---
If this workspace requires an invite, ask its owner for a link.

# Sign in to do this
title: Log in to do this
refused: Log in or register to continue.
refused-invite: Log in to continue.
stopped: Log in or register to continue.
stopped-invite: Log in to continue.
---
:::preview
You can explore this example without an account. Log in to build, run, profile, edit or save your work.
:::

:::compile-only
You can compile a single CUDA file in the preview. Log in to run, profile or save it.
:::
