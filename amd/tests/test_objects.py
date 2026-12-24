"""Code objects from any language: python3 -m unittest amd/tests/test_objects.py   (under a minute; no card. Running them needs amd-setup)"""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "amd"), str(ROOT / "cpu")]
import amdcore  # noqa: E402
import amdemu  # noqa: E402
import amdobj  # noqa: E402
import cli  # noqa: E402

CPP = '''#include <gpuintrin.h>
namespace a { template <class T> __attribute__((noinline)) T twice(T x) { return x * 2; } }
namespace a {
[[clang::amdgpu_kernel]] void scale(__gpu_global float *y, const __gpu_global float *x, float by) {
  unsigned i = __gpu_thread_id_x() + __gpu_block_id_x() * __gpu_num_threads_x(); y[i] = twice(x[i]) * by;
}
}
extern "C" [[clang::amdgpu_kernel]] void other(__gpu_global int *y) { y[__gpu_thread_id_x()] = 7; }
'''
CLANG = str(amdcore.core.LLVM / "clang++")


@unittest.skipUnless(amdcore.status()["ready"] and amdemu.linker(), "needs Homebrew's llvm and ld.lld")
class Objects(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.tmp = Path(d.name)
        (self.tmp / "k.cpp").write_text(CPP)

    def tool(self, *args):
        subprocess.run([str(a) for a in args], cwd=self.tmp, check=True, capture_output=True, timeout=120)

    def build(self, chip="gfx942", *more, out="k.o"):
        self.tool(CLANG, "-target", amdcore.TRIPLE, f"-mcpu={chip}", "-nogpulib", "-ffreestanding", "-std=c++20", "-O2", *more, "-c", "k.cpp", "-o", out)
        return self.tmp / out

    def test_kernels_arguments_and_lines_come_from_the_file(self):
        part, = amdobj.read(self.build("gfx942", "-g"))
        self.assertEqual((part["chip"], sorted(part["names"].values()), part["lines"]), ("gfx942", ["other", "scale"], True))
        _, kernel = amdobj.pick([part], "scale")
        args = [(a["type_name"], a["name"]) for a in part["meta"][kernel]["args"] if not a["value_kind"].startswith("hidden_")]
        self.assertEqual(args, [("float *", "y"), ("const float *", "x"), ("float", "by")])
        self.assertTrue({(str(Path(r["file"]).name), r["line"]) for r in part["built"]["rows"] if r["line"]} >= {("k.cpp", 2), ("k.cpp", 5)})
        with self.assertRaisesRegex(amdobj.Refused, "Name one kernel. There is: .*scale"):
            amdobj.pick([part])
        with self.assertRaisesRegex(amdobj.Refused, "no kernel called nothing"):
            amdobj.pick([part], "nothing")

    def test_without_debug_information_no_line_is_made_up(self):
        part, = amdobj.read(self.build())
        self.assertFalse(part["lines"])
        self.assertEqual({r["line"] for r in part["built"]["rows"]}, {None})

    def test_objects_inside_a_program(self):
        one, two = self.build(), self.build("gfx1100", out="k2.o")
        (self.tmp / "host.o").write_bytes(b"")
        bundler, packer = amdcore.core.LLVM / "clang-offload-bundler", amdcore.core.LLVM / "llvm-offload-binary"
        targets = "--targets=host-x86_64-unknown-linux-gnu,hipv4-amdgcn-amd-amdhsa--gfx942,hipv4-amdgcn-amd-amdhsa--gfx1100"
        for name, how in (("plain", []), ("packed", ["--compress"])):
            self.tool(bundler, "--type=o", "--bundle-align=4096", *how, targets, "--input=host.o", f"--input={one.name}", f"--input={two.name}", f"--output={name}")
        self.tool(packer, "-o", "table", "--image=file=k.o,triple=amdgcn-amd-amdhsa,arch=gfx942", "--image=file=k2.o,triple=amdgcn-amd-amdhsa,arch=gfx1100")
        for name in ("plain", "packed", "table"):
            program = self.tmp / "program"
            program.write_bytes(b"\x7fELF not a real program" + b"\0" * 99 + (self.tmp / name).read_bytes() + b"the end")
            self.assertTrue(set(amdobj.inside(program)) == {one.read_bytes(), two.read_bytes()}, name)
            self.assertEqual(amdobj.read(program, "gfx1100")[0]["chips"], ["gfx942", "gfx1100"], name)
        with self.assertRaisesRegex(amdobj.Refused, "built for gfx942, gfx1100, not gfx950"):
            amdobj.read(program, "gfx950")

    def test_files_it_must_refuse(self):
        (self.tmp / "text.bin").write_bytes(b"nothing here __CLANG_OFFLOAD_BUNDLE__" + b"\xff" * 40 + b"CCOB" + b"\x02\0\0\0\xff")
        with self.assertRaisesRegex(amdobj.Refused, "no AMD GPU kernel"):
            amdobj.read(self.tmp / "text.bin")
        (self.tmp / "k.f90").write_text("end")
        with self.assertRaisesRegex(amdobj.Refused, "no AMD GPU kernel"):
            amdobj.load(self.tmp / "k.f90")
        (self.tmp / "bad.cpp").write_text("int x = ;")
        with self.assertRaisesRegex(amdobj.Refused, "didn't build.*expected expression"):
            amdobj.load(self.tmp / "bad.cpp")

    def test_the_command_line_reads_one(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(["amd", str(self.build("gfx942", "-g")), "--kernel", "scale", "--asm"]), 0)
        self.assertRegex(out.getvalue(), r"scale\(float \* y, const float \* x, float by\)")
        self.assertRegex(out.getvalue(), r"k\.cpp:5\s+\w+")

    @unittest.skipIf(amdemu.missing(), "the emulator isn't set up: python3 explorer.py amd-setup")
    def test_every_language_gives_the_same_results(self):
        """y = a * x in C++, LLVM IR, MLIR and Rust, against the OpenCL one. No sum: C may fuse it with the product, which rounds once and not twice."""
        sources = {
            "k1.cpp": '#include <gpuintrin.h>\nextern "C" [[clang::amdgpu_kernel]] void scaled(__gpu_global float *y, const __gpu_global float *x, float a) {\n'
                      "  unsigned i = __gpu_thread_id_x() + __gpu_block_id_x() * __gpu_num_threads_x();\n  y[i] = a * x[i];\n}\n",
            "k2.mlir": "gpu.module @m {\n  gpu.func @scaled(%y: memref<65536xf32, 1>, %x: memref<65536xf32, 1>, %a: f32) kernel {\n    %i = gpu.global_id x\n    %0 = memref.load %x[%i] : memref<65536xf32, 1>\n"
                       "    %3 = arith.mulf %0, %a : f32\n    memref.store %3, %y[%i] : memref<65536xf32, 1>\n    gpu.return\n  }\n}\n",
            "k4.rs": '#![no_std]\n#![feature(abi_gpu_kernel, link_llvm_intrinsics)]\n#![allow(internal_features)]\n#[panic_handler]\nfn p(_: &core::panic::PanicInfo) -> ! { loop {} }\n'
                     'unsafe extern "C" { #[link_name = "llvm.amdgcn.workitem.id.x"] fn wi() -> u32; #[link_name = "llvm.amdgcn.workgroup.id.x"] fn wg() -> u32; }\n'
                     '#[unsafe(no_mangle)]\npub unsafe extern "gpu-kernel" fn scaled(y: *mut f32, x: *const f32, a: f32) {\n    unsafe { let i = (wi() + 64 * wg()) as usize; *y.add(i) = a * *x.add(i); }\n}\n'}
        for f, text in sources.items():
            (self.tmp / f).write_text(text)
        self.tool(CLANG, "-target", amdcore.TRIPLE, "-mcpu=gfx942", "-nogpulib", "-ffreestanding", "-O1", "-emit-llvm", "-S", "k1.cpp", "-o", "k3.ll")
        cl = "kernel void scaled(global float *y, global const float *x, float a) { size_t i = get_global_id(0); y[i] = a * x[i]; }"
        size = 4096
        want = amdemu.run(cl, inputs={"y": size, "x": size, "a": 2.5}, keep=True)["args"][0]["after"]
        for f in [*sources, "k3.ll"]:
            if f.endswith(".rs") and not amdobj.rust():
                continue
            part, kernel = amdobj.pick(amdobj.load(self.tmp / f))
            names = [a.get("name", f"arg{i}") for i, a in enumerate(part["meta"][kernel]["args"][:3])]
            got = amdemu.run_object(part, kernel, dict(zip(names, (f"f32:{size}", f"f32:{size}", "2.5"))), keep=True)
            self.assertTrue(got["args"][0]["after"] == want, f)

    @unittest.skipIf(amdemu.missing(), "the emulator isn't set up: python3 explorer.py amd-setup")
    def test_a_function_that_isnt_there_stops_the_run(self):
        (self.tmp / "k.cpp").write_text('#include <gpuintrin.h>\nextern "C" int far(int);\nextern "C" [[clang::amdgpu_kernel]] void k(__gpu_global int *y) { y[0] = far(1); }\n')
        part, kernel = amdobj.pick(amdobj.read(self.build()))
        with self.assertRaisesRegex(amdobj.Refused, "calls far, which isn't in the file"):
            amdemu.run_object(part, kernel)


if __name__ == "__main__":
    unittest.main()
