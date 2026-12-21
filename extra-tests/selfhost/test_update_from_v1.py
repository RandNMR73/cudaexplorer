"""An update from v1.0, the first public release, to this tree. v1.0's own installer makes the installation, and this
tree's installer updates and removes it, each in a process of its own. So a name that changed between the two shows up
here: the home folder and its marker, the folder of settings and tokens, the command, the service. test_selfhost.py uses
one installer for both releases, which finds whatever name it wrote itself."""
import io
import json
import os
import re
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

import test_selfhost as selfhost

REPO = Path(__file__).resolve().parents[2]
THIS_CLOUD = REPO / "studio/cloud"
#: v1.0's studio/cloud as git names that folder. The id is the same in every history that holds the same files.
V1_CLOUD = "90870f7d055fdde5522c5cf6931a12de43a08f77"
V1, NOW = "1" * 40, "2" * 40                 # the commits that the two made-up bundles name

#: what an installation keeps on disk, in systemd, in AppArmor or in an agent's settings
STORED_NAMES = ("MARKER", "UNIT", "CLOCKS_UNIT", "LAUNCHER_TAG", "APPARMOR_PROFILE", "PROFILER_LOCK_DIR", "TOKEN_ENV",
                "ENDPOINT_KEY_FILE", "KBOX_TOKENS", "PERSON_TOKENS", "BUNDLE_TOKEN_FILE", "LAYOUT_FILE", "LAYER_KEY")

#: Runs the installer of the studio/cloud folder argv[1] with the other arguments, or prints its stored names. The slow
#: parts of an install have stand-ins, the same ones as test_selfhost.py's `box`.
CHILD = f"""
import json, sys
cloud, *args = sys.argv[1:]
sys.path[:0] = [cloud + "/selfhost", cloud]
import installer
if args == ["names"]:
    names = {{name: str(getattr(installer, name)) for name in {STORED_NAMES!r}}}
    print(json.dumps(dict(names, command=str(installer.launcher_path()), config=str(installer.config_dir()))))
    sys.exit()
stand_ins = dict(
    check_box=lambda cpu_only, home: {{"glibc": "2.39", "disk_free_gb": 100.0}},
    landlock_abi=lambda: installer.PERSONAL_LANDLOCK_ABI,
    build_cuda=lambda rel, uv: (rel / "cuda/bin").mkdir(parents=True),
    build_import_ptxas=lambda *a, **k: "a stand-in", build_compiler=lambda *a, **k: "a stand-in",
    smoke=lambda *a, **k: None, bake_fastload=lambda *a, **k: None,
    start=lambda *a, **k: "running (a stand-in)", sign_in_code=lambda *a, **k: "")
for name, stand_in in stand_ins.items():
    getattr(installer, name)                 # a part under another name would run for real, so it stops here
    setattr(installer, name, stand_in)
sys.exit(installer.main(args))
"""


@pytest.fixture(scope="module")
def v1_cloud(tmp_path_factory) -> Path:
    """v1.0's studio/cloud, from the history. A checkout without that history skips, and a whole one that lacks v1.0
    fails, because then the id above is wrong and these tests would never run."""
    git = ["git", "-C", str(REPO)]
    if subprocess.run([*git, "cat-file", "-e", V1_CLOUD], capture_output=True).returncode:
        shallow = subprocess.run([*git, "rev-parse", "--is-shallow-repository"], capture_output=True, text=True).stdout
        if shallow.strip() == "false":
            pytest.fail(f"this repository has its whole history but not v1.0's studio/cloud ({V1_CLOUD})")
        pytest.skip("this checkout lacks v1.0. `git fetch --depth=1 origin tag v1.0` brings it")
    archive = subprocess.run([*git, "archive", "--format=tar", V1_CLOUD], capture_output=True, check=True).stdout
    out = tmp_path_factory.mktemp("v1.0")
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        tar.extractall(out, filter="data")
    return out


def _installer(cloud: Path, home: Path, *args: str) -> str:
    """What the installer of ``cloud`` prints with ``args``, run as a user whose home folder is ``home``."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(("XDG_", "KG_"))}
    done = subprocess.run([sys.executable, "-c", CHILD, str(cloud), *args], capture_output=True, text=True, timeout=300,
                          env=dict(env, HOME=str(home), KG_NO_SYSTEMD="1"))
    assert done.returncode == 0, done.stdout + done.stderr
    return done.stdout


def _bundle(folder: Path, cloud: Path, commit: str) -> Path:
    """A small bundle with ``cloud``'s own files, so that each release's command is its own."""
    source = (cloud / "selfhost/installer.py").read_text()
    form, layout = (re.search(rf'^{name} = "(.+?)"', source, re.M)[1] for name in ("FORMAT", "STORE_LAYOUT"))
    info = {"format": form, "commit": commit, "arches": ["sm_90a"], "python": "3.12", "glibc_needed": None,
            "stubs": False}
    tree = {f"repo/studio/cloud/{p.relative_to(cloud)}": p.read_bytes()
            for p in (*cloud.glob("*.py"), *cloud.glob("selfhost/*.py"))}
    tree["repo/studio/kernelscope/src/lineinfo_split/items/__init__.py"] = f'LAYOUT = "{layout}"\n'.encode()
    locks = {f"lock/{name}.txt": b"" for name in ("studio", "nvidia", "gcc")}
    layers = {"lock": {"lock/BUNDLE.json": json.dumps(info).encode(), **locks}, "tree": tree,
              "bin": {"bin/zstd": b"x"}, "sched": {"sched/x": b"1"},
              "schemas": {"repo/sass-isa/schemas/sm_90a/schema.json": b"{}"}}
    return selfhost._layout(folder, {name: selfhost._layer(files) for name, files in layers.items()},
                            name=f"bundle-{commit[:6]}")


def test_every_name_that_an_installation_stores_is_the_one_v1_wrote(v1_cloud, tmp_path):
    then, now = (json.loads(_installer(cloud, tmp_path, "names")) for cloud in (v1_cloud, THIS_CLOUD))
    assert now == then


@pytest.mark.tree_scan                       # it installs this tree's own studio/cloud, so any change there can break it
@pytest.mark.linux
def test_an_update_from_v1_finds_the_installation_and_keeps_what_is_in_it(v1_cloud, tmp_path, request):
    home = tmp_path / "home"
    home.mkdir()
    held = []
    request.addfinalizer(lambda: [s.close() for s in held])
    options = ["--cpu-only", "--port", str(selfhost._reserved_port(held)), "--uv", str(selfhost._fake_uv(tmp_path)),
               "--python", sys.executable]

    def folders() -> set:
        return {str(p.relative_to(home)) for d in (".local/share", ".local/bin", ".config") if (home / d).is_dir()
                for p in (home / d).iterdir()}

    _installer(v1_cloud, home, *options, "--bundle", str(_bundle(tmp_path, v1_cloud, V1)))
    install, config = home / ".local/share/cudaexplorer", home / ".config/cudaexplorer"
    command = home / ".local/bin/cudaexplorer"
    store = install / "data/kscope/data"
    store.mkdir(parents=True, exist_ok=True)
    (store / "format.json").write_text('{"layout": "kscope-items@2"}')       # as v1.0's server stamps its store
    (store / "mine.json").write_text("built under v1.0")
    (config / "endpoint-key").write_text("5" * 64)                           # as v1.0's server makes it
    (config / "endpoint-key").chmod(0o600)
    found, settings = folders(), json.loads((config / "install.json").read_text())
    tokens, agent = json.loads((config / "studio.json").read_text()), (config / "agent-token").read_bytes()
    assert found == {".local/share/cudaexplorer", ".local/bin/cudaexplorer", ".config/cudaexplorer"}

    _installer(THIS_CLOUD, home, *options, "--bundle", str(_bundle(tmp_path, THIS_CLOUD, NOW)))
    assert folders() == found, "the update made an installation of its own beside v1.0's"
    assert [selfhost._link(install / name) for name in ("previous", "current")] == [f"{V1}-cpu", f"{NOW}-cpu"]
    assert str(install) in command.read_text()
    assert (store / "mine.json").read_text() == "built under v1.0"
    assert (install / f"snapshots/{V1}-cpu/kscope/data/mine.json").read_text() == "built under v1.0"
    after = json.loads((config / "install.json").read_text())
    ports = [name for name in settings if name.endswith("port")]
    assert ports and {name: after[name] for name in ports} == {name: settings[name] for name in ports}
    kept = json.loads((config / "studio.json").read_text())
    assert {name: kept.get(name) for name in tokens} == tokens, "the update changed a token"
    assert (config / "agent-token").read_bytes() == agent
    assert (config / "endpoint-key").read_text() == "5" * 64

    _installer(THIS_CLOUD, home, "--uninstall", "--purge")
    assert folders() == set(), "the uninstall left something of v1.0's behind"
