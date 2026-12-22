"""Complete JSON-metadata snapshots with immutable payloads on the hosted Volume.

A save builds a separate candidate and retains the previous accepted mirror when
source facts change. The authoritative SQLite database never crosses a transport boundary.
"""
from __future__ import annotations

import contextlib
import errno
import functools
import hashlib
import json
import os
import re
import shutil
import stat
import time
import uuid

MODES = ("off", "essentials", "full")
DEFAULT_CAP_MB = 4096
MAX_CAP_MB = 20480
WARN_FRACTION = 0.8
# The most the stored sweeps may take of a saved copy, the newest kept first. An artifact keeps at most 200 of
# them, each well under 1 MiB (KernelScope's serve/sweep_ops.py), so 256 MiB holds a full folder of the largest.
SWEEPS_CAP_MB = 256
# A file laid beside a kernel's source can be anything, such as a dump of many gigabytes. One over this size is saved
# only while the storage cap has room for it, so that it never stops the save of everything else.
LARGE_FILE_MB = 64
# Periodic disk probes save changes from long operations that complete no request.
IDLE_S = 2
MAX_INTERVAL_S = 20
# Check fencing between each batch of writes.
BATCH = 64

HISTORY_DIRS = ("sasstrace", "ktime", "ncu_reports")
# Item kinds that are run history, as their files were (a capture or a comparison under HISTORY_DIRS,
# a failed run in work/failed_runs.json); a run's bulk files (an .h5, a phased interval table, a raw
# power series, as work/<name>/runs/ held them) are history whatever their kind.
HISTORY_KINDS = ("capture", "compare", "failed")
# The data dir's layout stamp, saved before any other file so a mirror holding data always says
# which layout wrote it.
STAMP = "data/format.json"
HISTORY_SUFFIXES = (".trace.json",)
SKIP_SUFFIXES = (".lock", ".buildlock", ".tmp", "-shm", "-wal", "-journal")
# NVRTC's cubin of one build's preview (lineinfo_split/nvrtc_preview.py CUBIN_PREFIX), which nothing reads after
# that build: never saved, at any depth, even when a crash left it behind
PREVIEW_CUBIN = re.compile(r"^split\.preview\.[0-9a-f]+\.cubin$")
WORK_ESSENTIAL_NAMES = ("patches.json", "launch_spec.json", "launch.json", "settings.json",
                        "bench_ledger.json", "import.json",
                        # KernelScope's agent ownership and per-state plans (serve/agent_copy.py,
                        # serve/plan_versions.py)
                        "agent_own.json", "agent_copy.json", "plan_versions.json",
                        # the tree a build compiled, without which a restored target's traces
                        # refuse or rebuild (serve/tree_record.py)
                        "tree_record.json",
                        # which saved text failed to compile, so a restored kernel's runs say so
                        # (KernelScope's serve/staleness.py:note_build)
                        "compile_failed.json",
                        # the SASS pane's timeline marks, which the person places by hand
                        # (KernelScope's serve/ktime_marks.py:STORE_FILE)
                        "ktime_marks.json",
                        # the reference twin the source states for this build, which a version pinned
                        # by hand leaves unpinned: without it a restored kernel names no stated
                        # reference, and a clear of the hand pin leaves none
                        # (KernelScope's serve/ref_blocks_build.py:stated_twin)
                        ".twin-stated.json",
                        # who made and who touched the kernel, which an agent's delete reads, kept
                        # together so a restore never keeps one without the other
                        # (KernelScope's serve/kernel_marks.py)
                        "made_via_mcp.json", "person_touched.json",
                        # an import's cubin that is in place before its record names it, which a public serve
                        # refuses to run until then (KernelScope's serve/import_ops.py:_PENDING): without it a
                        # restore between the two would hold an uploaded cubin nothing marks
                        "import.pending.json")
# An imported kernel's captured launches (launches/<id>.json and their content):
# without them a restored import refuses to run until it is captured again. A checkout's markers
# (serve/checkout_ops.py, work/<kernel>/.checkout/<id>/): an unfinished one gates ops until
# checkout_repair runs, and its patches.json is what the rollback needs.
CHECKOUT_DIR = ".checkout"
# A kernel's build products (work/<kernel>/.products/), which a build makes again, except the
# schedule verdicts of its builds (kerneltools' sassedit/verdict.py:root), which nothing makes
# again: without them every restored cubin reads as unverified.
PRODUCTS_DIR, VERDICTS_DIR = ".products", "verdicts"
# The stored sweeps of an artifact (serve/sweep_ops.py), which SWEEPS_CAP_MB bounds. The mark beside them is essential.
SWEEPS_DIR = "sweeps"
# An import's IR text, which came with its bundle (serve/import_ops.py), and an applied CompileIQ winner with its
# controls and evidence (serve/compileiq_ops.py:_apply) are kept too, because nothing here can make them again.
WORK_ESSENTIAL_DIRS = frozenset({"launches", CHECKOUT_DIR, SWEEPS_DIR, "ir", "compileiq"})
# .cu.orig: the inline-SASS pre-pass's twin of a marked .cu, the user's text, which the ktime
# probe compiles and the single-source record names (KernelScope the original report)
WORK_ESSENTIAL_SUFFIXES = (".cu", ".cuh", ".h", ".hpp", ".hh", ".inl", ".toml", ".cu.orig")
# What a build leaves right in a kernel's folder. An imported kernel may have nothing else.
WORK_BUILT_SUFFIXES = (".cubin", ".ptx", ".inline_sass.json")
CLIMB_DIR = "work/.climb"           # a search's journal lies beside the secret of its hidden inputs, so no save has it
# The files at the top of work/ that a save keeps: the layout stamp, and who started which CompileIQ campaign, without
# which nobody can open one again (serve/compileiq_ops.py:LEDGER_FILE).
WORK_ESSENTIAL_FILES = ("work/format.json", "work/compileiq_campaigns.json")
# Every other visible file right in a kernel's folder is kept as well (persist.py:_beside_source), except these. A
# build or its split refine writes them again (serve/buildmemo.py:MEMO_FILE, serve/run/kernel_source.py:FACTS_FILE,
# serve/compile_cost.py, serve/split_refine.py, serve/inline_sass_build.py:inline_sass_staged_path), or they are the
# bulk data of a run.
WORK_REBUILT_NAMES = frozenset({"build_memo.json", "artifact_facts.json", "compile_cost.json", "split_refine.json",
                                "split_refine.stop"})
WORK_LEFT_SUFFIXES = (".inline_sass.json.staged", ".h5", *HISTORY_SUFFIXES)
# The folders of work/ that belong to no kernel (KernelScope's names.py:RESERVED_NAMES), and those of a kernel that a
# trace or a SASS edit works in, whose results are saved elsewhere.
WORK_OWN_DIRS = frozenset({"build_memo_deps", "captures", "failed_runs.d"})
WORK_TOOL_DIRS = frozenset({"trace", "inlinesass", "textedits", "kboxresched"})
_PATCH_CUBIN = re.compile(r"\.p\d+\.cubin$")
# A kernel's named build scratch outside its authored trees, which a build rewrites, so a save keeps
# it as history only (persist.py:_build_scratch): the scan, compile-advisor and split-refine trees, the
# shadow include trees of a build, a modified build and a trial (sh_NNNN), and a trace's own copy of the
# source (serve/tree_record.py:private_copy).
WORK_SCRATCH_DIRS = frozenset({"scan", "ctadvisor", "refine"})
WORK_BUILD_DIRS = frozenset({"shadow", "modidwit"})
_SCRATCH_TRIAL = re.compile(r"sh_\d{4}|source_tree\.[a-z0-9_]{8}")
# The other authored trees: the shared plan headers, the projects (each plan with its pinned
# .inputs/) and the drafts. An authored tree is saved whole, byte for byte, whatever its names,
# except the scratch that persist.py:_authored_scratch names by its exact place and shape.
AUTHORED_TOPS = (("work", "plan_headers"), ("data", "projects"), ("data", "drafts"))
# KernelScope's call log (serve/calllog.py, at most 8 MiB)
WORK_CALLLOG_DIR = ".calllog"
ACTIVE_CALL_LOG = f"work/{WORK_CALLLOG_DIR}/calls.jsonl"
# The temp file of a write in progress beside its target, as rsi_core.io.atomic_write_bytes names it
# (".<basename>.<12 hex digits>.tmp") and as lineinfo_split.nofollow.atomic_output and
# serve/project_ops.py name theirs through tempfile (".<prefix>.<8 characters>.tmp").
# extra-tests/cloud/test_persist_native.py checks that each writer's real temp name matches.
ATOMIC_TEMP = re.compile(r"\..+\.(?:[0-9a-f]{12}|[a-z0-9_]{8})\.tmp")

MANIFEST = "snapshot.json"
MIRROR_SCHEMA = "kscope-mirror@1"
# Only the latest restore has receipts. Each records the identity of bytes just
# copied and their accepted source stamp; any later write invalidates that pair.
_RESTORED_STAMPS = {}


def _items():
    from lineinfo_split import items
    return items


@functools.lru_cache(maxsize=None)
def _kernel_file_dirs():
    """A kernel's authored trees under work/<kernel>/ (KernelScope's names.KERNEL_FILE_DIRS)."""
    from lineinfo_split.names import KERNEL_FILE_DIRS
    return KERNEL_FILE_DIRS


@functools.lru_cache(maxsize=None)
def _kernel_file_extensions():
    """The extensions a kernel's files may have (KernelScope's names.FILE_EXTENSIONS) but .ptx, which a tree build
    writes in a folder of its own."""
    from lineinfo_split.names import FILE_EXTENSIONS
    return FILE_EXTENSIONS - {'ptx'}


def check_settings(mode, cap_mb):
    if mode not in MODES:
        raise ValueError('Unknown persistence mode.')
    cap = int(cap_mb)
    if not 16 <= cap <= MAX_CAP_MB:
        raise ValueError(f'The storage cap must be 16..{MAX_CAP_MB} MiB.')
    return mode, cap


def item_of(rel):
    parts = rel.split('/')
    return tuple(parts[2:4]) if len(parts) >= 5 and parts[:2] == ['data', 'items'] and '@' in parts[3] else None


@functools.lru_cache(maxsize=None)
def _owned_names():
    """The scratch names inside authored trees, from the modules that make them."""
    from lineinfo_split.items import ERASE_NAME
    from lineinfo_split.serve.plan_files import STAGE_DIR
    from lineinfo_split.serve.plan_names import EVAL_LOCK_SUFFIX, EVAL_WANT_SUFFIX, MADE_UP_FILE
    return ERASE_NAME, STAGE_DIR, (EVAL_LOCK_SUFFIX, EVAL_WANT_SUFFIX), MADE_UP_FILE + '.lock'


@functools.lru_cache(maxsize=None)
def _view_files():
    """The files at the top of data/ that the store renders from its rows (items/views.py), which
    the snapshot's metadata already carries, so no save holds them."""
    from lineinfo_split.items.views import VIEWS
    return frozenset(view[0] for view in VIEWS.values())


def _authored(parts):
    """Whether the path ``parts`` lies inside an authored tree."""
    return (len(parts) >= 3 and (parts[0], parts[1]) in AUTHORED_TOPS
            or len(parts) >= 4 and parts[0] == 'work' and parts[2] in _kernel_file_dirs()
            and not parts[1].startswith('.'))


def _plan_dir(parts):
    """Whether ``parts`` is a plan subject's directory, where plan evaluations stage and lock
    (serve/plan_files.py: a kernel's work/<kernel>/plans, a project's data/projects/<id>.plans)."""
    return len(parts) == 3 and (
        parts[0] == 'work' and parts[2] == 'plans' and parts[1] != 'plan_headers'
        and not parts[1].startswith('.')
        or parts[:2] == ['data', 'projects'] and parts[2].endswith('.plans'))


def _authored_scratch(parts, directory):
    """The scratch this code makes inside an authored tree, at its exact place and in its exact
    shape. Anywhere: a write in progress (ATOMIC_TEMP). In a plan subject's directory: an
    evaluation's staging dir, its lock and the lock a waiter for it holds (serve/plan_files.py:
    eval_lock), and the made-up record's lock
    (serve/plan_names.py). At the top of data/projects/, a project file's lock
    (serve/project_ops.py, serve/project2_store.py). A draft's lock (serve/drafts.py). Directly
    under data/projects/ or data/drafts/, a deleted kernel's or project's tree renamed for erasure
    (items/__init__.py:_queue_identity), whose queue row stays in SQLite and never reaches the
    Volume."""
    erase, stage, eval_locks, made_up_lock = _owned_names()
    name = parts[-1]
    # A project's plans nest one level per target (serve/plan_names.py:_project_stem), so its
    # evaluations also stage and lock in data/projects/<id>.plans/<tid>/.
    in_plan_dir = _plan_dir(parts[:3]) and (
        len(parts) == 4 or (len(parts) == 5 and parts[0] == 'data' and not parts[3].startswith('.')))
    if directory:
        return ((len(parts) == 3 and parts[0] == 'data' and erase.fullmatch(name) is not None)
                or (in_plan_dir and name == stage))
    return (ATOMIC_TEMP.fullmatch(name) is not None
            or (in_plan_dir and (name.endswith(eval_locks) or name == made_up_lock))
            or (parts[:2] == ['data', 'projects'] and len(parts) == 3 and name.endswith('.json.lock'))
            or (parts[:2] == ['data', 'drafts'] and len(parts) == 4 and name == '.lock'))


def _build_scratch(parts):
    """Whether the file ``parts`` (work/<kernel>/...) sits in a kernel's named build scratch: a
    scratch, memo or build dir right under the kernel (items.work_memo names a capture's too), a
    trace's shadow tree, or a target's own build dir."""
    def build_dir(d):
        return d in WORK_BUILD_DIRS or _SCRATCH_TRIAL.fullmatch(d) is not None
    dirs = parts[2:-1]
    if not dirs or dirs[0] in _kernel_file_dirs():
        return False
    if dirs[0] in WORK_SCRATCH_DIRS or build_dir(dirs[0]) or _items().work_memo(dirs[:1]):
        return True
    if dirs[0] == "trace" and len(dirs) >= 3 and dirs[2] == "shadow_tree":
        return True
    return len(dirs) >= 2 and build_dir(dirs[1])


def _beside_source(parts):
    """Whether the file ``parts`` (work/<kernel>/...) may be one that a person or an agent laid beside a
    kernel's source, or a record of the kernel. Right in the kernel's folder that is every visible file which
    nothing writes again, so a new kind is saved before anybody lists it. A folder below may be a tool's, so
    there it is only a file with an extension that a kernel's files have."""
    name = parts[-1]
    if len(parts) < 3 or parts[1] in WORK_OWN_DIRS:
        return False
    if len(parts) == 3:
        return not (name.startswith('.') or name in WORK_REBUILT_NAMES or name.endswith(WORK_LEFT_SUFFIXES))
    return parts[2] not in WORK_TOOL_DIRS and name.rpartition('.')[2].lower() in _kernel_file_extensions()


def _named_essential(parts):
    """Whether a rule names the kind of the file ``parts`` (work/...), so that a save keeps it however large it is."""
    name = parts[-1]
    return bool(name in WORK_ESSENTIAL_NAMES or name.endswith(WORK_ESSENTIAL_SUFFIXES)
                or len(parts) == 3 and name.endswith(WORK_BUILT_SUFFIXES) and not name.startswith('.')
                or 'plans' in parts[2:-1] or len(parts) > 3 and parts[2] in WORK_ESSENTIAL_DIRS
                or _PATCH_CUBIN.search(name) or parts[1] == WORK_CALLLOG_DIR or '/'.join(parts) in WORK_ESSENTIAL_FILES)


def _kept_hidden(parts):
    """The hidden directories outside an authored tree that a save keeps: the call log at the top
    of work/, a kernel's checkout markers and its products, of which only the verdicts stay."""
    return (parts == ['work', WORK_CALLLOG_DIR]
            or len(parts) == 3 and parts[0] == 'work' and parts[2] in (CHECKOUT_DIR, PRODUCTS_DIR))


def _pruned(parts):
    """Whether no save holds the directory ``parts``. Outside an authored tree every hidden
    directory is the store's, the serve's or a build's own state, except the two that
    :func:`_kept_hidden` names. A Python cache is skipped too, as on main, except inside a kernel's
    tree/, which its tree record hashes whole (serve/tree_record.py)."""
    name = parts[-1]
    if name == '__pycache__':
        return not (len(parts) >= 4 and parts[0] == 'work' and parts[1] != 'plan_headers'
                    and parts[2] == 'tree' and _authored(parts))
    if _authored(parts):
        return _authored_scratch(parts, True)
    if len(parts) == 4 and parts[0] == 'work' and parts[2] == PRODUCTS_DIR:
        return name != VERDICTS_DIR
    return name.startswith('.') and not _kept_hidden(parts)


def skipped_dir(rel):
    """Whether no save holds the directory ``rel`` (``data/...`` or ``work/...``)."""
    return _pruned(rel.split('/'))


def classify(rel, directory=False):
    """``essential``, ``sweep`` (essential up to SWEEPS_CAP_MB), ``history``, ``item`` or ``skip`` for the
    file ``rel``. For a ``directory`` (a symlink to one is saved as a link), ``skip`` also when the walk
    prunes it."""
    return _classify(rel.split('/'), directory, walked=False)


def _classify(parts, directory, walked):
    """:func:`classify`; ``walked`` says the walk already pruned every parent directory."""
    if len(parts) < 2 or parts[0] not in ('data', 'work'):
        return 'skip'
    if parts[:2] == ['data', 'items']:
        return 'item' if item_of('/'.join(parts)) else 'skip'
    if (directory and _pruned(parts)
            or not walked and any(_pruned(parts[:end]) for end in range(2, len(parts)))):
        return 'skip'
    if _authored(parts):
        return 'skip' if not directory and _authored_scratch(parts, False) else 'essential'
    name = parts[-1]
    if name.endswith(SKIP_SUFFIXES) or '.tmp.' in name or name.startswith('.#') or PREVIEW_CUBIN.match(name):
        return 'skip'
    if parts[0] == 'data':
        if (parts[1].startswith('.') or parts[1] in ('store', 'heads', 'store.sqlite', 'store.sqlite-wal', 'store.sqlite-shm')
                or len(parts) == 2 and parts[1] in _view_files()):
            return 'skip'
        return 'history' if parts[1] in HISTORY_DIRS or name.endswith(HISTORY_SUFFIXES) else 'essential'
    if parts[1].startswith('.') and parts[1] != WORK_CALLLOG_DIR:
        return 'skip'
    if len(parts) > 2 and parts[2] == PRODUCTS_DIR:
        return 'essential' if len(parts) > 4 and parts[3] == VERDICTS_DIR else 'skip'
    if 'runs' in parts[2:-1]:
        return 'skip'
    if _build_scratch(parts):
        return 'history'
    if len(parts) == 4 and parts[2] == SWEEPS_DIR and name.endswith('.json'):
        return 'sweep'
    return 'essential' if _named_essential(parts) or _beside_source(parts) else 'history'


def item_class(kind, doc):
    if kind in HISTORY_KINDS or _items().role(doc) == 'payload':
        return 'history'
    if kind == 'payload':
        from lineinfo_split.items.run_payloads import FILE_ROLES
        if doc.get('meta', {}).get('role') in FILE_ROLES:
            return 'history'
    return 'essential'


def _unreadable(error):
    """os.walk's onerror. A folder that is gone holds nothing, but one that can't be read stops the walk,
    because leaving it out would look like a deletion."""
    if not isinstance(error, FileNotFoundError):
        raise error


def _exists(path):
    """Whether anything is at ``path``, a broken link included. Only a path that isn't there reads as absent.
    os.path.exists, isdir and lexists also say no when the read failed, and a start would then open an empty
    studio beside its saved copy, or a save would take the file for deleted."""
    try:
        os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        return False
    return True


def _walk(root):
    for top in ('data', 'work'):
        for parent, dirs, files in os.walk(os.path.join(root, top), onerror=_unreadable):
            relative = os.path.relpath(parent, root).replace(os.sep, '/')
            base = relative.split('/')
            for name in list(dirs):
                source = os.path.join(parent, name)
                if os.path.islink(source):
                    dirs.remove(name)
                    if _classify(base + [name], True, walked=True) != 'skip':
                        yield relative + '/' + name, source
                elif _pruned(base + [name]) or relative == 'data' and name in ('items', 'heads', 'store'):
                    dirs.remove(name)
            for name in files:
                if _classify(base + [name], False, walked=True) == 'skip':
                    continue
                path = os.path.join(parent, name)
                try:
                    kind = os.lstat(path).st_mode
                except FileNotFoundError:            # deleted since the folder was listed
                    continue
                if stat.S_ISREG(kind) or stat.S_ISLNK(kind):
                    yield relative + '/' + name, path


def _file_stamp(path, st=None):
    if st is None:
        st = os.stat(path, follow_symlinks=False)
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns


def _stamp(path, st=None):
    actual = _file_stamp(path, st)
    if not _RESTORED_STAMPS:
        return actual
    restored = _RESTORED_STAMPS.get(os.path.abspath(path))
    return restored[1] if restored is not None and actual == restored[0] else actual


def _dependencies(doc):
    out = []
    if doc.get('owner'):
        out.append((doc['owner']['kind'], doc['owner']['id']))
    if doc['kind'] == 'compare':
        out.extend((ref['kind'], ref['id']) for ref in doc.get('meta', {}).get('refs', ()))
    return out


def _made(data):
    """Whether a store was made in the data dir ``data``. One never made (a fresh state before its
    serve first starts) saves as empty, as items.reading reads it, while an old store or an
    unstamped database refuses, as every reader refuses it."""
    if not fresh(os.path.dirname(data)):
        return True
    with _items().reading(data):
        return False


def _snapshot(data):
    """The store's metadata and its token, from one read transaction."""
    if _made(data):
        return _items().database.snapshot(data)
    return dict(schema=_items().database.SCHEMA, kernels=[], items=[], heads=[]), None


def _token(data):
    return _items().database.state(data) if _made(data) else None


def select(local, mode, cap_bytes, *, capture_log=False):
    began = time.time_ns()
    metadata, token = _snapshot(os.path.join(local, 'data'))
    deleted = _items().erasing(os.path.join(local, 'data')) if token is not None else []
    records = {(entry['document']['kind'], entry['document']['id']): entry for entry in metadata['items']}
    essential, large, sweeps, history, ages, stamps = {}, {}, {}, {}, {}, {}
    classes = dict(essential=essential, large=large, sweep=sweeps)
    links = set()
    log = None

    def record(rel, source):
        nonlocal log
        # One lstat supplies the file identity, classification and archive
        # eligibility. Copying and publication still take fresh stamps.
        info = os.stat(source, follow_symlinks=False)
        if stat.S_ISLNK(info.st_mode):
            links.add(rel)
        stamp = _stamp(source, info)
        stamps[rel] = list(stamp)
        # The log can grow even while we select and sign the other files.
        # Take its prefix with its stamp. Recheck everything at publication.
        if capture_log and rel == ACTIVE_CALL_LOG:
            log = _capture_call_log(source, info)
        return stamp

    for rel, source in _walk(local):
        try:
            st = record(rel, source)
        except FileNotFoundError:    # deleted since the walk: not there to save
            continue
        if deleted and any((os.path.abspath(source) + os.sep).startswith(path + os.sep) for path in deleted):
            continue                 # a deleted kernel's file whose erasure waits: saved, it would come back
        kind, parts = 'essential' if rel in links else classify(rel), rel.split('/')
        if (kind == 'essential' and st[2] > LARGE_FILE_MB << 20 and parts[0] == 'work'
                and not _authored(parts) and not _named_essential(parts)):
            kind = 'large'
        classes.get(kind, history)[rel] = {rel: (source, st[2], st[3])}
        ages[rel] = st[3]
    def closure(keys):
        found, pending = set(), list(keys)
        while pending:
            key = pending.pop()
            if key in found:
                continue
            if key not in records:
                raise _items().ItemError('snapshot_reference', 'A saved item has a missing dependency.')
            found.add(key)
            pending.extend(_dependencies(records[key]['document']))
        return found
    selected = closure(key for key, entry in records.items() if item_class(key[0], entry['document']) == 'essential')
    units = {}
    for key, entry in records.items():
        doc, name = entry['document'], entry['name']
        files = {}
        for filename, size in doc['files'].items():
            rel = f'data/items/{key[0]}/{name}/{filename}'
            source = os.path.join(local, rel)
            try:
                st = record(rel, source)
            except FileNotFoundError:
                if _token(os.path.join(local, 'data')) == token:
                    raise
                raise _items().ItemError('snapshot_changed', 'An item was deleted during the save.') from None
            if st[2] != size:
                raise _items().ItemError('snapshot_payload', 'An immutable payload has changed.')
            files[rel] = (source, size, st[3])
        units[key] = files
        ages[key] = doc['published_ns']
    keep = {rel: info for files in essential.values() for rel, info in files.items()}
    keep.update({rel: info for key in selected for rel, info in units[key].items()})
    size = sum(info[1] for info in keep.values()) + sum(_items().logical_size(records[key]['document']) - sum(records[key]['document']['files'].values()) for key in selected)
    out = dict(keep=keep, history=set(), evicted=[], bytes=size, ess_bytes=size,
               refused=None, warning=None, left_out=None, left_names=[], metadata=metadata, token=token, stamps=stamps,
               links=links, began=began)
    if log is not None:
        out['log'] = log
    if size > MAX_CAP_MB << 20:
        out['refused'] = (f'The saved essentials exceed the maximum storage cap of {MAX_CAP_MB} MiB '
                          '(the hard maximum). Delete some content to resume saving.')
        out['warning'] = out['refused']
        return out
    left_out, notices = [], []                  # what the copy lacks, and how full it is
    for rel in sorted(large, key=lambda rel: large[rel][rel][1]):          # the smallest first, so that most fit
        if size + large[rel][rel][1] <= cap_bytes:
            keep.update(large.pop(rel))
            size += keep[rel][1]
    if large:
        lost = sum(files[rel][1] for rel, files in large.items()) / (1 << 20)
        left_out.append(f'The saved copy leaves out {len(large)} large file(s) beside a source ({lost:.0f} MiB), '
                        'because its storage cap has no room for them.')
    # The sweeps come after the hard maximum's check and take only free room, so no number of them stops a save. One
    # that is deleted during the save may be missing from it, as history may.
    room, left = min(SWEEPS_CAP_MB << 20, cap_bytes - size), {}
    for rel in sorted(sweeps, key=ages.get, reverse=True):
        charge = sweeps[rel][rel][1]
        if left or charge > room:
            left[rel] = sweeps[rel]
            continue
        keep.update(sweeps[rel])
        out['history'].add(rel)
        size += charge
        room -= charge
    if mode == 'full':
        candidates = [(key, None) for key in records if key not in selected] + list({**history, **left}.items())
        for key, raw_files in sorted(candidates, key=lambda value: ages[value[0]], reverse=True):
            addition = closure([key]) - selected if raw_files is None else set()
            files = raw_files if raw_files is not None else {rel: info for item in addition for rel, info in units[item].items()}
            charge = sum(info[1] for info in files.values())
            charge += sum(_items().logical_size(records[item]['document']) - sum(records[item]['document']['files'].values()) for item in addition)
            if size + charge <= cap_bytes:
                selected.update(addition)
                keep.update(files)
                size += charge
                out['history'].update(files)
            else:
                out['evicted'].extend(files or [str(key)])
    metadata['items'] = [entry for key, entry in records.items() if key in selected]
    out['bytes'] = size
    if size > cap_bytes:
        notices.append(f'The saved essentials use {size / (1 << 20):.0f} MiB, over the {cap_bytes >> 20} MiB cap.')
    elif cap_bytes and out['ess_bytes'] >= cap_bytes * WARN_FRACTION:
        notices.append(f"The saved essentials use {out['ess_bytes'] / cap_bytes:.0%} of the {cap_bytes >> 20} MiB cap.")
    left = {rel: files for rel, files in left.items() if rel not in keep}
    if left:
        lost = sum(files[rel][1] for rel, files in left.items()) / (1 << 20)
        left_out.append(f'The saved copy leaves out {len(left)} of {len(sweeps)} stored sweeps ({lost:.1f} MiB), the '
                        f'oldest, because it keeps at most {SWEEPS_CAP_MB} MiB of sweeps, within its storage cap.')
    out['left_names'] = [*large, *left]
    with contextlib.suppress(FileNotFoundError):
        if os.listdir(os.path.join(local, CLIMB_DIR)):
            left_out.append("The journals of kernelbox climb searches aren't kept after a stop.")
            out['left_names'].append(CLIMB_DIR)
    out['left_out'] = ' '.join(left_out) or None
    out['warning'] = ' '.join(notices + left_out) or None
    return out


def _may_not_miss(rel, mode):
    """Whether a save in ``mode`` must have the file ``rel``, or say that it leaves it out."""
    return mode == 'full' or classify(rel) in ('essential', 'sweep')


def _named_in(local, mode):
    """The files of ``local`` that a save in ``mode`` may not miss."""
    return [rel for rel, _source in _walk(local) if _may_not_miss(rel, mode)]


def _check_none_moved(local, selection, mode, there, saved, vanished):
    """Refuse a copy that lacks a file because it was renamed, or removed and written again, while the folders were
    listed or copied. ``there`` are the files that were there when this save began, ``saved`` those of the saved
    copy, and ``vanished`` those that went before they were copied. A file that isn't in the copy is one of these
    when its name is known, or when its time is older than this save. When a known file went meanwhile, any other may
    be that one, edited and renamed. Every other file is new, and the next save takes it."""
    stamps = selection['stamps']
    lost = vanished & set(saved)
    known = {*there, *saved}
    gone = bool(lost) or any(rel not in stamps and not _exists(os.path.join(local, rel)) for rel in there)
    for rel, source in _walk(local):
        if rel in stamps and rel not in lost or not _may_not_miss(rel, mode):
            continue
        try:
            written = os.lstat(source).st_mtime_ns
        except FileNotFoundError:
            continue
        if gone or rel in known:
            raise _items().ItemError('snapshot_changed', 'A file came and another went during the save.')
        if written < selection['began'] - 10_000_000:     # file times lag the clock by some milliseconds
            raise _items().ItemError('snapshot_changed', 'A file was moved during the save.')


def _signature_and_metadata(selection):
    metadata = _items().database.encode(selection['metadata']).encode()
    h = hashlib.sha256(metadata)
    # A file that the copy leaves out changes nothing else, and is still news. Its size isn't: it may grow for hours.
    for rel in sorted(selection['left_names']):
        h.update(b'left out ' + rel.encode() + b'\n')
    encode = json.JSONEncoder(separators=(',', ':')).encode
    for rel in sorted(selection['keep']):
        h.update(rel.encode() + b'\0' + encode(selection['stamps'][rel]).encode() + b'\n')
    return h.hexdigest(), metadata


def signature(local, mode, cap_bytes):
    return _signature_and_metadata(select(local, mode, cap_bytes))[0]


def _read_manifest(root):
    """The saved copy's record, or None when there is none. A record this release cannot use is refused, and
    every caller then leaves the saved copy as it is."""
    path = os.path.join(root, MANIFEST)
    try:
        with open(path, encoding='utf-8') as source:
            manifest = json.load(source)
    except FileNotFoundError:
        if _exists(path):
            raise                            # a failed read, not a missing save
        return None
    except ValueError:
        manifest = None
    if (not isinstance(manifest, dict) or 'schema' not in manifest
            or any(not isinstance(manifest.get(key), dict) for key in ('files', 'metadata'))):
        raise _items().ItemError('snapshot_manifest', "The saved copy's record is damaged. Nothing in the saved "
                                 'copy was changed.')
    if manifest['schema'] not in (MIRROR_SCHEMA, PACK_SCHEMA):
        raise _items().ItemError('snapshot_schema', 'The saved copy has a format this release does not know, so a '
                                 'newer release wrote it. Nothing in it was changed. Install the newer release '
                                 'to open it.')
    return manifest


def _pending_paths(selected, saved, metadata=None):
    previous = saved.get('files', {}) if saved else {}
    changed = {rel: size for rel, (_source, size, mtime) in selected['keep'].items()
               if not saved or saved.get('stamps', {}).get(rel) != selected['stamps'][rel]}
    changed.update({rel: 0 for rel in previous if rel not in selected['keep']})
    if metadata is None:
        metadata = _items().database.encode(selected['metadata']).encode()
    if not saved or _items().database.encode(saved['metadata']).encode() != metadata:
        changed[MANIFEST] = len(metadata)
    return changed


def pending(local, vol, mode, cap_bytes, paths=False):
    changed = _pending_paths(select(local, mode, cap_bytes), _read_manifest(vol))
    out = dict(files=len(changed), bytes=sum(changed.values()))
    return dict(out, paths=changed) if paths else out


def _copy(source, target, mtime=None):
    os.makedirs(os.path.dirname(target), exist_ok=True)
    shutil.copy2(source, target, follow_symlinks=False)
    return _file_stamp(target)


def _linker():
    """Stop trying new hard links as soon as the filesystem refuses one.

    Modal Volumes v1 refuse link(2) with EPERM. A candidate on such a
    volume must own a separate copy. A missing source, full disk or other
    unexpected error still fails the save.
    """
    supported = True

    def link(source, target):
        nonlocal supported
        if not supported:
            return False
        try:
            os.link(source, target, follow_symlinks=False)
        except OSError as exc:
            if exc.errno not in (errno.EPERM, errno.EOPNOTSUPP, errno.EXDEV, errno.ENOSYS):
                raise
            supported = False
            return False
        return True

    return link


def _promotion_pending(vol, still_mine=None):
    """Whether the last confirmed copy is still kept beside the newest one. A switch that stopped between its
    two renames is undone first, so the confirmed copy takes its place again. Only the lease's holder may do that."""
    previous = vol + '.previous'
    if not _exists(previous):
        return False
    if _exists(vol):
        return True
    if still_mine is not None and not still_mine():
        raise _items().ItemError('snapshot_lease', 'Another container holds the saved copy, so nothing in it was '
                                 'changed.')
    os.rename(previous, vol)                 # refused by the file system if vol holds anything after all
    return False


def _saved_stamp(path, size):
    """A saved file's stamp, or None unless the file is there with its recorded size. A link only has to be
    there, because file systems count its size differently."""
    try:
        info = os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        return None
    return _file_stamp(path, info) if info.st_size == size or stat.S_ISLNK(info.st_mode) else None


def _saved_file(vol, rel, size):
    """The stamp of a saved file outside the archive. One that is missing or cut off is refused, because the
    next save would replace the whole copy with what was restored."""
    stamp = _saved_stamp(os.path.join(vol, rel), size)
    if stamp is None:
        raise _items().ItemError('snapshot_file', f'The saved copy has no complete {rel}. Nothing in the saved copy '
                                 'was changed.')
    return stamp


def _check_promoted(vol):
    """Refuse a promoted copy that a start could not restore whole, before the copy it replaced is removed."""
    manifest = _read_manifest(vol)
    if manifest is None:
        raise _items().ItemError('snapshot_manifest', 'The newest saved copy is not in place or has no record. It and the '
                                 f'copy before it, {os.path.basename(vol)}.previous, were left as they are.')
    if manifest['metadata'].get('schema') != _items().database.SCHEMA:
        raise _items().ItemError('snapshot_schema', 'Unknown item metadata export.')
    _check_restore_paths(manifest['files'])
    packed = _unpack(vol, manifest)
    for rel, (size, _mtime) in manifest['files'].items():
        if rel not in packed:
            _saved_file(vol, rel, size)


def _unused_name(vol):
    """A new name beside ``vol`` for a copy that no start reads. :func:`remove_leftovers` clears such names."""
    return vol + '.candidate-' + uuid.uuid4().hex


def _proven(vol, confirmed):
    """Whether the copy in place may take over from the one still kept beside it: its commit succeeded
    (``confirmed``) and all of it is there. Reads every saved file's size, so ask before the last lease check.
    A read that fails says nothing of the copy, so it raises, and the save is tried again: taken for "no", it
    would drop the newest work that was committed."""
    if not confirmed or not _exists(vol + '.previous'):
        return False
    try:
        _check_promoted(vol)
    except _items().ItemError:
        return False
    return True


def _promote(candidate, vol, proven=False):
    """Switch ``candidate`` in as the saved copy. The last proven copy stays beside it as ``.previous``, so a stop
    between any two of these renames goes back to that one. It is the copy in place if that is ``proven``
    (:func:`_proven`), and else the one kept before it, while newer copies whose commits failed replace each other."""
    previous = vol + '.previous'
    if proven:
        os.rename(previous, _unused_name(vol))
    replaced = _unused_name(vol) if _exists(previous) else previous
    if _exists(vol):
        os.rename(vol, replaced)
    try:
        os.rename(candidate, vol)
    except BaseException:
        if _exists(replaced) and not _exists(vol):
            os.rename(replaced, vol)
        raise


def _switch_in(candidate, vol, data, token, still_held, proven, should_stop=None):
    """Make ``candidate`` the saved copy while no writer can change the store at ``data``. None when that is done,
    or why it wasn't: ``'lease_stop'`` or ``'stopped'``. A store that changed since ``token`` raises."""
    switched = False
    try:
        if _token(data) != token:            # before the hold, which would make a store in the place of one that is gone
            raise _items().ItemError('snapshot_changed', 'The project changed before its saved copy took over.')
        # A store never made has no writer to hold off, and a writer's hold would make it.
        with _items().writing(data) if token is not None else contextlib.nullcontext():
            if _token(data) != token:
                raise _items().ItemError('snapshot_changed', 'The project changed before its saved copy took over.')
            # Shutdown may have started while the last group was in flight.
            if should_stop is not None and should_stop():
                return 'stopped'
            if not still_held():
                return 'lease_stop'
            _promote(candidate, vol, proven)
            switched = True
    except Exception:
        if not switched:
            raise
        # Only letting go of the store failed. The new copy is in place, so its commit must follow.
    return None


def _copy_adjacent(vol, candidate):
    if not _exists(vol):
        return
    for entry in os.scandir(vol):
        if entry.name in ('data', 'work', MANIFEST):
            continue
        target = os.path.join(candidate, entry.name)
        if entry.is_dir(follow_symlinks=False):
            shutil.copytree(entry.path, target, symlinks=True)
        else:
            shutil.copy2(entry.path, target, follow_symlinks=False)


def _remove_tree(root, stop=None):
    """Remove ``root``, file by file until ``stop`` says that something else can't wait. What can't go now goes after
    a later save."""
    for parent, dirs, files in os.walk(root, topdown=False):
        for name in files + [name for name in dirs if os.path.islink(os.path.join(parent, name))]:
            if stop is not None and stop():
                return
            with contextlib.suppress(OSError):
                os.unlink(os.path.join(parent, name))
        with contextlib.suppress(OSError):
            os.rmdir(parent)


def finish_save(vol, still_mine=None, unproven=False, stop=None):
    """Call only after the promoted mirror's Volume.commit succeeds, then commit retirement. The copy before
    goes only once the newer one has proven whole on the Volume, and only while the lease is ``still_mine``. It
    loses its name in one step, so a removal that is cut off never leaves half a copy where a start looks for a
    whole one. ``unproven`` asks for the check of a first copy too, which replaced none. An ItemError says that the
    newer copy isn't whole, or with the code ``snapshot_unread`` that nobody knows, because it can't be read now.
    ``stop`` can end the removal early, for :func:`remove_leftovers` to finish. Before the removal began, it leaves
    the Volume as it is, so that the exit has nothing more to commit."""
    previous = vol + '.previous'
    kept = _exists(previous)
    if kept or unproven:
        try:
            _check_promoted(vol)
        except OSError as exc:
            raise _items().ItemError('snapshot_unread', f'The new saved copy could not be read back: {exc}') from exc
    if not kept:
        return False
    if still_mine is not None and not still_mine() or stop is not None and stop():
        return False
    retired = _unused_name(vol)
    os.rename(previous, retired)
    _remove_tree(retired, stop)
    return True


def _leftovers(vol):
    name = re.compile(re.escape(os.path.basename(vol)) + r'\.candidate-[0-9a-f]{32}')
    parent = os.path.dirname(vol)
    try:
        return [os.path.join(parent, entry) for entry in os.listdir(parent) if name.fullmatch(entry)]
    except FileNotFoundError:
        return []


def older_copies(vol):
    """Whether a copy that nothing needs any more is still there."""
    return _exists(vol + '.previous') or bool(_leftovers(vol))


def remove_leftovers(vol, still_mine=None, stop=None):
    """Remove the unfinished copies that a killed container left beside ``vol``, and say whether that changed the
    Volume. They hold deleted kernels and fill the Volume. Call it only while holding the lease and between
    saves, when no copy is being made."""
    changed = False
    for path in _leftovers(vol):
        if still_mine is not None and not still_mine() or stop is not None and stop():
            break
        if not os.path.islink(path):
            _remove_tree(path, stop)
            changed = True
    return changed


def _lease_check(still_mine):
    """``still_mine`` where a check that raises (a Dict call failed) reads as a lost lease, so the
    save stops where it is and the caller tries again, as after a late heartbeat."""
    if still_mine is None:
        return None

    def check():
        try:
            return still_mine()
        except Exception:     # noqa: BLE001
            return False
    return check


def _copy_guard(still_mine, batch=None):
    """Check ownership while filling an unpublished, uniquely named candidate.

    Each check reads a remote Modal Dict. Checking every file lets a single save
    take longer than a shutdown, even when all the files are tiny. Check at the
    start of each batch and after a slow file. A local read can be slow but
    consumes no Volume write. Publication always checks afresh.
    """
    if still_mine is None:
        return lambda *, local_read=False: True
    limit = BATCH if batch is None else max(1, min(batch, BATCH))
    left = 0
    until = 0.0

    def check(*, local_read=False):
        nonlocal left, until
        now = time.monotonic()
        if left == 0 or now >= until:
            if not still_mine():
                return False
            left, until = limit, now + 1.0
        if not local_read:
            left -= 1
        return True

    return check


# A lease counts as held for 25 s after its last heartbeat, and another container may take it after 45 s
# (lease.py), so a switch this soon after a check is safe, and one after a longer pause may not be.
SWITCH_WITHIN_S = 5


def _switch_check(still_mine):
    """Ask the lease once, a remote read, before the store is held. The returned check then says, with no
    read, whether that answer is still recent when the copies are switched. A container that was paused in
    between could otherwise put its older copy over a newer one."""
    if still_mine is None:
        return lambda: True
    asked = time.time()
    held = still_mine()

    def recent():
        return held and time.time() - asked <= SWITCH_WITHIN_S
    return recent


# A Modal Volume may need multiple network round trips for every small file.
# Personal installs send these files as one bounded ZIP. A different schema
# prevents older readers from interpreting a partial directory as a save.
COMPACT_DEFAULT = True
PACK_SCHEMA = "kscope-mirror@2"
PACK_PATH = "data/.snapshot-files.zip"
PACK_LEAF = 2 << 20
PACK_TOTAL = 64 << 20
PACK_COUNT = 32768
PACK_TRANSFER = 96 << 20


def _small_files(keep, links):
    """Prefer many tiny files. Leave big payloads in the ordinary streaming path."""
    names = set()
    remaining = PACK_TOTAL
    for name in sorted(keep, key=lambda p: keep[p][1]):
        size = keep[name][1]
        if size > min(remaining, PACK_LEAF) or len(names) == PACK_COUNT:
            break
        if name in links:
            continue  # preserve the link as a separate Volume file
        names.add(name)
        remaining -= size
    return names


def _pack(candidate, manifest, small):
    """One remote write, with no seeks on the Volume. Leave the ZIP readable for backups."""
    if not small:
        return
    import io
    import zipfile

    if PACK_PATH in manifest['files']:
        raise _items().ItemError('snapshot_path', 'A project path collides with the snapshot archive.')
    # An active log can grow, and redacting a shared JSON document can
    # change its length. Keep those writes under the reader's exact limits.
    # An earlier round may have read files that a later one has no place for.
    remaining = PACK_TOTAL
    for name in list(small):
        body, _mode = small[name]
        if len(body) != manifest['files'][name][0]:
            raise _items().ItemError('snapshot_changed', 'A file changed while preparing the snapshot.')
        if len(body) > min(remaining, PACK_LEAF) or len(small) > PACK_COUNT:
            _restore_small(os.path.join(candidate, name), small.pop(name), manifest['files'][name][1])
        else:
            remaining -= len(body)
    if not small:
        return
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', allowZip64=False) as pack:
        for name, (body, mode) in small.items():
            member = zipfile.ZipInfo(name)
            member.external_attr = (stat.S_IFREG | mode) << 16
            pack.writestr(member, body, compress_type=zipfile.ZIP_DEFLATED, compresslevel=1)
    view = buf.getbuffer()
    if len(view) > PACK_TRANSFER:
        raise _items().ItemError('snapshot_size', 'The snapshot archive is too large.')
    path = os.path.join(candidate, PACK_PATH)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'xb') as out:
        out.write(view)
    digest = hashlib.sha256(view).hexdigest()
    with open(path, 'rb') as written:        # this one file holds most of a save, so read it back
        if hashlib.file_digest(written, 'sha256').hexdigest() != digest:
            raise _items().ItemError('snapshot_archive', 'The new archive was not written whole.')
    manifest.update(schema=PACK_SCHEMA, packed=list(small), archive_sha256=digest)


def _read_archive(vol):
    """Read only the fixed, bounded archive. The restoring thread verifies it."""
    started = time.monotonic()
    path = os.path.join(vol, PACK_PATH)
    try:
        before = _file_stamp(path)
        with open(path, 'rb') as source:
            data = source.read(PACK_TRANSFER + 1)
    except FileNotFoundError:
        raise _items().ItemError('snapshot_archive', "The saved copy's file archive is missing. Nothing in the "
                                 'saved copy was changed.') from None
    return before, data, time.monotonic() - started


def _unpack(vol, manifest, *, pending_read=None, report=None):
    """Read once. File names still come from the checked manifest, never extractall."""
    if manifest['schema'] != PACK_SCHEMA:
        return {}
    import io
    import zipfile

    waiting = time.monotonic()
    before, data, elapsed = _read_archive(vol) if pending_read is None else pending_read.result()
    verifying = time.monotonic()
    if _file_stamp(os.path.join(vol, PACK_PATH)) != before:
        raise _items().ItemError('snapshot_changed', 'The archive changed during restore.')
    if len(data) > PACK_TRANSFER or hashlib.sha256(data).hexdigest() != manifest.get('archive_sha256'):
        raise _items().ItemError('snapshot_archive', 'The saved file archive is incomplete or changed.')
    decoding = time.monotonic()
    small = {}
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as pack:
            if (not pack.filelist or len(pack.filelist) > PACK_COUNT
                    or pack.namelist() != manifest.get('packed') or PACK_PATH in manifest['files']):
                raise ValueError
            remaining = PACK_TOTAL
            for member in pack.infolist():
                name = member.filename
                if (name in small or name not in manifest['files'] or member.is_dir()
                        or member.compress_type != zipfile.ZIP_DEFLATED
                        or member.file_size != manifest['files'][name][0]
                        or member.file_size > min(remaining, PACK_LEAF)):
                    raise ValueError
                with pack.open(member) as stream:
                    body = stream.read(member.file_size + 1)      # never decodes more than its record says
                if len(body) != member.file_size:
                    raise ValueError
                small[name] = body, (member.external_attr >> 16) & 0o777
                remaining -= len(body)
    except (ValueError, zipfile.BadZipFile, RuntimeError):
        raise _items().ItemError('snapshot_archive', 'The saved files do not match the snapshot record.') from None
    if report is not None:
        report.update(archive_bytes=len(data), archive_read_s=round(elapsed, 4),
                      archive_wait_s=round(verifying - waiting, 4),
                      archive_verify_s=round(decoding - verifying, 4),
                      archive_decode_s=round(time.monotonic() - decoding, 4))
    return small


def _restore_small(target, payload, mtime, *, local_parents=None):
    body, mode = payload
    parent = os.path.dirname(target)
    if local_parents is None or parent not in local_parents:
        os.makedirs(parent, exist_ok=True)
        if local_parents is not None:
            local_parents.add(parent)
    with open(target, 'wb') as out:
        out.write(body)
        # On local disk, finish metadata on the open file. Closing can
        # change the stamp, so the caller still checks the path afterwards.
        # Remote saves keep using paths, including when the archive fills.
        if local_parents is not None and os.chmod in os.supports_fd and os.utime in os.supports_fd:
            out.flush()
            fd = out.fileno()
            os.chmod(fd, mode)
            os.utime(fd, ns=(mtime, mtime))
            return _file_stamp(target, os.fstat(fd))
    os.chmod(target, mode)
    os.utime(target, ns=(mtime, mtime))
    return _file_stamp(target)


def _mirror_file(rel, selection, saved, candidate, vol, link, small=()):
    """Write one file into the unpublished candidate, or read it for the archive. Returns ``'linked'``, ``'copied'``
    or its content, and else why the candidate doesn't have it: ``'changed'``, or ``'vanished'`` for a file of the
    history, which the copy can do without. Only the caller edits the report."""
    source, _size, mtime = selection['keep'][rel]
    target = os.path.join(candidate, rel)
    previous = os.path.join(vol, rel)
    expected = selection['stamps'][rel]
    packing = rel in small and _size <= PACK_LEAF
    try:
        info = os.stat(source, follow_symlinks=False)
        before = _stamp(source, info)
        if packing:
            # An in-memory read must never turn into a Volume write behind
            # the caller's back, even if the selected source changed type.
            if not stat.S_ISREG(info.st_mode):
                return 'changed'
            with open(source, 'rb') as stream:
                outcome = stream.read(_size + 1), os.fstat(stream.fileno()).st_mode & 0o777
        else:
            os.makedirs(os.path.dirname(target), exist_ok=True)
            linked = (saved and saved.get('stamps', {}).get(rel) == expected and not stat.S_ISLNK(info.st_mode)
                      and _saved_stamp(previous, _size) is not None and link(previous, target))
            if not linked:
                _copy(source, target, mtime)
            outcome = 'linked' if linked else 'copied'
        if _stamp(source) != before or before != tuple(expected):
            outcome = 'changed'
    except (FileNotFoundError, NotADirectoryError):     # or its folder is a file now
        if _exists(source):
            raise
        # A mutable file may disappear between selection and its copy. An essential one may be the same file under
        # a new name, which this selection doesn't have.
        outcome = 'vanished' if item_of(rel) is None and rel in selection['history'] else 'changed'
    if outcome in ('changed', 'vanished') and not packing and _exists(target):
        os.unlink(target)
    return outcome


def _copy_groups(paths, width):
    """Drain all the payload writes before refreshing the active call log."""
    others = [rel for rel in paths if rel != ACTIVE_CALL_LOG]
    for i in range(0, len(others), width):
        yield others[i:i + width]
    if ACTIVE_CALL_LOG in paths:
        yield [ACTIVE_CALL_LOG]


def _capture_call_log(path, before):
    """Keep a complete local prefix while the remote candidate is being written.

    rsi_core.calllog appends each JSON line with one write. A simultaneous
    request may add more lines. Rotation and rewrites still invalidate a
    candidate, as do changes to any project file or the database.
    """
    size = before.st_size
    if not stat.S_ISREG(before.st_mode) or not 0 < size <= PACK_LEAF:
        return None
    expected = _file_stamp(path, before)
    try:
        with open(path, 'rb') as source:
            if _file_stamp(path, os.fstat(source.fileno())) != expected:
                return None
            body = source.read(size)
            if _file_stamp(path, os.fstat(source.fileno())) != expected:
                return None
        if len(body) != size or not body.endswith(b'\n') or _file_stamp(path) != expected:
            return None
        return before, body
    except FileNotFoundError:
        return None


def _only_more_calls(path, capture):
    before, body = capture
    try:
        current = os.lstat(path)
        if current.st_size <= len(body) or not os.path.samestat(before, current):
            return False
        with open(path, 'rb') as source:
            return (os.path.samestat(before, os.fstat(source.fileno()))
                    and source.read(len(body)) == body
                    and os.path.samestat(before, os.lstat(path)))
    except FileNotFoundError:                   # a full log gets another name, and the next call begins a new one
        return False


def _overtaken(why, rel='snapshot', size=0):
    """A newer edit got in the way of the copy. The report names the file."""
    exc = _items().ItemError('snapshot_changed', why)
    exc.saving = rel, size
    return exc


def _remove_empty_folders(candidate, rel):
    """Remove the folders of ``rel`` that hold nothing now, because a file may have one's name in the next round."""
    folder = os.path.dirname(rel)
    while folder:
        try:
            os.rmdir(os.path.join(candidate, folder))
        except OSError:
            break
        folder = os.path.dirname(folder)


def _fill(candidate, held, selection, small, mirror_file, guard, should_stop, width, report, progress):
    """Bring the unpublished ``candidate`` up to ``selection``. ``held`` says what it holds: each file's stamp and,
    for one that goes into the archive, its content. Returns why it had to stop, or None. A file that changed or
    went meanwhile doesn't stop the others, so that the next round has only what changed left to copy."""
    keep, stamps, log = selection['keep'], selection['stamps'], selection.get('log')
    for rel in [rel for rel, (stamp, _body) in held.items() if rel not in keep or stamps[rel] != stamp]:
        if held.pop(rel)[1] is None:
            os.unlink(os.path.join(candidate, rel))      # never written over: it may be a link to the saved copy's file
            _remove_empty_folders(candidate, rel)
    missing = [rel for rel in keep if rel not in held]
    if ACTIVE_CALL_LOG in missing and log is not None and ACTIVE_CALL_LOG in small:
        missing.remove(ACTIVE_CALL_LOG)         # its lines are in memory already
        held[ACTIVE_CALL_LOG] = stamps[ACTIVE_CALL_LOG], (log[1], log[0].st_mode & 0o777)
        report['copied'] += 1
    # Volume I/O dominates larger saves, particularly when hard links are unavailable.
    # Keep at most one group in flight. All lease and shutdown checks stay on the
    # caller, and the pool must join before any error handling, cleanup or promotion.
    # A mixed save can have thousands of packed leaves and just a few
    # remote files. Overlap those writes even within a partial batch.
    if len(missing) < BATCH or sum(rel not in small for rel in missing) <= 1:
        width = 1
    changed, without = None, []
    with contextlib.ExitStack() as stack:
        dispatch = map
        if width > 1:
            from concurrent.futures import ThreadPoolExecutor
            pool = stack.enter_context(ThreadPoolExecutor(max_workers=width, thread_name_prefix="studio-save"))
            dispatch = pool.map
        for group in _copy_groups(missing, width):
            for rel in group:
                # An ordinary packed leaf only reads local bytes.
                if not guard(local_read=rel in small):
                    return 'lease_stop'
                if should_stop is not None and should_stop():
                    return 'stopped'
            if progress:
                progress('copying saved state')
            if group[0] == ACTIVE_CALL_LOG and log is not None:
                # When the archive fills first, save the same complete
                # prefix separately without displacing smaller files.
                _restore_small(os.path.join(candidate, ACTIVE_CALL_LOG), (log[1], log[0].st_mode & 0o777),
                               keep[ACTIVE_CALL_LOG][2])
                held[ACTIVE_CALL_LOG] = stamps[ACTIVE_CALL_LOG], None
                report['copied'] += 1
                continue
            submit = map if all(rel in small for rel in group) else dispatch
            results = submit(mirror_file, group)
            for rel in group:
                try:
                    outcome = next(results)
                except (OSError, _items().ItemError) as exc:
                    exc.saving = rel, keep[rel][1]
                    raise
                if outcome in ('changed', 'vanished'):
                    without.append(rel)
                    changed = changed or (rel if outcome == 'changed' else None)
                else:
                    held[rel] = stamps[rel], outcome if isinstance(outcome, tuple) else None
                    report['copied'] += outcome != 'linked'
    for rel in without:                          # only now, because another thread may have just made its folder
        _remove_empty_folders(candidate, rel)
    if changed:
        raise _overtaken('A source file changed during the save.', changed, keep[changed][1])
    return None


def _write_records(candidate, held, manifest, compact):
    """Write the archive and the list of the saved files, in place of those of an earlier round."""
    if compact and PACK_PATH not in manifest['files']:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(os.path.join(candidate, PACK_PATH))
    packed = {rel: body for rel, (_stamp, body) in held.items() if body is not None}
    wanted = list(packed)
    _pack(candidate, manifest, packed)
    for rel in wanted:
        if rel not in packed:                   # the archive was full, so this one lies beside it
            held[rel] = held[rel][0], None
    path = os.path.join(candidate, MANIFEST)
    with contextlib.suppress(FileNotFoundError):
        os.unlink(path)
    with open(path, 'x', encoding='utf-8') as out:
        json.dump(manifest, out, sort_keys=True, separators=(',', ':'))


def _check_same_store(token, saved):
    """Refuse a state without a store beside a saved copy that holds one. A saved copy is always restored into a made
    store, so such a state isn't this copy's, and everything in the copy would pass for deleted."""
    if token is None and saved and any(saved['metadata'].get(k) for k in ('kernels', 'items', 'heads')):
        raise _items().ItemError('snapshot_source', 'This state has no store, but the saved copy holds one.')


# A save copies while people work. When an edit overtakes the copy, a save of several rounds goes over the same
# unpublished copy again and brings in only what changed. The last round holds the store's writers, so nothing in the
# store can overtake it. An edit waits meanwhile, so that round goes on only if the one before took at most HOLD_S
# and at most HOLD_BYTES are left to copy.
ROUNDS = 4
HOLD_S = 3.0
HOLD_BYTES = 16 << 20


def mirror(local, vol, mode, cap_bytes, still_mine=None, batch=None, should_stop=None, progress=None,
           legacy_source_signature=None, compact=None, defer_log=False, carry=lambda: True, confirmed=False,
           rewrite=False, rounds=1, settle=None):
    """Save the selected files as one whole new copy, in at most ``rounds`` (:data:`ROUNDS`). ``settle`` is asked
    before each further round: it may wait for a running edit, and says whether to go on. When the save fails, the
    deletions made since the last good copy are still published, for as long as ``carry`` says so. ``confirmed`` says
    that the copy in place was committed, so that it, and no older one, is kept until the new one is. ``rewrite``
    says that it isn't whole, so every file is written again."""
    if deletion_open(vol):
        pending = _pending_commit()
        pending['refused'] = 'Finish deleting the saved copy before saving again.'
        return pending
    still_mine = _lease_check(still_mine)
    deletions = local, vol, still_mine, should_stop, confirmed
    if mode == 'off':
        return carry_deletes(*deletions)
    older_kept = _promotion_pending(vol, still_mine)
    # The sync lock keeps this mirror stable. Finish the slow Volume read
    # before taking a token that a local edit could immediately supersede.
    # Keep selection errors and the over-cap deletion path first.
    read_error = None
    try:
        saved = _read_manifest(vol)
    except Exception as exc:
        saved = None
        read_error = exc
    if rewrite and (saved is None or getattr(read_error, 'code', None) == 'snapshot_manifest'):
        # The caller wrote that copy itself, and its record isn't whole either. The one before it still says where
        # this copy came from and in which format it is kept.
        saved, read_error = _read_manifest(vol + '.previous'), None
    elif saved is None and read_error is None and old_mirror(vol):
        read_error = _items().ItemError('snapshot_manifest', 'The saved copy has files but no record of them. Nothing '
                                        'in it was changed.')
    if compact is None:
        compact = COMPACT_DEFAULT or bool(saved and saved['schema'] == PACK_SCHEMA)

    def listed():
        there = _named_in(local, mode)
        return select(local, mode, cap_bytes, capture_log=defer_log), there
    try:
        for relisted in range(rounds):
            try:
                selection, there = listed()
                break
            except _items().ItemError as exc:              # something was deleted while the files were listed
                if exc.code != 'snapshot_changed' or relisted == rounds - 1:
                    raise
    except (OSError, _items().ItemError) as exc:       # one unreadable file must not keep a deleted kernel saved
        report = dict(changed=False, copied=0, deleted=0, evicted=0, bytes=0, refused=None, warning=None, failed=1,
                      failed_files=[dict(file='snapshot', bytes=0, error=str(exc))], written={})
        overtaken = getattr(exc, 'code', None) == 'snapshot_changed'
        if overtaken:
            report.update(source_changed=True, snapshot_retry=True)
        carry_into(report, carry, *deletions)
        if not report['changed'] and not overtaken:
            raise
        return report
    signature, metadata = _signature_and_metadata(selection)
    report = dict(changed=False, copied=0, deleted=0, evicted=len(selection['evicted']),
                  bytes=selection['bytes'], refused=selection['refused'], warning=selection['warning'],
                  left_out=selection['left_out'], failed=0, failed_files=[], written={}, signature=signature)
    if relisted:
        report['source_retries'] = relisted
    if report['refused']:
        retired = carry_deletes(*deletions)
        retired.update(bytes=report['bytes'], refused=report['refused'], warning=report['warning'],
                       signature=report['signature'])
        return retired
    if read_error is not None:
        raise read_error
    trusted = None if rewrite else saved                      # the saved copy whose files need no second copy
    if trusted and saved.get('signature') == report['signature']:
        if not older_kept:
            return report
        try:
            _check_promoted(vol)
            return report
        except _items().ItemError:
            trusted = None               # it is not whole on the Volume, so write all of it again
    _check_same_store(selection['token'], saved)
    changed_paths = _pending_paths(selection, saved, metadata)
    del metadata
    data = os.path.join(local, 'data')
    candidate, created = _unused_name(vol), False
    held, holding = {}, False                   # what the candidate holds (_fill), and whether the writers wait
    link, owned = _linker(), _copy_guard(still_mine, batch)
    width = min(8, max(1, BATCH if batch is None else batch))

    def ended(why):
        if why == 'lease_stop' and holding and (still_mine is None or still_mine()):
            raise _overtaken('The edits would have waited too long for the copy.')     # only the lease's answer is old
        report[why] = True
        return report
    try:
        os.makedirs(candidate, mode=0o700)
        created = True
        # Slow reads of the Volume, before any round, because the saved copy doesn't change and an edit may.
        _copy_adjacent(vol, candidate)
        proven = _proven(vol, confirmed)
        for number in range(1, rounds + 1):
            began = time.monotonic()
            holding = 1 < number == rounds and selection['token'] is not None
            guard = owned
            if holding:                         # no remote read while an edit waits
                _check_same_store(_token(data), saved)      # the hold would make a store in the place of one that is gone
                still_held = _switch_check(still_mine)
                guard = lambda *, local_read=False: still_held()        # noqa: E731
            try:
                with _items().writing(data) if holding else contextlib.nullcontext():
                    if number > 1:
                        selection, there = listed()
                        if selection['refused']:
                            raise _overtaken(selection['refused'])      # the next save says it in full
                        _check_same_store(selection['token'], saved)
                        signature, metadata = _signature_and_metadata(selection)
                        changed_paths = _pending_paths(selection, saved, metadata)
                        del metadata
                        report.update(signature=signature, warning=selection['warning'],
                                      left_out=selection['left_out'], bytes=selection['bytes'],
                                      evicted=len(selection['evicted']))
                    keep, stamps = selection['keep'], selection['stamps']
                    small = _small_files(keep, selection['links']) if compact else set()
                    if holding and sum(keep[rel][1] for rel in keep
                                       if rel not in held or held[rel][0] != stamps[rel]) > HOLD_BYTES:
                        raise _overtaken('Too much changed to copy it while the edits wait.')
                    copy = functools.partial(_mirror_file, selection=selection, saved=trusted,
                                             candidate=candidate, vol=vol, link=link, small=small)
                    why = _fill(candidate, held, selection, small, copy, guard, should_stop, width, report, progress)
                    if why:
                        return ended(why)
                    if _token(data) != selection['token']:
                        raise _overtaken('Metadata changed during the save.')
                    vanished = keep.keys() - held.keys()
                    for rel in vanished:
                        if rel in (saved or {}).get('files', {}):
                            changed_paths[rel] = 0
                        else:
                            changed_paths.pop(rel, None)
                    # A save that lost a file to a delete records no signature, so the next one is never skipped.
                    manifest = dict(schema=MIRROR_SCHEMA, metadata=selection['metadata'],
                                    signature=None if vanished else report['signature'],
                                    files={rel: [keep[rel][1], keep[rel][2]] for rel in keep if rel in held},
                                    stamps={rel: stamps[rel] for rel in keep if rel in held})
                    inherited = legacy_source_signature or (saved or {}).get('legacy_source_signature')
                    if inherited is not None:
                        manifest['legacy_source_signature'] = inherited
                    if small and not guard():
                        return ended('lease_stop')
                    _write_records(candidate, held, manifest, compact)
                    # Include time spent writing the archive and manifest in the source consistency check.
                    log, log_pending = selection.get('log'), False
                    for rel in manifest['files']:
                        source, size, _mtime = keep[rel]
                        if _exists(source) and _stamp(source) == tuple(stamps[rel]):
                            continue
                        if rel != ACTIVE_CALL_LOG or log is None or not _only_more_calls(source, log):
                            raise _overtaken('A source file changed before snapshot publication.', rel, size)
                        log_pending = True      # what was saved is a complete prefix, and the next save takes the rest
                    _check_none_moved(local, selection, mode, there, (saved or {}).get('files', {}), vanished)
                    if not holding:
                        still_held = _switch_check(still_mine)
                    why = 'lease_stop' if not still_held() else _switch_in(
                        candidate, vol, data, selection['token'], still_held, proven, should_stop)
                    if why:
                        return ended(why)
                    report.update(changed=True, written=changed_paths)
                    if log_pending:
                        report['log_pending'] = True
                return report
            except _items().ItemError as exc:
                slow = number == rounds - 1 and time.monotonic() - began > HOLD_S
                if (exc.code != 'snapshot_changed' or number == rounds or slow
                        or settle is not None and not settle()):
                    raise
                report['source_retries'] = report.get('source_retries', 0) + 1
    except (OSError, _items().ItemError) as exc:
        if isinstance(exc, FileExistsError) and not created:
            raise  # Cannot create a candidate. Never retire or clean up a directory we do not own.
        if report['changed']:
            return report                       # only letting go of the store failed, so the commit must follow
        rel, size = getattr(exc, 'saving', ('snapshot', 0))
        report.update(failed=1, failed_files=[dict(file=rel, bytes=size, error=str(exc))],
                      failed_paths=changed_paths, snapshot_retry=True)
        if getattr(exc, 'code', None) == 'snapshot_changed':
            report['source_changed'] = True
        shutil.rmtree(candidate, ignore_errors=True)           # its room may be what the deletions need
        carry_into(report, carry, *deletions)
        return report
    finally:
        if created and os.path.isdir(candidate):
            shutil.rmtree(candidate)


def carry_into(report, carry, local, vol, still_mine=None, should_stop=None, confirmed=False):
    """Publish the deletions after a whole save failed, and note them in its ``report``. ``carry`` is asked again and
    again, because a stop that begins meanwhile needs the time for the newest edits. If the deletions fail too, the
    report still tells of the first failure, and the next save tries both again."""
    if not carry() or still_mine is not None and not still_mine():
        return

    def stop():
        return not carry() or should_stop is not None and should_stop()
    try:
        retired = carry_deletes(local, vol, still_mine, stop, confirmed)
    except (OSError, _items().ItemError):
        return
    report.update(changed=retired['changed'], deleted=retired['deleted'])
    if retired.get('removed_saved_kernels'):
        report['removed_saved_kernels'] = retired['removed_saved_kernels']


def _mentions(value, ids):
    from lineinfo_split.items.workspace_records import mentions
    return mentions(value, ids)


def _redact_shared_file(rel, source, family, content=None):
    from lineinfo_split.items import workspace_records as records
    if rel not in ('data/settings.json', 'data/tutorials_offered.json',
                   'data/import_events.jsonl', 'data/power_artifacts.jsonl', 'work/compileiq_campaigns.json'):
        return None
    if content is None:
        with open(source, 'rb') as stream:
            content = stream.read()
    if rel in ('data/import_events.jsonl', 'data/power_artifacts.jsonl'):
        redact = records.redact_import_events if rel == 'data/import_events.jsonl' else records.redact_power_events
        redacted = redact(content, family)
        return redacted if redacted != content else None
    try:
        document = json.loads(content)
    except ValueError:
        return b''                           # it can't be redacted, and KernelScope can't read it either
    if rel == 'data/settings.json':
        redacted = records.redact_settings(document, family)
    elif rel == 'data/tutorials_offered.json':
        redacted = records.redact_tutorials(document, family)
    else:
        def of_family(row):                  # by its kernel's name, because its function may be called like another kernel
            name = row.get('name') if isinstance(row, dict) else None
            return name in family if isinstance(name, str) else records.mentions(row, family)
        redacted = dict(document, campaigns={key: row for key, row in document['campaigns'].items() if not of_family(row)})
    return (json.dumps(redacted, sort_keys=True) + '\n').encode('utf-8') if redacted != document else None


def _deleted_items(saved, current):
    """The saved items that are gone here, by kind and id. Storing an item again under its id removes what the
    old one owned, such as a run's notes, and nobody deleted those, so they stay with the old one."""
    def by_key(metadata):
        return {(entry['document']['kind'], entry['document']['id']): entry['document'] for entry in metadata['items']}
    saved, current = by_key(saved), by_key(current)
    removed = set(saved) - set(current)
    replaced = {key for key in set(saved) & set(current) if saved[key]['published_ns'] != current[key]['published_ns']}
    while replaced:
        replaced = {key for key in removed if (saved[key].get('owner') or {}) and
                    (saved[key]['owner']['kind'], saved[key]['owner']['id']) in replaced}
        removed -= replaced
    return removed


def carry_deletes(local, vol, still_mine=None, should_stop=None, confirmed=False):
    """Rebuild the saved copy without the kernels and items that were deleted here, and with nothing new, when no
    whole save can be made. Anything else that is gone here stays: a file may only have a new name, a draft may
    have become a version, and an item may have been stored again under its id. Their new form isn't saved, so
    the saved one is the only copy, and the next save that works replaces it."""
    from lineinfo_split.items import workspace_records as records
    _promotion_pending(vol, still_mine)
    saved = _read_manifest(vol)
    report = dict(changed=False, copied=0, deleted=0, evicted=0, bytes=0, failed=0,
                  refused=None, warning=None, failed_files=[], written={})
    if not saved:
        return report
    current, token = _items().database.snapshot(os.path.join(local, 'data'))
    removed = _deleted_items(saved['metadata'], current)
    ids = {iid for _kind, iid in removed}
    dead = set(saved['metadata']['kernels']) - set(current['kernels'])
    lifetimes = []
    for metadata in (saved['metadata'], current):
        lifetimes.append({head['kernel']: _items().heads.lifetime(head['document'])
                          for head in metadata['heads'] if head['name'] == _items().heads.LIFETIME})
    dead.update(kernel for kernel in saved['metadata']['kernels']
                if lifetimes[0].get(kernel) != lifetimes[1].get(kernel))
    tutorial = (records.TUTORIAL_OWNER, records.TUTORIAL_HEAD)
    if not removed and not dead:
        return report
    remaining = [entry for entry in saved['metadata']['items'] if entry['document'].get('kernel') not in dead
                 and (entry['document']['kind'], entry['document']['id']) not in removed]
    # Children with a null direct kernel inherit their owner's removal.
    while True:
        refs = {(entry['document']['kind'], entry['document']['id']) for entry in remaining}
        kept = [entry for entry in remaining if all(ref in refs for ref in _dependencies(entry['document']))]
        if len(kept) == len(remaining):
            break
        remaining = kept
    metadata = dict(saved['metadata'], kernels=[k for k in saved['metadata']['kernels'] if k not in dead],
                    items=remaining, heads=[h for h in saved['metadata']['heads'] if h['kernel'] not in dead
                                           and not (h['name'] == 'current' and _mentions(h['document'], ids))])
    metadata['heads'] = [dict(head, document=records.redact_tutorials(head['document'], dead))
                         if (head['kernel'], head['name']) == tutorial else head for head in metadata['heads']]
    keep_payloads = {f"data/items/{entry['document']['kind']}/{entry['name']}/{name}" for entry in remaining for name in entry['document']['files']}
    files = {rel: info for rel, info in saved['files'].items()
             if (item_of(rel) is None or rel in keep_payloads)
             and not any(rel in (f'data/{k}.json', f'data/{k}.fast.json')
                         or rel.startswith((f'work/{k}/', f'data/drafts/{k}/', f'data/tutorials_prior/{k}/')) for k in dead)}
    candidate = _unused_name(vol)
    try:
        os.makedirs(candidate, mode=0o700)
        redacted_files = set()
        previous = _unpack(vol, saved)
        packed = {}
        link = _linker()
        owned = _copy_guard(still_mine)
        for rel, info in list(files.items()):
            if not owned():
                report['lease_stop'] = True
                return report
            if should_stop is not None and should_stop():
                report['stopped'] = True
                return report
            target = os.path.join(candidate, rel)
            source = os.path.join(vol, rel)
            if rel in previous:
                body, mode = previous[rel]
                redacted = _redact_shared_file(rel, source, dead, body) if dead else None
                if redacted is not None:
                    body = redacted
                    files[rel] = [len(body), time.time_ns()]
                    redacted_files.add(rel)
                packed[rel] = body, mode
                continue
            os.makedirs(os.path.dirname(target), exist_ok=True)
            redacted = _redact_shared_file(rel, source, dead) if dead else None
            if redacted is None:
                if not link(source, target):
                    _copy(source, target)
            else:
                with open(target, 'xb') as out:
                    out.write(redacted)
                files[rel] = [len(redacted), os.stat(target).st_mtime_ns]
                redacted_files.add(rel)
        with open(os.path.join(candidate, MANIFEST), 'x') as out:
            manifest = dict(schema=MIRROR_SCHEMA, metadata=metadata, files=files, signature=None,
                            stamps={rel: saved.get('stamps', {})[rel] for rel in files
                                    if rel in saved.get('stamps', {}) and rel not in redacted_files})
            if saved.get('legacy_source_signature') is not None:
                manifest['legacy_source_signature'] = saved['legacy_source_signature']
            _pack(candidate, manifest, packed)
            json.dump(manifest, out, separators=(',', ':'))
        _copy_adjacent(vol, candidate)
        proven = _proven(vol, confirmed)
        still_held = _switch_check(still_mine)
        if not still_held():
            report['lease_stop'] = True
            return report
        why = _switch_in(candidate, vol, os.path.join(local, 'data'), token, still_held, proven, should_stop)
        if why:
            report[why] = True
            return report
        report.update(changed=True, deleted=len(saved['files'])-len(files), removed_saved_kernels=sorted(dead))
        return report
    finally:
        if os.path.isdir(candidate):
            shutil.rmtree(candidate)


def _pending_commit():
    return dict(changed=True, copied=0, deleted=0, evicted=0, bytes=0, failed=1,
                refused=None, warning=None, written={}, snapshot_retry=True,
                failed_files=[dict(file='snapshot', error='The preceding promoted snapshot still needs its Volume commit.')])


def _check_restore_paths(files):
    """Check every destination before extracting any member or copying any leaf."""
    for rel in files:
        pieces = rel.split('/')
        if (len(pieces) < 2 or pieces[0] not in ('data', 'work')
                or any(part in ('', '.', '..') for part in pieces)):
            raise _items().ItemError('snapshot_path', 'The saved mirror contains an invalid path.')
        if any('/'.join(pieces[:i]) in files for i in range(1, len(pieces))):
            raise _items().ItemError('snapshot_path', 'A saved file lies below another saved leaf.')


def restore(vol, local, workers=16, *, commit=None, still_mine=None, legacy=None, report=None):
    global _RESTORED_STAMPS
    checking = time.monotonic()
    if legacy is not None and old_mirror(legacy):
        raise _items().ItemError("legacy_volume", "This installation uses an older storage format. "
                                 "Use a new Modal environment or migrate with the original release.")
    if deletion_open(vol):
        if commit is None:
            raise _items().ItemError('snapshot_commit', 'Finish the saved-copy deletion before restore.')
        delete_saved(vol, legacy=legacy, still_mine=still_mine, commit=commit)
        return 0
    # There is usually no interrupted promotion. Avoid checking the current
    # directory separately when we can read the manifest directly.
    unconfirmed = _promotion_pending(vol, still_mine)

    def confirmed(*steps):
        for step in steps:
            if commit is None or still_mine is not None and not still_mine():
                raise _items().ItemError('snapshot_commit', 'Finish the promoted Volume snapshot before restore.')
            step()
    if unconfirmed:
        _check_promoted(vol)
        confirmed(commit)

    def phase(name, started):
        now = time.monotonic()
        if report is not None:
            report[name] = round(now - started, 4)
        return now

    started = phase("restore_checks_s", checking)
    manifest = _read_manifest(vol)
    phase("manifest_read_s", started)
    if manifest is None:
        if old_mirror(vol):
            raise _items().ItemError('bootstrap_destination', 'The saved copy has files but no record of them, as '
                                     'an older release leaves it. Nothing in it was changed.')
        if report is not None:
            report["newest_mtime"] = None
        return 0

    # Hide part of the remote read behind local setup. The caller still owns
    # SQLite, validates all paths first, checks the final stamp and archive
    # digest, then decodes. Join on errors before any retry can start.
    from concurrent.futures import ThreadPoolExecutor
    parallel = workers > 1 and manifest['schema'] == PACK_SCHEMA
    opener = ThreadPoolExecutor(1, thread_name_prefix="studio-archive") if parallel else contextlib.nullcontext()
    with opener as pool:
        pending = pool.submit(_read_archive, vol) if pool else None
        preparing = time.monotonic()
        data = os.path.join(local, 'data')
        _items().prepare(data)
        validating = phase("prepare_store_s", preparing)
        files = manifest['files']
        _check_restore_paths(files)
        phase("path_check_s", validating)
        started = phase("manifest_s", started)
        packed = _unpack(vol, manifest, pending_read=pending, report=report)
    del pending  # release the future's compressed bytes before copying
    started = phase("unpack_s", started)

    # Only the calling thread writes packed files. The directory set
    # belongs to this single restore and never crosses workspaces.
    local_parents = set()

    def restore_file(rel):
        source, target = os.path.join(vol, rel), os.path.join(local, rel)
        if rel in packed:
            copied = _restore_small(target, packed[rel], files[rel][1], local_parents=local_parents)
        else:
            before = _saved_file(vol, rel, files[rel][0])
            copied = _copy(source, target)
            if _file_stamp(source) != before:
                raise _items().ItemError('snapshot_changed', 'A saved file changed during restore.')
        stamp = manifest.get('stamps', {}).get(rel)
        if stamp is not None and copied is not None and _file_stamp(target) == copied:
            return os.path.abspath(target), (copied, tuple(stamp))
        return None

    restored_stamps = {}
    if workers <= 1 or len(files) < 2 or len(packed) == len(files):
        restored_stamps.update(filter(None, map(restore_file, files)))
    else:
        from itertools import islice

        # Local writes of already unpacked bytes cost less than enqueuing one task
        # per file. Let them overlap the first batch of remote reads. Bound the
        # queue and join every reader on failure before the caller can retry.
        pending = (name for name in files if name not in packed)
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="studio-restore") as pool:
            first = pool.map(restore_file, islice(pending, 8 * workers))
            restored_stamps.update(filter(None, map(restore_file, packed)))
            restored_stamps.update(filter(None, first))
            while batch := list(islice(pending, 8 * workers)):
                restored_stamps.update(filter(None, pool.map(restore_file, batch)))
    started = phase("copy_files_s", started)
    _items().import_metadata(data, manifest['metadata'])
    _items().stamp_restored_work(os.path.join(local, 'work'))
    phase("metadata_s", started)
    if unconfirmed:                      # the newest copy has now opened, so the one before it may go
        confirmed(lambda: finish_save(vol, still_mine), commit)
    # Restore finishes before the serve opens traffic. Publish one complete map,
    # replacing the previous restore's receipts without retaining other stores.
    _RESTORED_STAMPS = restored_stamps
    if report is not None:
        report['newest_mtime'] = _manifest_newest(manifest)
        report['packed_files'] = len(packed)
    return len(manifest['files'])


def fresh(local):
    return not os.path.isfile(os.path.join(local, 'data', _items().FORMAT_FILE))


def store_token(local):
    """A value that changes with every change to the item store of ``local``, or None for a store never made."""
    return _token(os.path.join(local, 'data'))


def newest_mtime(vol):
    return _manifest_newest(_read_manifest(vol))


def _manifest_newest(manifest):
    if manifest is None:
        return None
    # The generated snapshot and retained archives have their own write clocks.
    # Report the source state in the accepted snapshot instead.
    times = [info[1] / 1e9 for info in manifest['files'].values()]
    times.extend(entry['document']['published_ns'] / 1e9 for entry in manifest['metadata']['items'])
    return max(times) if times else None


def usage(vol):
    return saved_usage(vol)


def read_stamp(path: str) -> dict:
    """Read a layout stamp without mistaking unreadable storage for a foreign layout."""
    for attempt in range(3):
        try:
            with open(path, encoding="utf-8") as f:
                doc = json.load(f)
            if not isinstance(doc, dict) or not isinstance(doc.get("layout"), str):
                raise ValueError(f"{path} is not a layout stamp")
            return doc
        except FileNotFoundError:
            raise
        except OSError:
            if attempt == 2:
                raise
            time.sleep(0.01 * (attempt + 1))


def saved_roots(vol: str, *, legacy=None) -> list[str]:
    """The active mirror and every pre-cut-over mirror that an explicit saved-copy delete covers."""
    parent, name = os.path.dirname(vol), os.path.basename(vol)

    def is_dir(path):                    # os.path.isdir also says no after a failed read, and that copy would stay
        try:
            return stat.S_ISDIR(os.lstat(path).st_mode)
        except FileNotFoundError:
            return False
    try:
        archived = [os.path.join(parent, n) for n in os.listdir(parent)
                    if (n.startswith((name + ".before-", name + ".candidate-"))
                        or n in (name + '.previous', name + '.legacy', name + '.bootstrap'))
                    and is_dir(os.path.join(parent, n))]
    except FileNotFoundError:
        archived = []
    return [vol, *sorted(archived), *(saved_roots(legacy) if legacy is not None else [])]


def saved_files(vol: str, *, legacy=None):
    """Every regular saved file, including archives whose layout this release cannot interpret."""
    for root in saved_roots(vol, legacy=legacy):
        if os.path.islink(root):
            raise _items().ItemError('snapshot_path', 'A saved-state root cannot be a symbolic link.')
        for directory, dirs, files in os.walk(root):
            dirs[:] = [n for n in dirs if not os.path.islink(os.path.join(directory, n))]
            for name in files:
                path = os.path.join(directory, name)
                if not os.path.islink(path) and os.path.isfile(path):
                    yield path
    if legacy is not None and os.path.isfile(legacy + '.carry-over-report.json'):
        yield legacy + '.carry-over-report.json'


def deletion_open(vol):
    """Whether the owner's deletion of the saved copy (:func:`delete_saved`) was cut off."""
    return _exists(vol + '.deleting')


def deletion_began(vol):
    """Whether a deletion of the saved copy that failed had begun, so that only :func:`finish_deletion` or a commit is
    left. An OSError says that nobody knows."""
    return deletion_open(vol) or not _exists(vol)


def finish_deletion(vol, *, legacy=None, still_mine=None):
    """Take the names of all saved trees away, so that no start reads them, and end the owner's deletion. Only
    renames, so it is short. The caller commits. :func:`remove_leftovers` then removes the trees themselves."""
    nameless = _leftovers(vol)
    for root in saved_roots(vol, legacy=legacy):
        if still_mine is not None and not still_mine():
            raise _items().ItemError('snapshot_lease', 'Lost the data lease while deleting the saved copy.')
        if root not in nameless and _exists(root):
            os.rename(root, _unused_name(vol))
    if legacy is not None:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(legacy + '.carry-over-report.json')
    os.unlink(vol + '.deleting')


def delete_saved(vol, *, legacy=None, still_mine=None, commit=None):
    """Remove all saved trees, including empty directories and pre-cutover state."""
    def check():
        if still_mine is not None and not still_mine():
            raise _items().ItemError('snapshot_lease', 'Lost the data lease while deleting the saved copy.')

    def confirm():
        check()
        if commit is not None:
            commit()
    marker = vol + '.deleting'
    if os.path.lexists(marker):
        with os.fdopen(os.open(marker, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'r') as source:
            if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
                raise _items().ItemError('snapshot_delete', 'The saved-copy deletion marker is unreadable.')
    else:
        saved_roots(vol, legacy=legacy)          # what can't be read is refused before the owner's order is written
        check()
        os.makedirs(os.path.dirname(marker), exist_ok=True)
        with os.fdopen(os.open(marker, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600), 'w') as target:
            target.write('kscope-delete-saved@1\n')
        try:
            check()
        except Exception:
            # Modal publishes what is on the mount, and the container that took over would then delete its own copy.
            os.unlink(marker)
            raise
    # The Volume retains the owner's intent before any restore source goes. The next save or start finishes it.
    confirm()
    finish_deletion(vol, legacy=legacy, still_mine=still_mine)
    confirm()
    for root in _leftovers(vol):
        shutil.rmtree(root)
    confirm()


def saved_usage(vol: str, *, legacy=None) -> int:
    return sum(os.path.getsize(p) for p in saved_files(vol, legacy=legacy))


def old_mirror(vol):
    # New installations have no legacy directory. A negative lookup here
    # avoids two nested lookups and two directory walks on a remote Volume.
    try:
        os.stat(vol)
    except FileNotFoundError:
        return False
    if os.path.isfile(os.path.join(vol, MANIFEST)):
        return False
    stamp = os.path.join(vol, STAMP)
    if os.path.lexists(stamp):
        read_stamp(stamp)
        return True
    for top in ('data', 'work'):
        for parent, dirs, files in os.walk(os.path.join(vol, top), onerror=_unreadable):
            if any(os.path.islink(os.path.join(parent, name)) for name in dirs):
                return True
            for name in files:
                path = os.path.join(parent, name)
                if name in ('.layout.lock', '.gitkeep') and os.path.getsize(path) == 0:
                    continue
                return True
    return False


def legacy_signature(vol):
    """Content identity of the retained old pair, independent of copied inode clocks."""
    digest = hashlib.sha256()
    for top in ('data', 'work'):
        for parent, dirs, files in os.walk(os.path.join(vol, top), onerror=_unreadable, followlinks=False):
            dirs.sort()
            for name in sorted(files + [n for n in dirs if os.path.islink(os.path.join(parent, n))]):
                path = os.path.join(parent, name)
                relative = os.path.relpath(path, vol)
                digest.update(relative.encode('utf8', 'surrogatepass') + b'\0')
                if os.path.islink(path):
                    digest.update(b'link\0' + os.fsencode(os.readlink(path)) + b'\0')
                else:
                    size = os.path.getsize(path)
                    digest.update(str(size).encode() + b'\0')
                    with open(path, 'rb') as stream:
                        for block in iter(lambda: stream.read(1 << 20), b''):
                            digest.update(block)
    return digest.hexdigest()
