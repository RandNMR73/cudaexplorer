"""The names a kernel's files may take: names.py file_name_error, which the serve asks of each name new to a kernel or a
project, and webui/pairfolder.js writable, which the page asks of each file before it writes it to a person's disk.
The two answer alike, and a kernel or project that holds another name already keeps building and saving."""
import json
import os
from pathlib import Path
import shutil
import subprocess

import pytest

from lineinfo_split.names import artifact_name, file_name_error
from lineinfo_split.serve.catalog_ops import _build_request_error
from lineinfo_split.serve.project_ops import _op_project_load, _op_project_save
from lineinfo_split.serve.recompile import _op_recompile
from lineinfo_split.serve.validate import _OpConfig, _materialize_files, _relpath_error

PAIR_FOLDER = Path(__file__).parents[2] / "studio/kernelscope/webui/pairfolder.js"
needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")


def page(script):
    """What `script` prints as JSON, with the page's pairfolder.js logic as L."""
    done = subprocess.run(["node", "-e", f"const L = require({json.dumps(str(PAIR_FOLDER))}).logic; {script}"],
                          capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


PLAIN = ["k.cu", "K.CU", "inc/h.cuh", "a_b-c.9/x.cu", "sub.dir/f.hpp", "x.cuinc", "_up/u.h", "k.cu.orig",
         "t.inl", "weights.bin", "lut.csv", "k.ptx", "objects/a.h", "refs/heads/b.inc", "console.cu", "com10.h", "agents.cu"]
REFUSED = [
    # a leading dot, on a folder or the file
    ".git/config", ".claude/settings.json", ".vscode/tasks.json", ".hidden.cu", "a/.x/k.cu", ".cu", ".git/objects/a.h",
    # no extension, or one that no kernel uses
    "HEAD", "config", "hooks/post-checkout", "Makefile", "k", "CMakeLists.txt", "package.json", "json.py", "run.sh",
    "notes.md", "k.cu.exe", "x.toml",
    # an agent's guide, whatever the case, and a folder of that name
    "AGENTS.md", "agents.MD", "CLAUDE.md", "Claude.Local.md", "GEMINI.md", "docs/AGENTS.md", "AGENTS.md/x.cu",
    "AGENTS.override.md/x.cu", "qwen.md/x.cu", "WARP.md/x.cu", "crush.md/x.cu", "crush.local.md/x.cu", "crush.json/x.cu",
    "opencode.json/x.cu", "opencode.jsonc/x.cu",
    # a path that is not a plain relative one
    "", "/etc/x.cu", "../x.cu", "a/../x.cu", "./x.cu", "a//x.cu", "a/", "a\\x.cu", "C:x.cu", "C:/x.cu", "k.cu\n", "a\n/k.cu",
    # a Windows device, a name Windows trims or shortens, and a character that is no plain one
    "aux.cu", "NUL.h", "con/k.cu", "com1.inc", "Lpt9.x.cu", "aux .cu", "k.cu.", "k.cu ", "a./k.cu", "a /k.cu", " k.cu", "a b.cu",
    "GIT~1/config.h", "k$(x).cu", "k`x`.cu", "-k.cu", "k\u200c.cu", "\u200c.git/a.h", "k\u202ecu.h", "k:x.cu",
    "c++/v.h", "vec.h++",
]


def test_the_serve_takes_the_plain_names_and_no_other():
    assert {n: file_name_error(n) for n in PLAIN if file_name_error(n)} == {}
    assert [n for n in REFUSED if file_name_error(n) is None] == []
    assert [n for n in PLAIN if _relpath_error(n)] == []        # a build takes each as a posted path too


@needs_node
def test_the_page_writes_the_names_the_serve_takes_and_no_other():
    got = page(f"const names = {json.dumps(PLAIN + REFUSED)};"
               "console.log(JSON.stringify(names.map(n => L.writable(n))));")
    assert got == [True] * len(PLAIN) + [False] * len(REFUSED), \
        [n for n, w in zip(PLAIN + REFUSED, got) if w != (n in PLAIN)]


@needs_node
def test_the_guides_facts_stay_on_their_line():
    """A kernel's own words (its function's name, its files') go into the agent's guide as one code span each."""
    text = page('console.log(JSON.stringify(L.guideText('
                '"{{function}} {{files}}", {function: "k`\\n# x|y", files: ["a.cu\\r\\nb"]}, "")));')
    assert text == "`k__#_x_y` `a.cu__b`"


@needs_node
def test_a_folder_keeps_only_the_targets_it_can_make_again():
    """A target that names a file the page leaves out of the folder would refuse the whole project made from it."""
    held = [{"id": "a", "main": "k.cu"}, {"id": "c", "main": "k.cu", "split": {"files": ["h.cuh"]}}]
    lost = [{"id": "b", "main": "aux.cu"}, {"id": "d", "main": "k.cu", "split": {"files": ["h.cuh", "aux.cuh"]}}]
    doc = {"id": "p", "name": "p", "files": {"k.cu": {}, "aux.cu": {}, "h.cuh": {}, "aux.cuh": {}}, "created_ns": 1,
           "updated_ns": 2, "dims": {"N": 4}, "targets": held + lost}
    kept = page(f"console.log(JSON.stringify(L.folderDoc({json.dumps(doc)})));")
    assert kept == {"name": "p", "dims": {"N": 4}, "targets": held}


@needs_node
@pytest.mark.parametrize("name", ["kgo.py", "Go", "kscope-guide.md", "AGENTS.md", "claude.md/x.h"])
def test_a_folder_whose_kernel_takes_one_of_the_pages_own_names_is_refused(name):
    project = {"schema": "kscope-project@1", "file": "k.json", "files": ["k.cu", name]}
    workspace = {"schema": "kscope-workspace@1", "project": "p", "name": "k", "files": ["k.cu", name]}
    said = page('const said = (f) => { try { f(); '
                'return null; } catch (e) { return e.message; } };'
                f"console.log(JSON.stringify([said(() => L.checkProject({json.dumps(json.dumps(project))})), "
                f"said(() => L.checkWorkspace({json.dumps(json.dumps(workspace))}, () => ''))]));")
    assert [name in (s or "") and "keeps for its own files" in s for s in said] == [True, True], said


def _cfg(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    return _OpConfig(workdir=str(tmp_path / "w"), data_dir=str(data), arch="sm_89", gpu_type="L4", sources={}, cubins={})


KERNEL = "__global__ void k(int* p) { p[0] = 1; }\n"


@pytest.mark.parametrize("name, acted_on", [("AGENTS.md", True), (".git/config", True), ("HEAD", True), ("notes.md", False)])
def test_a_new_name_is_refused_and_one_already_held_stays(tmp_path, name, acted_on):
    """``acted_on``: git or an agent acts on the name (names.carried_name_error)."""
    cfg = _cfg(tmp_path)

    def save(files):
        return _op_project_save(cfg, {"id": "p", "project": {
            "schema": "lineinfo-split/project@2", "name": "p", "files": files, "targets": [{"id": "t", "main": "k.cu"}]}})

    # a project, a new kernel's dry run and a build each refuse the new name, and nothing is written
    code, reply = save({"k.cu": KERNEL, name: "x"})
    assert code == 400 and repr(name) in reply["error"], reply
    assert _op_project_load(cfg, {"id": "p"})[1]["ok"] is False
    files = {"k.cu": KERNEL, name: "x"}
    code, reply = _build_request_error(cfg, {"main": "k.cu"}, files)
    assert code == 400 and repr(name) in reply["error"], reply
    err = _materialize_files(cfg, "t", {"files": files, "main": "k.cu"})[4]
    assert err[0] == 400 and repr(name) in err[1]["error"], err
    assert not os.path.exists(os.path.join(cfg.workdir, "t", "tree"))

    # a project that held the name before keeps it through a save, and a kernel through a build
    assert save({"k.cu": KERNEL})[1]["ok"] is True
    path = os.path.join(cfg.data_dir, "projects", "p.json")
    with open(path) as f:
        doc = json.load(f)
    doc["files"][name] = {"content": "x"}
    with open(path, "w") as f:
        json.dump(doc, f)
    code, reply = save({"k.cu": KERNEL + "// edited\n", name: "y"})
    assert code == 200 and reply["ok"] is True, reply
    assert _op_project_load(cfg, {"id": "p"})[1]["project"]["files"][name] == {"content": "y"}
    held = os.path.join(cfg.workdir, "t", "tree", name)
    os.makedirs(os.path.dirname(held))
    with open(held, "w") as f:
        f.write("x")
    assert _materialize_files(cfg, "t", {"files": files, "main": "k.cu"})[4] is None
    # a target's own build takes the names its project was saved with, and no other build takes them by naming one; a
    # reference is built from its kernel's own files. The project or kernel may have come in a pack, so a name that git or
    # an agent acts on stays out of a tree that has no such file.
    of = {"files": files, "main": "k.cu", "_project": {"project": "p", "target": "t"}}
    for own, body in ((artifact_name("p", "t"), of), ("t__ref", {"files": files, "main": "k.cu", "_own_files": True})):
        _src, tree, laid, _main, err = _materialize_files(cfg, own, body)
        assert err is None and laid == (["k.cu"] if acted_on else ["k.cu", name]), (own, laid, err)
        assert os.path.exists(os.path.join(tree, name)) != acted_on
    assert _materialize_files(cfg, "u", of)[4][0] == 400
    # and a request cannot say that it is one of the two
    code, reply = _op_recompile(cfg, dict(of, name=artifact_name("p2", "t"), _project={"project": "p2", "target": "t"},
                                          _own_files=True))
    assert code == 400 and repr(name) in reply["error"], reply


def test_a_folder_of_the_tree_is_no_name_of_a_file_it_holds(tmp_path):
    cfg = _cfg(tmp_path)
    assert _materialize_files(cfg, "t", {"files": {"k.cu": KERNEL, "HEAD/x.h": "x"}, "main": "k.cu"})[4] is None
    assert _materialize_files(cfg, "t", {"files": {"k.cu": KERNEL, "HEAD": "x"}, "main": "k.cu"})[4][0] == 400
