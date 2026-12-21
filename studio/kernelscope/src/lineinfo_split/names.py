"""Artifact names: the sanitizer every client-supplied name passes, and the artifact a project
target builds into. Engines that run without the serve (retention) need both, so they live here
and serve/validate.py and serve/project2_store.py import them from this module. Also the size
rule every posted file path and pack member name passes (:func:`path_size_error`).
"""
from __future__ import annotations

import hashlib
import os
import re
import unicodedata

_NAME_RE = re.compile(r"[^A-Za-z0-9_-]+")
_MAX_NAME = 128                     # well below NAME_MAX=255

#: a kernel's reference twin, the reference its source states, is ``<kernel>__ref`` (serve/ref_blocks_build.py
#: builds it on demand, and its
#: ``twin_of`` also checks that the kernel is stored and the twin is no import)
TWIN_SUFFIX = "__ref"

#: the sticky marks in a kernel's work dir that say who made or touched it (serve/kernel_marks.py:
#: made over /mcp, and touched by a person); a pack never carries them (items/pack.py)
KERNEL_MARK_FILES = ("made_via_mcp.json", "person_touched.json")


def folded(name: str) -> str:
    """``name`` as a file system that ignores case compares it, so that every spelling by which a Mac opens a file
    is equal here: full case folding (the long s, U+017F, is an s), one form for accents, and no format characters,
    which the older Mac file system skips."""
    if name.isascii():
        return name.lower()
    shown = "".join(c for c in unicodedata.normalize("NFD", name) if unicodedata.category(c) != "Cf")
    return unicodedata.normalize("NFD", shown.casefold())


def twin_name(name: str) -> str:
    """The twin artifact of kernel ``name``."""
    return name + TWIN_SUFFIX


def is_twin(name) -> bool:
    """Whether artifact ``name`` (with or without ``.json``) is named as a kernel's reference twin."""
    if not isinstance(name, str):
        return False
    stem = name[:-5] if name.endswith(".json") else name
    return stem.endswith(TWIN_SUFFIX) and len(stem) > len(TWIN_SUFFIX)


def kernel_of(name: str) -> str:
    """The kernel a twin belongs to (without ``.json``, which ``is_twin`` reads past); any other
    name is its own kernel."""
    if not is_twin(name):
        return name
    stem = name[:-5] if name.endswith(".json") else name
    return stem[:-len(TWIN_SUFFIX)]

#: Names the data dir D and the work dir W keep for themselves at their top level, so no kernel may
#: take one: a kernel's artifact is ``D/<name>.json`` and its work dir is ``W/<name>/``. Each entry names its owner. Names compare in
#: lower case, so that a case-insensitive file system cannot alias a kernel onto one of these.
#: serve/kernel_delete.py refuses the same set, so a kernel that can be made can also be deleted.
#: Dotted entries (``.stages``, ``.views`` and the like) need no entry, because no kernel name
#: holds a dot (``_sanitize_name``), but ``failed_runs.d`` is listed so that kernel_delete's scan of
#: W does not take that directory for a kernel.
RESERVED_NAMES = frozenset({
    # the item store (items/__init__.py, items/heads.py) and its layout stamp
    "items", "heads", "format",
    # derived views (items/views.py:VIEWS) and the kernel metadata view
    "index", "rindex", "vindex", "xindex", "tindex", "sindex", "mindex", "kernel_meta",
    # the serve's own files at the top of D
    "settings",                  # serve settings
    "tutorials_offered",         # tutorial.py, kernel_delete.py:OFFERED_FILE
    "actor_refs",                # items/actor_refs.py:REFS_FILE
    "power_artifacts",           # power_ledger.py:LEDGER_NAME
    "import_events",             # serve/import_records.py:EVENTS_FILE
    "compileiq_campaigns",       # serve/compileiq_ops.py:LEDGER_FILE
    "build_memo",                # serve/buildmemo.py:MEMO_FILE
    "course_installed",          # preset_bake.py:COURSE_RECORD
    "shipped_sources",           # tutorial_bundle.py:SHIPPED_FILE
    "retention",                 # retention.py:SETTING
    "notes", "authored", "deployment",   # kept by serve/kernel_delete.py since it was written
    # the page's browser-only kernel and the name its editor builds as (webui/browserkernel.js, liveedit.js's _live):
    # no kernel takes either, so every request that names one is the page's
    "in_browser", "in_browser_live",
    # directories at the top of D
    "projects",                  # serve/project2_store.py
    "drafts",                    # serve/drafts.py:DRAFTS_DIR
    "tutorials_prior",           # tutorial.py:PRIOR_DIR
    "store", "versions",         # the old store and version files (store/, versions.py)
    "ktime",                     # serve/ktime_ops.py
    "sasstrace",                 # serve/sasstrace_ops.py
    "ncu_reports",               # serve/profile_reports.py:_REPORT_DIRNAME
    "reports",                   # serve/numscope_ops.py:_REPORTS_SUBDIR
    "smside",                    # serve/smside_ops.py:_SUBDIR
    "h5",                        # run payloads (items/run_payloads.py:H5)
    "failed_runs", "failed_runs.d",      # failed-run records (runs)
    # directories at the top of W
    "build_memo_deps",           # serve/buildmemo.py:DEPS_DIR
    "captures",                  # serve/capture_ops.py
    "plan_headers",              # serve/plan_header.py:HEADERS_DIRNAME
})
RESERVED_NAME_CODE = "reserved_name"
RESERVED_NAME_HINT = "choose another kernel name"

#: The scratch files a build of a single-file kernel writes in the kernel's own work directory, beside its
#: ``<kernel>.cu`` and its served ``<kernel>.cubin`` and ``<kernel>.ptx`` (verify.py, verify_modid.py and pipeline.py
#: write them in the build directory, which for such a kernel is that work directory). A kernel named after one would
#: have its cubin replaced or removed by every build, so no new kernel takes one of these names. A kernel that
#: has one already keeps it, and every reader of existing data is unchanged; a pack import brings such a kernel in as
#: it was, as existing data.
#: tests/test_reserved_kernel_names.py checks this list against the names those modules write.
BUILD_SCRATCH_NAMES = frozenset({"orig", "split", "unsplit", "selfwitness", "modidwit"})


def scratch_name_error(name) -> "str | None":
    """Why a NEW kernel cannot take ``name`` because a build writes a scratch file of that name in the kernel's
    folder (:data:`BUILD_SCRATCH_NAMES`), or None. Only the ops that make a kernel ask it, and only for a name no
    kernel holds yet (launch.records.new_kernel_scratch_error)."""
    if isinstance(name, str) and name.lower() in BUILD_SCRATCH_NAMES:
        return (f"name {name!r} is reserved because a build writes a scratch file named {name.lower()}.cubin in the "
                "kernel's folder, which would replace or delete this kernel's cubin")
    return None



def is_reserved_name(name) -> bool:
    """Whether ``name``, compared in lower case, is one the data dir or work dir keeps. The part
    before a first dot counts too, because a name such as ``settings.fast`` (which only a caller
    that skips ``_sanitize_name`` can pass, the batch pipeline among them) would make
    ``D/settings.fast.json``, a file of the reserved name's family."""
    if not isinstance(name, str):
        return False
    low = name.lower()
    return low in RESERVED_NAMES or low.split(".", 1)[0] in RESERVED_NAMES


def reserved_name_error(name) -> "str | None":
    """Why ``name`` cannot name a kernel because the data dir or work dir keeps it, or None. Every
    op that makes a kernel refuses it with ``RESERVED_NAME_CODE`` before it writes a byte, and so
    does every writer of a picker row (catalog_heads.picker_head), which every new kernel reaches."""
    if is_reserved_name(name):
        return (f"name {name!r} is reserved: the data dir keeps its own {name.lower()}.json or "
                f"{name.lower()}/ there")
    return None


def _sanitize_name(name: str) -> str:
    """Collapse anything path-like out of a client-supplied artifact name."""
    clean = _NAME_RE.sub("_", (name or "").strip()).strip("_.")
    return clean or "live"


def kernel_name_of_source(src_path: str) -> str:
    """The kernel a build of ``src_path`` makes, and the name of its build directory: the file stem
    through ``_sanitize_name``, the sanitizer every serve op reads a name through, so the kernel
    is one every op (kernel_delete among them) can reach. ``my.kernel.cu`` makes ``my_kernel``."""
    return _sanitize_name(os.path.splitext(os.path.basename(src_path))[0])


# A posted file path's size: deep and long enough for a real source tree, and small enough that a
# check which builds every directory above a path, as the include guard does, stays cheap. A part is
# at most NAME_MAX.
MAX_PATH_PARTS = 64
MAX_PART_BYTES = 255
MAX_PATH_BYTES = 1024


def path_size_error(rel: str, *, max_bytes: int = MAX_PATH_BYTES,
                    max_parts: int = MAX_PATH_PARTS) -> "str | None":
    """Why the ``/``-separated path ``rel`` is too long or too deep, or None. The path is not
    quoted back, since it may be megabytes long. A pack member passes wider caps (items/pack.py)."""
    size = len(rel.encode("utf-8", "surrogatepass"))
    if size > max_bytes:
        return f"is {size} bytes; the most is {max_bytes}"
    parts = rel.split("/")
    if len(parts) > max_parts:
        return f"has {len(parts)} parts; the most is {max_parts}"
    longest = max(len(p.encode("utf-8", "surrogatepass")) for p in parts)
    if longest > MAX_PART_BYTES:
        return f"has a part of {longest} bytes; the most is {MAX_PART_BYTES}"
    return None


#: What a kernel's files are, by extension: its sources, its headers, the PTX and SASS it was made from, a kept original,
#: and the data an #embed reads. webui/pairfolder.js FILE_EXTENSIONS is the page's copy of this list.
FILE_EXTENSIONS = frozenset((
    "cu cuh cuinc c h cc cpp cxx hh hpp hxx inl inc ipp tpp tcc cppm ixx def ptx hsass orig bin dat csv").split())
# each of its characters is one that serve/validate.py:_PATH_COMPONENT_RE takes in a posted path
_PLAIN_PART = re.compile(r"[A-Za-z0-9_](?:[A-Za-z0-9_.-]*[A-Za-z0-9_-])?\Z")
_DEVICE_NAME = re.compile(r"(?:con|prn|aux|nul|com[0-9]|lpt[0-9])\Z")     # Windows opens the device, whatever the extension
# a coding agent's guide or settings, under a name that is not hidden (pairfolder.js GUIDE_NAMES is the page's copy)
_GUIDE_NAMES = frozenset({"agents.md", "agents.override.md", "agent.md", "claude.md", "claude.local.md", "gemini.md",
                          "qwen.md", "warp.md", "crush.md", "crush.local.md", "crush.json", "opencode.json",
                          "opencode.jsonc"})


def file_name_error(rel: str) -> "str | None":
    """Why ``rel`` cannot name a file of a kernel, or None. A kernel's files are also written to people's own
    disks (Save to a folder, Pair in a folder, the zip), so each name must mean the same plain file on every
    system: parts of letters, digits and ``_ . -`` that start with a letter, a digit or ``_`` and are neither a
    Windows device nor an agent's guide, and one of FILE_EXTENSIONS at the end. The serve asks it of each name that is
    new to a kernel or a project, and the page of each file it writes out (webui/pairfolder.js writable, held
    to this one by tests/test_file_names.py)."""
    parts = rel.split("/")
    for part in parts:
        if not _PLAIN_PART.match(part) or _DEVICE_NAME.match(part.split(".")[0].lower()) \
                or part.lower() in _GUIDE_NAMES:
            return f"bad file path {rel!r}: {part!r} is not a plain name for a kernel's file or folder"
    stem, dot, ext = parts[-1].rpartition(".")
    if not dot or ext.lower() not in FILE_EXTENSIONS:
        return (f"bad file path {rel!r}: a kernel's files are sources, headers and data, so the name must end in one "
                f"of .{' .'.join(sorted(FILE_EXTENSIONS))}")
    return None


#: The hidden files and folders the studio itself keeps in a kernel's or a project's folder, so what a pack of them
#: carries: a checkout's markers (items.CHECKOUT_DIR), a plan's pinned inputs (launch/roots.py INPUTS_DIR), the mark of
#: a capped sweeps folder (serve/sweep_ops.py CAP_MARKER), the reference a source states (versions.py STATED_FILE), a
#: parked build's records (serve/phased.py), a kept run's marks (run_dirs.py), and the folder names of a plan's stage
#: (serve/plan_files.py STAGE_DIR) and of an old cache, which a person's own folder may have too and nothing acts on.
#: tests/test_pack_import_guard.py holds each to its module's name.
OWN_HIDDEN_NAMES = frozenset({".checkout", ".inputs", ".cap200", ".twin-stated.json", ".upgrade_pending.json",
                              ".verify_verdicts.json", ".pending_actions.json", ".kscope-run", ".kscope-kept",
                              ".planstage", ".session_memo"})


def loose_name(part: str) -> str:
    """The name ``part`` of a file or folder as the loosest file system reads it: macOS and Windows ignore case, HFS+
    ignores the characters that show nothing, and Windows drops a name's last dots and blanks."""
    shown = part if part.isascii() else "".join(c for c in part if unicodedata.category(c) != "Cf")
    return shown.rstrip(". ").casefold()


def carried_name_error(rel: str) -> "str | None":
    """Why a file that came in a pack may not be laid as ``rel``, or None. A pack may come from anyone, and git and
    agents act on what a folder holds by its name, so an import lays no hidden name but the studio's own, no agent's
    guide or settings, and no file called HEAD, which every git repository holds, a bare one with no hidden name too.
    Every other name passes, a library header's without an extension among them, because a pack is also a person's own
    backup."""
    for part in rel.split("/"):
        name = loose_name(part)
        if (not name or name.startswith(".")) and part not in OWN_HIDDEN_NAMES:      # (nothing is left of "...")
            return f"{rel!r} is refused: {part!r} is a hidden name, which git or an agent may act on"
        if name in _GUIDE_NAMES:
            return f"{rel!r} is refused: {part!r} is the name of an agent's guide or settings"
    if name == "head":
        return f"{rel!r} is refused: git takes a folder that holds a file called HEAD for a repository"
    return None


#: What no path nvcc is started on may hold (nvtools_compile.shell_live_path), so what no pack member's name may hold
#: either (items/pack.py). nvcc puts each path in double quotes in the shell lines it runs its steps by (cicc,
#: ptxas, the host compiler): $ and a backquote expand there, and a double quote ends the quoting. A backslash
#: only escapes the next character and a line end stays inside the quotes, so a name with one may compile today,
#: but how nvcc quotes is not documented, and no plain name holds either. A blank is inert there.
SHELL_LIVE = ('$', '`', '"', '\\', '\n', '\r')


#: the folders of a kernel's work directory that hold the kernel's own files, its source tree and
#: its launch plans, which a tree build's target folder is never
KERNEL_FILE_DIRS = frozenset({"tree", "plans"})


def target_dir_name(kernel: str) -> str:
    """The folder in its kernel's work directory that a tree build making ``kernel`` writes in: a
    main called tree.cu or plans.cu writes in ``tree.build`` or ``plans.build``, never in the
    kernel's own files."""
    return kernel + ".build" if kernel in KERNEL_FILE_DIRS else kernel


def artifact_name(pid: str, tid: str) -> str:
    """A readable prefix plus a hash of the exact pair: sanitizing and truncation alone could collide."""
    h = hashlib.sha256(f"{pid}\0{tid}".encode()).hexdigest()[:8]
    return f"{_sanitize_name(f'{pid}__{tid}')[:100]}_{h}"


def builds_target(name: str, project) -> bool:
    """Whether a build of ``name`` is that of the project target it names in ``_project`` ({project, target}). Only
    that target's own build may name it."""
    return isinstance(project, dict) and name == artifact_name(str(project.get("project")), str(project.get("target")))
