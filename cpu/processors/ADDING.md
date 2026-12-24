# Add a chip

Add one object to `amd.json`, `intel.json`, `arm.json` or `riscv.json`, then run `python3 cpu/processors/tables.py`. No code changes. The chip is then
a target on the page, in `bench`, `lower` and `across`, and a choice in Pipeline model.

```json
{"id": "zen5", "name": "AMD Zen 5", "maker": "AMD", "arch": "x86_64", "cpu": "znver5", "flags": ["-march=znver5"],
 "vector": "AVX-512", "bits": 512, "runs_in": ["bochs-sapphire-rapids"], "sold_as": "EPYC 9005, Ryzen 9000"}
```

| Field | What it is |
| --- | --- |
| `id`, `name`, `maker` | what you type, what people read, and the group in the menu |
| `arch` | `x86_64`, `arm64` or `riscv64` |
| `cpu` | LLVM's name for it. `llc -march=x86-64 -mcpu=help` lists them (`aarch64`, `riscv64`) |
| `flags` | what the compiler is given |
| `vector`, `bits` | its widest vectors in words, and one register's length in bits. For SVE and RISC-V vectors the code doesn't say the length, so elements are counted with `bits` |
| `runs_in` | places from `runners.json`, best first. An x86 build goes to the first that has every instruction set that build uses |
| `wide` | optional: true adds a second row built with `-mprefer-vector-width=512`, for chips where Clang uses 256 bits unless told |
| `core` | optional: LLVM's name for the core it is made of, when that is another name (Grace is a Neoverse V2). Its table then counts as the chip's own |
| `sold_as` | optional: products |

## The timing table

Don't write down which timing table LLVM uses. `tables.py` asks the installed LLVM library: it keeps one table object in memory for each table, and chips that share
one get the same address. `names.json` says which chip each table was written for. If yours uses a table nobody has named, `tables.py` stops and prints
its port names, which start with the chip's. A table with a fault you can show goes in as `doubt`, with the command that shows it.

Run `tables.py` again after LLVM is updated. It prints what changed, and `across` says when it is out of date.

## A place to run

A new place is an entry in `runners.json`. `tables.py` asks Bochs and Rosetta 2 what instruction sets they have. A QEMU RISC-V machine is spelled out by its
extensions, so a build that uses one more stops with the instruction's name. Where QEMU has no model of an ARM chip, use `qemu-arm-max-128` and its note:
that machine has every extension, so it can't notice an instruction the real chip lacks.

## Check it

    python3 explorer.py across cpu/examples/saxpy.c --chip zen5 --run
    python3 -m unittest explorer_tests/test_chips.py
