"""Several translation units (docs/MULTIFILE_PLAN.md, "Several translation units"): which posted files are units,
which builds link them, and the linked build of two units."""
import os
import types

import pytest

from lineinfo_split import nvtools, project_units

needs_toolchain = pytest.mark.skipif(not nvtools.have_toolchain(), reason="CUDA toolchain not available")

HELPERS = "#pragma once\n__device__ float poly3(float x);\n"
A = '#include "helpers.cuh"\nextern "C" __global__ void ka(float* y) { y[0] = poly3(y[0]); }\n'
B = ('#include "helpers.cuh"\n__device__ float poly3(float x) { return x * x + 1.0f; }\n'
     'extern "C" __global__ void kb(float* y) { y[0] = poly3(y[0]); }\n')


def test_each_cu_that_no_file_includes_is_a_unit():
    assert project_units.of({"a.cu": A, "b.cu": B, "helpers.cuh": HELPERS}, "a.cu") == ["a.cu", "b.cu"]
    # a.cu includes b.cu, as projects did before units: still one unit, built as before
    assert project_units.of({"a.cu": '#include "b.cu"\n' + A, "b.cu": B, "helpers.cuh": HELPERS},
                            "a.cu") == ["a.cu"]
    # an include found through an include dir, as nvcc searches it, and not found without it
    tree = {"src/a.cu": '#include "k/b.cu"\n', "lib/k/b.cu": B}
    assert project_units.of(tree, "src/a.cu", ["lib"]) == ["src/a.cu"]
    assert project_units.of(tree, "src/a.cu") == ["src/a.cu", "lib/k/b.cu"]
    # the tree root is searched only when the build names no include dir, as nvcc's -I list does
    rooted = {"a.cu": "#include <b.cu>\n", "b.cu": B}
    assert project_units.of(rooted, "a.cu") == ["a.cu"]
    assert project_units.of(rooted, "a.cu", ["inc"]) == ["a.cu", "b.cu"]


def test_trace_and_the_timeline_refuse_a_linked_state_of_any_member_of_the_kernels_family(tmp_path, monkeypatch):
    """serve/look_measure.several_units_refusal reads a saved state from the member of the kernel's family that
    holds it, as look_measure.resolve does: the linked state of the kernel's reference twin refuses, as the kernel's
    own would, and an id no member holds, or of the wrong form, is left to resolve."""
    import contextlib
    from lineinfo_split import items, versions
    from lineinfo_split.launch import records
    from lineinfo_split.serve import look_measure
    cfg = types.SimpleNamespace(data_dir=str(tmp_path), workdir=None)
    twin_vid, lost_vid = "v_" + "1" * 24, "v_" + "2" * 24
    builds = {("mf", None): {}, ("mf_twin", twin_vid): {"link": True, "units": ["a.cu", "b.cu"]}}
    monkeypatch.setattr(items, "reading", lambda data_dir: contextlib.nullcontext())
    monkeypatch.setattr(look_measure, "members", lambda data_dir, workdir, name: [name, name + "_twin"])
    monkeypatch.setattr(versions, "descriptor_in", lambda data_dir, vid, kernels: (
        {"resources": {"original_artifact": "mf_twin.json"}} if vid == twin_vid and "mf_twin" in kernels else None))
    monkeypatch.setattr(records, "version_build", lambda data_dir, name, vid=None: builds.get((name, vid)))
    assert look_measure.several_units_refusal(cfg, "mf", None, "CUDA Trace") is None
    assert look_measure.several_units_refusal(cfg, "mf", twin_vid, "CUDA Trace") == (
        "CUDA Trace works on a kernel of one translation unit, and this one links 2: a.cu, b.cu.")
    assert look_measure.several_units_refusal(cfg, "mf", lost_vid, "CUDA Trace") is None
    assert look_measure.several_units_refusal(cfg, "mf", "v_bad", "CUDA Trace") is None


def test_a_build_links_only_where_it_asks_or_the_version_it_rebuilds_did(tmp_path, monkeypatch):
    """recompile_prepare._stage_units: a kernel whose version records no link builds its main alone, whatever
    .cu files its tree holds, as every kernel did before units; _link asks for the link (kernel_new); a build
    keeps the mode of the version it rebuilds, the current one or the older one an edit names (_units_base);
    an unreadable record builds the main alone; a project@2 target is always one unit."""
    from lineinfo_split.serve import recompile_prepare
    cfg = types.SimpleNamespace(workdir=str(tmp_path / "work"), data_dir=str(tmp_path / "data"))
    files = {"a.cu": A, "b.cu": B, "c.cu": B, "helpers.cuh": HELPERS}
    plain, linked = {"memo_key": "m", "focus": []}, {"memo_key": "m", "focus": [], "link": True,
                                                     "units": ["a.cu", "b.cu"]}
    old, new = "v_" + "1" * 24, "v_" + "2" * 24
    blocks = {None: plain, old: plain, new: linked}
    monkeypatch.setattr(recompile_prepare, "version_build", lambda data_dir, name, vid: blocks[vid])

    def staged(project=None, **body):
        prep = {"name": "k", "main_rel": "a.cu", "include_dirs": [], "project_of": project}
        recompile_prepare._stage_units(cfg, prep, dict(body, files=files))
        return prep["units"]
    everything = ["a.cu", "b.cu", "c.cu"]
    assert staged() == ["a.cu"]
    assert staged(_link=True) == everything
    assert staged(_units_base=new) == everything and staged(_units_base=old) == ["a.cu"]
    assert staged(project={"project": "p", "target": "t"}, _link=True) == ["a.cu"]
    blocks[None] = linked
    assert staged() == everything and staged(_link=False) == ["a.cu"]
    blocks[None] = None
    assert staged() == ["a.cu"]


@pytest.mark.corpus      # nvcc and nvlink, no GPU
@needs_toolchain
def test_two_units_link_into_one_cubin_and_a_failed_link_names_the_files(tmp_path):
    for rel, text in (("a.cu", A), ("b.cu", B), ("c.cu", B.replace("kb", "kc")), ("helpers.cuh", HELPERS)):
        (tmp_path / rel).write_text(text)
    out = str(tmp_path / "out.cubin")
    r = nvtools.compile_cubin(str(tmp_path / "a.cu"), out, "sm_89", units=[str(tmp_path / "b.cu")])
    assert r.returncode == 0, r.stderr
    functions = nvtools.by_function(nvtools.disasm(out, include_labels=False, inline_info=True))
    assert {"ka", "kb", "_Z5poly3f"} <= set(functions), sorted(functions)
    assert any(i.sass.startswith("CALL") for i in functions["ka"]), [i.sass for i in functions["ka"]]
    assert {os.path.basename(i.file or "") for i in functions["_Z5poly3f"]} == {"b.cu"}
    # b.cu and c.cu both define poly3: nvlink's words, with each unit's path, and how to leave one out
    r = nvtools.compile_cubin(str(tmp_path / "a.cu"), str(tmp_path / "bad.cubin"), "sm_89",
                              units=[str(tmp_path / "b.cu"), str(tmp_path / "c.cu")])
    assert r.returncode != 0 and "Multiple definition" in r.stderr, r.stderr
    assert "c.cu" in r.stderr and nvtools.LEAVE_OUT in r.stderr and "unit2.cubin" not in r.stderr, r.stderr
    # a unit that does not compile alone: nvcc's words, then why it is a unit and how to leave it out
    (tmp_path / "d.cu").write_text("__device__ float d() { return not_declared; }\n")
    r = nvtools.compile_cubin(str(tmp_path / "a.cu"), str(tmp_path / "bad2.cubin"), "sm_89",
                              units=[str(tmp_path / "b.cu"), str(tmp_path / "d.cu")])
    assert r.returncode != 0 and "not_declared" in r.stderr, r.stderr
    assert "d.cu compiles as a translation unit of its own" in r.stderr and nvtools.LEAVE_OUT in r.stderr
