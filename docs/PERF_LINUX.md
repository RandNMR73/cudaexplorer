# Why a program is slow on a Linux machine

**Nobody has tried this on a real Linux machine yet.** The script ran against a made-up `/proc` and a stand-in for `perf`, and the reader against made-up recordings in
perf's documented format. Every answer says so.

For x86, Arm, RISC-V, POWER, IBM Z or any other processor that runs Linux. Copy one file there, `perf/backends/linux/linux_record.sh`, and run

    sh linux_record.sh --check                 what it could record on that machine; nothing of yours runs
    sh linux_record.sh ./program its arguments

It starts the program once and writes `program.linuxlog`. Copy that back and ask:

    python3 explorer.py why program.linuxlog

On a Linux machine that has the explorer, `python3 explorer.py why --on linux --run ./program` does both.

It needs a shell and `awk`. It asks for no root, installs nothing, changes no setting and sends nothing.

| What is there | What the answer holds |
| --- | --- |
| nothing but Linux | time, time on a core, the kernel's own work, time without a free core, page faults, and what the program waited for: a lock, the network, a disk, a timer, another process |
| `perf` that may count your own programs | also the hot functions, and the hot lines of a program built with `-g` |
| `perf` with top-down counters (Intel from Ice Lake, AMD from Zen 4, Arm Neoverse from V1 and N2) | also useful work, front end, wrong branches, memory and the core itself. For the whole program, not by line |
| energy counters you may read (RAPL) | also joules and watts of the whole processor, other programs included |

What it isn't allowed to read is left out, and the answer says what is missing. Most systems keep the energy counters for the administrator.

**What is in the file:** the processor's name, the kernel's version, the number of cores, the names of the program, its threads, functions, libraries and source files
without their folders, and counts. **What isn't:** the arguments, the output, the environment, folders, the machine's name. It is plain text; read it before you share it.

## How the time is split

1. About 20 times a second the script looks at every thread. If one runs, that moment is running; if all wait, it is what they wait for. When threads wait for different things,
   the one that waits for the outside counts, because a thread at a lock is behind it.
2. The running part is split into waiting for a free core (`schedstat`), the kernel's work, and the program's own.
3. The program's own part is split by the top-down counters. Without them it stays unexplained.

## Checking it on a real machine

`perf/backends/linux/planted/programs` has one program with nine known ways to be slow. In an empty folder on the machine, with a C compiler:

    cp linux_record.sh slow.c programs.sh FOLDER; cd FOLDER; sh programs.sh

It takes about a minute. Then copy the nine `.linuxlog` files back. `crowd` starts four busy threads for each core for two seconds.
