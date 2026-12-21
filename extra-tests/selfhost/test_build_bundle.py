"""The self-host bundle's builder (studio/cloud/selfhost/build_bundle.py) and its natives (natives.py): the published
script carries the tree's installer, no layer holds a secret, natives ship only for the sources and recipe they were
built from, the locks hold the tree's own pins, and builds that share a blob cache never break each other's."""
import hashlib
import io
import json
import os
import shlex
import shutil
import subprocess
import sys
import tarfile
import threading
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SELFHOST = REPO / "studio/cloud/selfhost"

import build_bundle                                   # noqa: E402
import installer                                      # noqa: E402
import kernelgod                                      # noqa: E402
from test_selfhost import A, _layer, _supervised_viewer, kghome  # noqa: E402,F401 (kghome is a fixture)


def test_the_published_script_carries_the_trees_installer_and_the_pin(tmp_path):
    out = tmp_path / "install.sh"
    build_bundle.write_script(out, "ghcr.io/o/kernelgod-bundle@sha256:" + "1" * 64, REPO)
    text = out.read_text()
    assert "KG_EMBEDDED='1'" in text and "@INSTALLER_PY@" not in text
    assert "KG_BUNDLE_PINNED='ghcr.io/o/kernelgod-bundle@sha256:" in text
    assert "def build_release(" in text
    assert subprocess.run(["sh", "-n", str(out)]).returncode == 0
    body = text.split("<<'KG_INSTALLER_PY'\n", 1)[1].rsplit("\nKG_INSTALLER_PY\n", 1)[0]
    compile(body, "installer.py", "exec")
    standalone = tmp_path / "installer.py"
    standalone.write_text(body)
    result = subprocess.run([sys.executable, "-I", "-c",
        "import runpy,sys; runpy.run_path(sys.argv[1],run_name='published')", str(standalone)],
        cwd=tmp_path, capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr
    # the --rev tree's own copy, never this checkout's
    src = tmp_path / "tree/studio/cloud/selfhost"
    src.mkdir(parents=True)
    (src / "install.sh").write_text("#!/bin/sh\nB='@BUNDLE@' E='@EMBEDDED@'\ncat <<'KG_INSTALLER_PY'\n"
                                    "@INSTALLER_PY@\nKG_INSTALLER_PY\n")
    (src / "installer.py").write_text("print('the --rev tree')\n")
    build_bundle.write_script(out, "", tmp_path / "tree")
    assert "print('the --rev tree')" in out.read_text()


def test_the_secret_scan_covers_every_layer(tmp_path, capsys):
    stages = {n: tmp_path / n for n in ("tree", "bin", "sched", "corpus", "stubs", "lock")}
    for d in stages.values():
        d.mkdir()
    (stages["tree"] / "a.py").write_text("x = 1\n")
    assert build_bundle.scan_layers(stages) >= 0
    assert "clean in" in capsys.readouterr().out
    for name in ("sched", "corpus", "stubs"):
        leak = stages[name] / "leak.bin"
        leak.write_bytes(b"\0\0ghp_" + b"A" * 36 + b"\0")
        with pytest.raises(SystemExit, match=f"{name}: "):
            build_bundle.scan_layers(stages)
        leak.unlink()


def _sched_stage(root: Path, when: int) -> Path:
    """A sched stage as bundle_pins --install leaves one: files copied from the bundle source,
    with its times (rsync -a)."""
    d = root / "sched"
    (d / "slim").mkdir(parents=True)
    for rel, data in (("SLIM.json", b"{}"), ("bra_rules.json", b"[1]"), ("slim/floors.sm_90a.zst", b"\x28\xb5")):
        (d / rel).write_bytes(data)
        os.utime(d / rel, (when, when))
    os.utime(d / "slim", (when, when))
    return d


def _stat_state(d: Path) -> dict:
    """What the stamp binds (bundle_pins.bundle_state): each checked path's size and mtime."""
    return {p.relative_to(d).as_posix(): (p.stat().st_size, p.stat().st_mtime_ns)
            for p in [d / "SLIM.json", d / "bra_rules.json", d / "slim", *(d / "slim").iterdir()]}


def test_an_installed_sched_layer_keeps_the_times_its_stamp_binds_and_its_digest(tmp_path):
    t = build_bundle.LAYER_MTIME
    d = _sched_stage(tmp_path / "stage", 1_781_090_543)
    build_bundle.set_times(d, t)
    stamped = _stat_state(d)                                   # what --check --stamp records
    dg, _size, _raw = build_bundle.tar_gz(tmp_path / "stage", tmp_path / "sched.tar.gz", t)
    installer.extract(tmp_path / "sched.tar.gz", tmp_path / "rel")
    assert _stat_state(tmp_path / "rel/sched") == stamped
    # the same part staged at another time, by another commit's build, is the same blob
    d2 = _sched_stage(tmp_path / "stage2", 1_790_000_000)
    build_bundle.set_times(d2, t)
    assert build_bundle.tar_gz(tmp_path / "stage2", tmp_path / "sched2.tar.gz", t)[0] == dg
    # without the times set first, the extract no longer matches what was stamped
    d3 = _sched_stage(tmp_path / "stage3", 1_781_090_543)
    before = _stat_state(d3)
    build_bundle.tar_gz(tmp_path / "stage3", tmp_path / "sched3.tar.gz", t)
    installer.extract(tmp_path / "sched3.tar.gz", tmp_path / "rel3")
    assert _stat_state(tmp_path / "rel3/sched") != before


def test_setting_the_sched_times_never_touches_a_file_linked_from_outside(tmp_path):
    d = _sched_stage(tmp_path / "stage", 1_781_090_543)
    (tmp_path / "source.zst").write_bytes(b"x")
    os.link(tmp_path / "source.zst", d / "slim/linked.zst")
    with pytest.raises(SystemExit, match="2 links"):
        build_bundle.set_times(d, build_bundle.LAYER_MTIME)
    assert (tmp_path / "source.zst").stat().st_mtime != build_bundle.LAYER_MTIME


def _natives_tar(tmp: Path, names, **man) -> Path:
    files, man = {}, {"files": {}, **man}
    for n in names:
        data = f"native {n}".encode()
        files[f"bin/{n}"] = data
        man["files"][n] = {"path": f"bin/{n}", "sha256": hashlib.sha256(data).hexdigest()}
    files["MANIFEST.json"] = json.dumps(man).encode()
    p = tmp / f"natives-{len(names)}-{len(list(tmp.glob('natives-*')))}.tar.gz"
    p.write_bytes(_layer(files))
    return p


RECIPE = "a" * 64


def _stub_natives(paths=("cudaparsers",), recipe=RECIPE) -> str:
    """A natives.py with the constants build_bundle reads and the `recipe` command it runs."""
    return (f"import json, sys\nSOURCE_PATHS = {tuple(paths)!r}\n"
            f"if sys.argv[1:] == ['recipe']:\n    print(json.dumps({{'recipe_sha256': {recipe!r}}}))\n")


@pytest.fixture
def native_repo(tmp_path, monkeypatch):
    """A repo whose natives.py names cudaparsers as its only native source. The tarball is built
    at "built"; each other commit branches from "docs", which changes only a doc: "native" changes
    a native source, "recipe" the recipe, "grown" adds extra/ to SOURCE_PATHS with a file in it,
    and "other" changes other/, which only a manifest's own source_paths names. Its tarballs hold
    stand-ins, so the native libraries' load check (check_rust_libs, which scripts/test_native_libs.py
    runs on real builds) is a stand-in too."""
    monkeypatch.setattr(build_bundle, "check_rust_libs", lambda *a: None)
    repo = tmp_path / "repo"
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t",
               GIT_COMMITTER_EMAIL="t@t")

    def git(*args):
        return subprocess.run(["git", "-C", str(repo), *args], check=True, env=env,
                              capture_output=True, text=True).stdout.strip()

    def commit(files, base=None):
        if base:
            git("checkout", "-q", "--detach", base)
        for path, text in files.items():
            (repo / path).parent.mkdir(parents=True, exist_ok=True)
            (repo / path).write_text(text)
            git("add", path)
        git("commit", "-q", "-m", ", ".join(files))
        return git("rev-parse", "HEAD")

    repo.mkdir()
    git("init", "-q")
    nat = "studio/cloud/selfhost/natives.py"
    shas = {"built": commit({nat: _stub_natives(), "cudaparsers/edit.rs": "1", "other/z": "1"})}
    shas["docs"] = commit({"README.md": "docs"})
    shas["native"] = commit({"cudaparsers/edit.rs": "2"}, shas["docs"])
    shas["recipe"] = commit({nat: _stub_natives(recipe="b" * 64)}, shas["docs"])
    shas["grown"] = commit({nat: _stub_natives(("cudaparsers", "extra")), "extra/y": "1"}, shas["docs"])
    shas["other"] = commit({"other/z": "2"}, shas["docs"])
    return repo, shas


def _export(repo: Path, sha: str, dst: Path) -> Path:
    """The shipped commit's tree, as the builder exports it (git archive)."""
    if not dst.exists():
        dst.mkdir(parents=True)
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        arc = subprocess.run(["git", "-C", str(repo), "archive", "--format=tar", sha],
                             check=True, capture_output=True, env=env).stdout
        with tarfile.open(fileobj=io.BytesIO(arc)) as tf:
            tf.extractall(dst, filter="data")
    return dst


def _from_tar(tmp_path, native_repo, names, rev, **man):
    repo, shas = native_repo
    man.setdefault("commit", shas["built"])
    man.setdefault("recipe_sha256", RECIPE)
    tar = _natives_tar(tmp_path, names, **man)
    return build_bundle.natives_from_tar(tar, tmp_path / f"keep-{tar.stem}", shas[rev],
                                         _export(repo, shas[rev], tmp_path / f"src-{rev}"), repo)


def test_a_partial_natives_set_is_refused_naming_each_missing_one(tmp_path, native_repo):
    names = list(build_bundle.NATIVES)
    assert sorted(_from_tar(tmp_path, native_repo, names, "built")) == sorted(names)
    part = [n for n in names if n not in ("zstd", "kbox_worker_daemon")]
    with pytest.raises(SystemExit, match="partial set: it has no zstd, kbox_worker_daemon"):
        _from_tar(tmp_path, native_repo, part, "built")


def test_natives_built_from_other_native_sources_are_refused(tmp_path, native_repo):
    names = list(build_bundle.NATIVES)
    # a later commit that changes no native source ships the same natives
    assert sorted(_from_tar(tmp_path, native_repo, names, "docs")) == sorted(names)
    with pytest.raises(SystemExit, match=r"1 native source file\(s\) differ at .*cudaparsers/edit.rs"
                                         r".*natives.py build --sha"):
        _from_tar(tmp_path, native_repo, names, "native")
    # the shipped commit's own SOURCE_PATHS count, read from its tree
    with pytest.raises(SystemExit, match=r"differ at .*\(extra/y\)"):
        _from_tar(tmp_path, native_repo, names, "grown")
    # and so do the paths the manifest says the build read
    assert sorted(_from_tar(tmp_path, native_repo, names, "other")) == sorted(names)
    with pytest.raises(SystemExit, match=r"differ at .*\(other/z\)"):
        _from_tar(tmp_path, native_repo, names, "other", source_paths=["other"])
    # a manifest path is a path, never git pathspec magic that drops a real change
    with pytest.raises(SystemExit, match=r"differ at .*cudaparsers/edit.rs"):
        _from_tar(tmp_path, native_repo, names, "native", source_paths=[":(exclude)cudaparsers"])


def test_natives_from_another_recipe_are_refused(tmp_path, native_repo):
    names = list(build_bundle.NATIVES)
    with pytest.raises(SystemExit, match=r"built by another recipe \(aaaaaaaaaaaa\) .* \(bbbbbbbbbbbb\)"):
        _from_tar(tmp_path, native_repo, names, "recipe")
    with pytest.raises(SystemExit, match=r"built by another recipe \(None\)"):
        _from_tar(tmp_path, native_repo, names, "docs", recipe_sha256=None)


@pytest.mark.parametrize("commit", ["", "--no-patch", "--output=x", "-R", "HEAD", 12345, None])
def test_a_manifest_commit_that_is_not_a_sha_is_refused_by_name(tmp_path, native_repo, commit):
    with pytest.raises(SystemExit, match="names no commit sha"):
        _from_tar(tmp_path, native_repo, list(build_bundle.NATIVES), "native", commit=commit)
    assert not (tmp_path / "x").exists() and not (Path.cwd() / "x").exists()


def test_an_unknown_commit_and_an_inherited_git_dir(tmp_path, native_repo, monkeypatch):
    names = list(build_bundle.NATIVES)
    with pytest.raises(SystemExit, match="cannot compare the commit it was built from"):
        _from_tar(tmp_path, native_repo, names, "built", commit="7" * 40)
    # a GIT_DIR inherited from a hook names another repo; the check still reads the one it was given
    other = tmp_path / "other-repo"
    subprocess.run(["git", "init", "-q", str(other)], check=True)
    monkeypatch.setenv("GIT_DIR", str(other / ".git"))
    assert sorted(_from_tar(tmp_path, native_repo, names, "docs")) == sorted(names)


def test_a_shipped_natives_py_the_check_cannot_read_is_refused_by_name(tmp_path):
    for i, text in enumerate(["", "SOURCE_PATHS = _A + ('x',)\n", "SOURCE_PATHS = ()\n"]):
        src = tmp_path / f"src{i}"
        (src / "studio/cloud/selfhost").mkdir(parents=True)
        (src / "studio/cloud/selfhost/natives.py").write_text(text)
        with pytest.raises(SystemExit, match="natives cannot be checked"):
            build_bundle._natives_constants(src)
    with pytest.raises(SystemExit, match="natives cannot be checked"):
        build_bundle._natives_constants(tmp_path / "no-natives-py")
    # an annotated assignment is read like a plain one
    (tmp_path / "src9/studio/cloud/selfhost").mkdir(parents=True)
    (tmp_path / "src9/studio/cloud/selfhost/natives.py").write_text(
        "SOURCE_PATHS: tuple = ('a',)\n")
    assert build_bundle._natives_constants(tmp_path / "src9") == ("a",)


def test_the_recipe_command_prints_this_trees_recipe_hash():
    run = [sys.executable, str(SELFHOST / "natives.py"), "recipe"]
    got = [json.loads(subprocess.run(run, cwd=REPO, check=True, capture_output=True, text=True,
                                     timeout=120).stdout)["recipe_sha256"] for _ in range(2)]
    assert got[0] == got[1] and len(got[0]) == 64 and int(got[0], 16) >= 0
    assert build_bundle._recipe_sha256(REPO) == got[0]


def test_the_natives_recipe_and_their_nvdisasm_ignore_the_oracle_selection():
    """natives.py reads nvdisasm only for cudaparsers' tests, so a building shell's KG_ORACLE_BUILD
    neither moves its pin nor makes the recipe refuse for a wheel it has no sha256 of."""
    run = [sys.executable, str(SELFHOST / "natives.py"), "recipe"]
    env = {k: v for k, v in os.environ.items() if k not in ("KG_ORACLE_BUILD", "KG_TOOLKIT_EPOCH")}
    got = [subprocess.run(run, cwd=REPO, capture_output=True, text=True, timeout=120, env={**env, **extra})
           for extra in ({}, {"KG_ORACLE_BUILD": "13.5.37"})]
    assert [r.returncode for r in got] == [0, 0], got[1].stdout + got[1].stderr
    assert got[0].stdout == got[1].stdout
    probe = ("import sys; sys.path[:0] = sys.argv[1:]; import natives; "
             "print([r.split(' ')[0] for r in natives._wheel_requirements() if 'nvdisasm' in r])")
    pythonpath = [str(SELFHOST), str(REPO / "studio/kerneltools/python"), str(REPO / "core")]
    out = subprocess.run([sys.executable, "-c", probe, *pythonpath], cwd=REPO, capture_output=True, text=True,
                         timeout=120, env={**env, "KG_ORACLE_BUILD": "13.5.37"})
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "['nvidia-cuda-nvdisasm==13.5.37']"


def test_kg_edge_is_built_with_the_natives_and_ships_in_bin_where_the_gateway_install_takes_it():
    """kg-edge, the gateway in Rust that proxy.py execs, is a native: its sources are natives sources (so a hot
    update that changes them needs a full bundle), natives.py builds and collects it, and the bundle puts it in the
    release's bin/, where an operator takes it from to install beside proxy.py."""
    import natives
    assert "studio/gateway/kg-edge" in natives.SOURCE_PATHS
    step, = [s for s in natives.STEPS if s[0] == "kg-edge"]
    assert step[1] == "src/studio/gateway/kg-edge" and "cargo build --release --locked" in step[2]
    assert natives.COLLECT["bin/kg-edge"] == "src/studio/gateway/kg-edge/target/release/kg-edge"
    assert build_bundle.NATIVES["kg-edge"] == "bin/kg-edge"


def test_the_kernelbox_worker_ships_in_bin_where_path_finds_it(tmp_path):
    assert build_bundle.NATIVES["kbox_worker_daemon"] == "bin/kbox_worker_daemon"
    # kernelbox's own lookup, from a package whose build path holds no worker (as in a release)
    pkg = tmp_path / "py/kernelbox"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("")
    src = REPO / "studio/kernelbox/python/kernelbox"
    for n in ("_runtime_paths.py", "_compile_helpers.py"):
        shutil.copyfile(src / n, pkg / n)
    rel_bin = tmp_path / "rel/bin"
    rel_bin.mkdir(parents=True)
    (rel_bin / "kbox_worker_daemon").write_text("#!/bin/sh\n")
    (rel_bin / "kbox_worker_daemon").chmod(0o755)
    env = kernelgod.child_env(tmp_path / "rel", {"cpu_only": True}, ports={})
    env["PYTHONPATH"] = f"{tmp_path / 'py'}:{REPO / 'studio/kerneltools/python'}"
    r = subprocess.run([sys.executable, "-c", "from kernelbox._runtime_paths import _find_worker_daemon as f; print(f())"],
                       cwd=tmp_path, env=env, capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == str(rel_bin / "kbox_worker_daemon")


def test_a_private_viewer_without_a_subset_gets_no_bundled_search_helper(tmp_path, kghome, monkeypatch):
    root = kghome / "current"
    src = tmp_path / "src"
    engine = src / "studio/kernelbox/build/modal-bins/sass"
    engine.parent.mkdir(parents=True)
    engine.write_bytes(b"sass")
    (src / "cudaparsers").mkdir()
    (src / "cudaparsers/LICENSE").write_text("license")
    with monkeypatch.context() as m:
        m.setattr(build_bundle, "pinned_sass", lambda src: engine)
        m.setattr(build_bundle, "host_natives", lambda *a: {"cuda-edit": engine})
        build_bundle.stage_bin(src, root, None, True, A)
    (root / ".complete").write_text(json.dumps({"commit": A}))
    monkeypatch.delenv("VIEWER_PUBLIC", raising=False)
    monkeypatch.delenv("CORPUS_INDEX_BIN", raising=False)
    viewer = _supervised_viewer(kghome)
    assert viewer.argv[viewer.argv.index("--corpus") + 1] == "auto"
    assert viewer.argv[viewer.argv.index("--corpus-expected") + 1] == "0"
    assert "CORPUS_INDEX_BIN" not in viewer.env
    assert shutil.which("corpus-index", path=viewer.env["PATH"]) != str(root / "bin/corpus-index")
    assert shutil.which("cuda-edit", path=viewer.env["PATH"]) == str(root / "bin/cuda-edit")


# what a shell can set to choose another toolkit or oracle, which moves the pins of a build that reads it
PIN_CHOICES = ("KG_ORACLE_BUILD", "KG_TOOLKIT_EPOCH", "KBOX_CUDA_TOOLKIT_VERSION", "KBOX_CUDA_CCCL_VERSION")


@pytest.mark.parametrize("shell", [{}, {"KG_TOOLKIT_EPOCH": "13.4"}, {"KG_ORACLE_BUILD": "13.4.92"},
                                   {"KBOX_CUDA_TOOLKIT_VERSION": "13.4.92"},
                                   {"KBOX_CUDA_CCCL_VERSION": "13.3.4.0.0"}])
def test_a_bundle_pins_every_nvidia_wheel_as_the_tree_does_whatever_the_building_shell_selects(shell, monkeypatch):
    """The bundle's wheels are the tree's own pins, nvdisasm, the ISA oracle, at 13.5.37 among them, and the
    shell that builds never moves them."""
    for name in PIN_CHOICES:
        monkeypatch.delenv(name, raising=False)
    for name, value in shell.items():
        monkeypatch.setenv(name, value)
    pins = build_bundle.nvidia_pins(REPO)
    assert [p for p in pins if p.startswith("nvidia-cuda-nvdisasm==")] == ["nvidia-cuda-nvdisasm==13.5.37"]
    probe = ("import json, sys; sys.path[:0] = sys.argv[1:]; from kerneltools import cuda_toolchain as t; "
             "print(json.dumps(t.pin_requirements()))")
    env = {k: v for k, v in os.environ.items() if k not in PIN_CHOICES}
    tree = json.loads(subprocess.run([sys.executable, "-c", probe, str(REPO / "studio/kerneltools/python"),
                                      str(REPO / "core")], env=env, check=True, capture_output=True, text=True,
                                     timeout=120).stdout)
    assert pins == tree


def test_the_gpu_lock_adds_the_kept_wheels_without_their_dependencies_and_torch_by_its_url(tmp_path, monkeypatch):
    """The studio set is this tree's real scripts/venv_requirements.txt, so a GPU extra the tree does not pin, or
    pins at another version than the studio set, fails here and not in a bundle build."""
    studio = tmp_path / "studio.txt"
    studio.write_text("".join(f"{r} \\\n    --hash=sha256:aa\n" for r in build_bundle.requirements(REPO)))
    kept = tmp_path / "kept.txt"
    kept.write_text("pyyaml==6.0.3\nsympy==1.14.0\ntorch==2.12.1+cu132\n")
    asked = {}

    def fake_lock(reqs, out, *, no_deps=False):
        asked.update(reqs=reqs, no_deps=no_deps)
        out.write_text("".join(f"{r} \\\n    --hash=sha256:bb\n" for r in reqs))
    monkeypatch.setattr(build_bundle, "lock", fake_lock)
    monkeypatch.setattr(build_bundle, "torch_wheel", lambda pin: f"torch @ https://x/{pin} --hash=sha256:cc")
    out = tmp_path / "gpu.txt"
    build_bundle.gpu_lock(kept, studio, out)
    assert asked["no_deps"] is True
    assert asked["reqs"] == ["sympy==1.14.0", "cuda-python==13.4.1", "cuda-core==1.2.0", "nvidia-ml-py==13.610.43"]
    text = out.read_text()
    assert text.startswith(studio.read_text()) and text.count("pyyaml==") == 1
    assert text.rstrip().endswith("torch @ https://x/torch==2.12.1+cu132 --hash=sha256:cc")
    kept.write_text("sympy==1.14.0\n")
    with pytest.raises(SystemExit, match="0 torch pins"):
        build_bundle.gpu_lock(kept, studio, out)
    kept.write_text("PyYAML==6.0.2\ntorch==2.12.1+cu132\n")         # another spelling, another version
    with pytest.raises(SystemExit, match="pin different versions"):
        build_bundle.gpu_lock(kept, studio, out)


def test_the_gpu_extras_stay_out_of_the_hosted_image_and_match_its_cuda_bindings():
    """The hosted CPU image installs every line of scripts/venv_requirements.txt, so the GPU extras live in
    build_bundle.GPU_EXTRAS. They install without their dependencies, so the cuda-python metapackage's own
    requirement, cuda-bindings at its major.minor, is checked against the studio set here."""
    studio = dict(r.split("==", 1) for r in build_bundle.requirements(REPO))
    assert not set(build_bundle.GPU_EXTRAS) & set(studio)
    minor = lambda v: v.split(".")[:2]                                  # noqa: E731
    assert minor(build_bundle.GPU_EXTRAS["cuda-python"]) == minor(studio["cuda-bindings"])


@pytest.mark.tree_scan
def test_the_native_sources_hold_every_file_the_make_steps_read(tmp_path):
    """The make steps compile from `git archive` of natives.py's SOURCE_PATHS alone. For each of
    its make steps, make -n must find every prerequisite in a copy of those paths, and every repo file
    the step's compiles read must be in the copy. The compiles are the ones make -n -B prints in the
    repo's own tree, and gcc -MM there resolves each header from the file that includes it, so a
    header reached only through another header counts too. A file outside the repo (cuda.h) does not."""
    import natives
    listed = subprocess.run(["git", "-C", str(REPO), "ls-files", "-z", "--", *natives.SOURCE_PATHS],
                            capture_output=True, check=True).stdout.decode().split("\0")
    for name in filter(None, listed):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        # a link stays a link, as in the archive (sass_engine's regen-rs names a directory outside these paths)
        shutil.copy2(REPO / name, tmp_path / name, follow_symlinks=False)
    steps = [(d.removeprefix("src/"), shlex.split(cmd.splitlines()[0])) for _n, d, cmd in natives.STEPS
             if d.startswith("src/") and cmd.startswith("make ")]
    assert len(steps) >= 2, steps                  # seedmix and the worker
    root, missing, refused = REPO.resolve(), set(), []
    for rel, argv in steps:
        targets = [a for a in argv[1:] if "=" not in a and not a.startswith("-")]
        made = subprocess.run(["make", "-n", *targets, "CC=gcc"], cwd=tmp_path / rel,
                              capture_output=True, text=True)
        if made.returncode:
            refused.append(made.stderr[-300:])
        plan = subprocess.run(["make", "-n", "-B", *targets, "CC=gcc"], cwd=REPO / rel,
                              capture_output=True, text=True, check=True).stdout
        for words in (shlex.split(ln) for ln in plan.splitlines() if ln.startswith("gcc ")):
            flags = [w for w in words if w.startswith(("-I", "-D"))]
            for src in (w for w in words if w.endswith(".c")):
                deps = subprocess.run(["gcc", "-MM", "-MG", *flags, src], cwd=REPO / rel,
                                      capture_output=True, text=True, check=True).stdout
                for dep in deps.replace("\\\n", " ").split()[1:]:
                    p = (REPO / rel / dep).resolve()
                    if p.is_file() and p.is_relative_to(root) and not (tmp_path / p.relative_to(root)).is_file():
                        missing.add(p.relative_to(root).as_posix())
    assert not refused and not missing, (sorted(missing), refused)


def test_a_natives_directory_gives_the_newest_tarball_that_holds_the_commits_natives(tmp_path, native_repo):
    repo, shas = native_repo
    names = list(build_bundle.NATIVES)
    store = tmp_path / "natives"
    (store / "old").mkdir(parents=True)
    (store / "new").mkdir()
    good = _natives_tar(store / "old", names, commit=shas["built"], recipe_sha256=RECIPE)
    stale = _natives_tar(store / "new", names, commit=shas["built"], recipe_sha256="c" * 64)
    os.utime(good, (1, 1))                                   # the stale one is newer: it is passed over
    src = _export(repo, shas["docs"], tmp_path / "src-docs")
    assert build_bundle.pick_natives(store, shas["docs"], src, repo) == good
    # a commit that changed a native source has none here: refused at once, naming the build to run
    with pytest.raises(SystemExit, match=rf"no natives under .* hold {shas['native'][:10]}'s: run natives.py "
                                         rf"build --sha {shas['native'][:10]}"):
        build_bundle.pick_natives(store, shas["native"], _export(repo, shas["native"], tmp_path / "src-n"), repo)


def test_a_layer_blob_is_reused_while_its_input_holds_and_built_again_once_it_changes(tmp_path, monkeypatch):
    out, work, cache = tmp_path / "out", tmp_path / "work", build_bundle.BlobCache(tmp_path / "cache")
    work.mkdir()
    stage = tmp_path / "stage-sched"
    (stage / "sched").mkdir(parents=True)
    (stage / "sched/a.zst").write_bytes(b"floors")
    first = build_bundle.layer_blob("sched", stage, work, out, cache)
    assert first[3] == "compressed"
    again = build_bundle.layer_blob("sched", stage, work, out, cache)
    assert again[3] == "reused" and again[:3] == first[:3]
    (stage / "sched/a.zst").write_bytes(b"floorz")             # rewritten in place, same size
    changed = build_bundle.layer_blob("sched", stage, work, out, cache)
    assert changed[3] == "compressed" and changed[2] != first[2]
    # a cached blob that is not its digest any more is never served
    (cache.root / "blobs" / changed[0]).write_bytes(b"damaged")
    assert build_bundle.layer_blob("sched", stage, work, out, cache)[3] == "compressed"
    # bounded: the newest KEEP entries stay, and blobs no entry names go
    monkeypatch.setattr(build_bundle.BlobCache, "KEEP", 1)
    os.utime(cache.root / f"{first[2]}.json", (1, 1))
    cache.sweep()
    assert [p.name for p in cache.root.glob("*.json")] == [f"{changed[2]}.json"]
    assert [p.name for p in (cache.root / "blobs").iterdir()] == [changed[0]]


def test_the_tree_ships_its_schemas_in_a_layer_of_their_own(tmp_path, monkeypatch):
    src = tmp_path / "src"
    for rel in ("studio/a.py", "sass-isa/schemas/sm_90a/schema.json", "sass-isa/tools/b.py"):
        (src / rel).parent.mkdir(parents=True, exist_ok=True)
        (src / rel).write_text(rel)
    monkeypatch.setattr(build_bundle.bt, "studio_filter", lambda s: (lambda p: False))
    monkeypatch.setattr(build_bundle.bt, "gather", lambda s, ignore: [
        Path("studio/a.py"), Path("sass-isa/schemas/sm_90a/schema.json"), Path("sass-isa/tools/b.py")])
    tree, schemas = tmp_path / "tree", tmp_path / "schemas"
    assert build_bundle.stage_tree(src, tree, schemas) == 3
    assert sorted(p.relative_to(tree).as_posix() for p in tree.rglob("*") if p.is_file()) == \
        ["repo/sass-isa/tools/b.py", "repo/studio/a.py"]
    assert [p.relative_to(schemas).as_posix() for p in schemas.rglob("*") if p.is_file()] == \
        ["repo/sass-isa/schemas/sm_90a/schema.json"]


def test_a_cache_entry_whose_blob_is_another_layers_is_not_used(tmp_path):
    cache = build_bundle.BlobCache(tmp_path / "cache")
    blobs = {}
    for name, body in (("a", b"VALUE = 1\n"), ("b", b"VALUE = 2\n")):
        stage = tmp_path / name
        stage.mkdir()
        (stage / "v.py").write_bytes(body)
        dg, size, raw = build_bundle.tar_gz(stage, tmp_path / f"{name}.tar.gz", build_bundle.LAYER_MTIME)
        cache.put(raw, tmp_path / f"{name}.tar.gz", dg, size)
        blobs[name] = (raw, dg, size)
    assert cache.get(blobs["b"][0])[1] == blobs["b"][1]
    # b's entry pointing at a's blob, whose own digest checks: refused, since its tar is not b's
    (tmp_path / "cache" / f"{blobs['b'][0]}.json").write_text(
        json.dumps({"digest": blobs["a"][1], "size": blobs["a"][2]}))
    assert cache.get(blobs["b"][0]) is None


def test_an_older_revs_bundle_is_written_in_the_format_its_own_installer_reads(tmp_path):
    assert build_bundle.bundle_format(REPO) == build_bundle.FORMAT
    old = tmp_path / "studio/cloud/selfhost"
    old.mkdir(parents=True)
    (old / "installer.py").write_text('FORMAT = "kernelgod-bundle@1"\n')
    assert build_bundle.bundle_format(tmp_path) == build_bundle.FORMAT_V1
    assert build_bundle.FORMAT_V1 in installer.FORMATS                       # the new installer reads both


def test_builds_sharing_a_blob_cache_never_break_each_others_put_get_or_sweep(tmp_path, monkeypatch):
    cache = build_bundle.BlobCache(tmp_path / "cache")
    stage = tmp_path / "s"
    stage.mkdir()
    (stage / "v.py").write_bytes(b"VALUE = 1\n")
    dg, size, raw = build_bundle.tar_gz(stage, tmp_path / "a.tar.gz", build_bundle.LAYER_MTIME)
    real = os.link
    raced = []

    def another_put_first(a, b, **kw):
        # a second build puts the same blob and its entry, whole, between this put's look for the
        # blob and its link, so this put's link finds the name taken
        monkeypatch.setattr(build_bundle.os, "link", real)
        t = threading.Thread(target=cache.put, args=(raw, tmp_path / "a.tar.gz", dg, size))
        t.start()
        t.join()
        try:
            real(a, b, **kw)
        except FileExistsError:
            raced.append(b)
            raise
    monkeypatch.setattr(build_bundle.os, "link", another_put_first)
    cache.put(raw, tmp_path / "a.tar.gz", dg, size)
    assert raced == [tmp_path / "cache/blobs" / dg]
    # the other build's link stays: a taken name is not copied over
    assert os.stat(raced[0]).st_ino == os.stat(tmp_path / "a.tar.gz").st_ino
    assert cache.get(raw)[1] == dg
    # another build's sweep takes the entry after this one checked it: a miss, not a crash
    checked = build_bundle.blob_digests
    def swept_meanwhile(blob):
        out = checked(blob)
        (tmp_path / "cache" / f"{raw}.json").unlink()
        return out
    monkeypatch.setattr(build_bundle, "blob_digests", swept_meanwhile)
    assert cache.get(raw) is None
    monkeypatch.setattr(build_bundle, "blob_digests", checked)
    # another build's sweep takes an entry between this sweep's listing and its look at it
    cache.put(raw, tmp_path / "a.tar.gz", dg, size)
    gone = tmp_path / "cache" / ("0" * 64 + ".json")
    gone.write_text("{}")
    real_stat = Path.stat

    def stat(self, *a, **k):
        if self == gone:
            raise FileNotFoundError(self)
        return real_stat(self, *a, **k)
    with pytest.MonkeyPatch.context() as m:
        m.setattr(Path, "stat", stat)
        cache.sweep()
    assert cache.get(raw)[1] == dg
    # a sweep spares a .part in progress, and takes one a crashed build left
    fresh, stale = tmp_path / "cache/blobs/x.1.2.part", tmp_path / "cache/blobs/y.1.2.part"
    fresh.write_bytes(b"in progress")
    stale.write_bytes(b"crashed")
    old = time.time() - build_bundle.PART_AGE_S - 60
    os.utime(stale, (old, old))
    cache.sweep()
    assert fresh.exists() and not stale.exists()
