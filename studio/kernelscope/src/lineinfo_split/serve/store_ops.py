"""Store export and import, registered in ``_OPS``.

``store_export`` returns the workspace as a base64 .kscopepack, up to the size that form can carry
(GET downloads a pack of any size from its temporary file); ``store_import`` adds the pack's kernels
that this serve does not have (items/pack.py).
"""
from __future__ import annotations

import base64
import io
import json
import os
import time
import zlib
from typing import BinaryIO, Tuple

from .. import artifact_view, import_artifact, items, versions
from ..catalog_heads import PICKER
from ..clang_setup import defines_to_flags
from ..items import pack as _pack
from ..launch.records import recorded_defines
from ..launch.roots import under_root
from ..names import carried_name_error
from ..provenance import ARTIFACT_SCHEMA
from .project2_store import P2_SCHEMA, validate_project2
from .project_ops import _validate_project
from .recompile_prepare import checked_include_dirs
from .validate import _OpConfig, relabelled_pack_refusal

_IMPORT_MAX = 1 << 30                  # ceiling of a pack carried as base64 in a JSON body
# What a posted import decodes and parses to check its artifacts (_vet_artifacts): each at most _VET_ONE_MAX bytes once
# decoded, and all of them together at most _VET_RATIO times the bytes the pack stores of them, with _VET_ONE_MAX to
# spare. Each pack member is checked once. An honest artifact is stored plain or gzip-encoded at about a tenth of its
# size, so neither bound refuses one, while a payload that decodes 1000 to 1 costs the import no more than one
# artifact's parse. That parse may still take several times its text in memory (a text of many small objects); the
# import runs in a worker (op_table's store_import), so it is that worker's memory cap that bounds it.
_VET_ONE_MAX = 256 << 20
_VET_RATIO = 32


# A kernel called "crush" or "opencode" keeps its artifact under the very name that agent reads its settings from, and an
# import lays it, so that a backup comes back whole (items/pack.py _OWN_DOCUMENT). So it may hold no key of such
# settings: every one of both agents' published schemas (opencode.ai/config.json and charmbracelet/crush schema.json,
# read on 2026-12-21, the retired ones included). No build writes one of them into an artifact.
_AGENT_KEYS = frozenset((
    "$schema agent agents attachment automations autoshare autoupdate command commands compaction custom_tools "
    "default_agent disabled_providers enabled_providers enterprise env experimental formatter hooks identities "
    "instructions layout loglevel lsp mcp media mode model models options permission permissions plugin plugins policies "
    "provider providers reference references server share shell skills small_model snapshot snapshots subagent_depth "
    "timezone tool_output tools update username warming watcher websearch worktree").split())

STORE_EXPORT_KEYS = frozenset()
STORE_IMPORT_KEYS = frozenset({"pack_b64"})


def export_pack_file(data_dir: str, workdir: str) -> Tuple[str, BinaryIO]:
    """(filename, the pack in an unnamed file the caller closes), shared by the POST op and the GET
    download."""
    pack = _pack.export_pack_file(data_dir, workdir)
    return time.strftime("kernelscope-%Y%m%d-%H%M%S") + _pack.SUFFIX, pack


def _op_store_export(cfg: _OpConfig, body: dict) -> Tuple[int, dict]:
    """Export the workspace (its items, heads, kernels' files and projects) as one pack. Base64 in a
    JSON reply has to sit in memory several times over, and past the ceiling no POST import would
    take it, so a larger pack is refused and the GET sends it."""
    fname, pack = export_pack_file(cfg.data_dir, cfg.workdir)
    with pack:
        nbytes = pack.seek(0, os.SEEK_END)
        if nbytes > _IMPORT_MAX:
            return 413, {"ok": False, "stage": "export", "code": "pack_too_large", "bytes": nbytes,
                         "error": f"the pack is {nbytes} bytes, over the {_IMPORT_MAX}-byte cap of "
                                  "its base64 form",
                         "hint": "GET /api/store_export sends a pack of any size as a file, but such a "
                                 "file is a one-way download, because an import refuses a pack over the "
                                 "same cap"}
        pack.seek(0)
        b64 = base64.b64encode(pack.read()).decode("ascii")
    return 200, {"ok": True, "stage": "done", "filename": fname, "bytes": nbytes, "pack_b64": b64}


def _vet_pack(p, workdir: str, flags_policy=None) -> None:
    """Hold what a pack hands a later compile to the checks a build or a save gives it.

    A picker row's ``source`` is a path that serve/patches.py:_find_source compiles from. One
    outside its kernel's work directory is pointed at the laid work file whose place under the
    kernel it ends with, the longest such place when several match, since an honest pack from
    another serve names that serve's own copy, and is dropped only when none matches. A version's
    include directories and recorded defines (a list of strings, as a launch record's), and a
    project@2 document, must pass the checks a posted build and a project save make, else the pack
    is refused."""
    for kernel, heads in p.heads.items():
        row = heads.get(PICKER, {}).get("row")
        if not isinstance(row, dict) or "source" not in row:
            continue
        source = str(row["source"])
        if not under_root(os.path.realpath(source), [os.path.realpath(os.path.join(workdir, kernel))]):
            laid = [rel for rel in p.work.get(kernel, {}) if source.endswith(f"/{kernel}/{rel}")]
            if laid:
                row["source"] = os.path.join(workdir, kernel, max(laid, key=len))
            else:
                del row["source"]
    for ref, item in p.items.items():
        build = item["doc"]["meta"].get("build")
        if ref[0] != "version" or not isinstance(build, dict):
            continue
        tree = os.path.realpath(os.path.join(workdir, p.kernel_of[ref], "tree"))
        _dirs, _abs, refusal = checked_include_dirs(build.get("include_dirs"), tree)
        why = refusal[1]["error"] if refusal is not None else None
        defines = build.get("defines")
        if defines is not None and not (isinstance(defines, list)
                                        and all(isinstance(t, str) for t in defines)):
            why = why or "build.defines is not a list of strings"
        try:
            defines_to_flags(recorded_defines(build))
        except ValueError as e:
            why = why or str(e)
        if why is not None:
            raise _pack.PackError("pack_member", f"version {item['doc']['id']} in the pack: {why}")
    for pid, files in p.projects.items():
        try:
            doc = json.loads(files.get(pid + ".json", b"null"))
        except ValueError:
            doc = None                      # a document no reader can parse reaches no compile
        if isinstance(doc, dict) and doc.get("schema") == P2_SCHEMA:
            _clean, refusal = validate_project2(doc, nvcc_flags_policy=flags_policy)
            if refusal is not None:
                raise _pack.PackError("pack_member", f"project {pid} in the pack: "
                                      + refusal[1]["error"])
        elif pid + ".json" in files and (why := carried_name_error(pid + ".json")):
            # the name of an agent's settings: only what a save takes is a project's, as a save takes known keys only.
            # Of these only `reference` is a settings key too (opencode's retired folder list; crush has none), and
            # opencode's strict format then refuses the `name` and `source` every project holds.
            if _validate_project({"project": doc})[1] is not None:
                raise _pack.PackError("pack_member", f"project {pid} in the pack: {why}")


def _settings_error(file: str, art) -> "str | None":
    """Why the artifact ``art`` may not be laid as ``file``, or None: ``file`` is the name of an agent's settings, and
    ``art`` is no artifact, or holds a key of such settings (_AGENT_KEYS, in any case, as Go's JSON reads a key)."""
    why = carried_name_error(file)
    if why is not None and isinstance(art, dict) and art.get("schema") == ARTIFACT_SCHEMA \
            and _AGENT_KEYS.isdisjoint(key.casefold() for key in art):
        return None
    return why


def _own_artifact(item: dict) -> "bytes | None":
    """The bytes of a pack version's own ``artifact.json``, or None when it has none. PackError when its
    ``meta.resources`` is not an object, or its ``resources.artifact`` names an item file (what every reader of the
    version's artifact opens, versions.resource_path) other than that one: a build writes the reference to its own
    file (versions._publish_version), so a version's artifact is always the file the import checks."""
    vid = item["doc"]["id"]
    resources = item["doc"]["meta"].get("resources", {})
    if not isinstance(resources, dict):
        raise _pack.PackError("pack_member", f"version {vid} in the pack: its meta.resources is not an object")
    rel = resources.get("artifact")
    if isinstance(rel, str) and rel.startswith("items/") and rel != items.ref("version", vid, versions.ARTIFACT_FILE):
        raise _pack.PackError("pack_member", f"version {vid} in the pack: its artifact reference names a file other "
                                             f"than its own {versions.ARTIFACT_FILE}")
    return item["files"].get(versions.ARTIFACT_FILE)


def _decoded(data: bytes) -> "bytes | None":
    """A payload's bytes as its readers decode them (items.payload_stream), at most _VET_ONE_MAX and one more, or None
    for a damaged gzip encoding."""
    try:
        return items.payload_stream(io.BytesIO(data)).read(_VET_ONE_MAX + 1)
    except (OSError, EOFError, ValueError, zlib.error):
        return None


def _vet_artifacts(p, workdir: str, data_dir: "str | None" = None) -> None:
    """Refuse a pack whose artifact holds a line, a column, an offset or an index that is not a whole number
    (artifact_view.bad_number), which the page and every share of the build would otherwise draw as the pack has it,
    or names a source file outside its tree (_file_outside): the kernels' current artifacts (``<kernel>.json``,
    ``<kernel>.fast.json``) and each version's ``artifact.json``, which is the one file its artifact reference may name
    (_own_artifact). With ``data_dir`` only the kernels the
    import may lay are checked (items/pack.py adding(), which it records as ``p.checked``, so the import refuses to lay
    any other); the rest are skipped whole. An artifact that does not decode or parse is refused too, because a
    browser parses some text this serve cannot (a number of thousands of digits, a deep nesting), even where no
    reader here could have read it; so is one that decodes past _VET_ONE_MAX, or a pack whose artifacts decode past
    _VET_RATIO times their stored size and _VET_ONE_MAX more. A posted import runs it (_op_store_import); a new
    person's import of the starting kernels' bake, which the release built, does not."""
    adding = None
    if data_dir is not None:
        adding = p.checked = _pack.adding(data_dir, workdir, p)
    found = []
    for ref, item in p.items.items():
        if ref[0] != "version" or (adding is not None and p.kernel_of[ref] not in adding):
            continue
        data = _own_artifact(item)
        if data is not None:
            found.append((f"version {item['doc']['id']}", data))
    found += [(f"artifact {name}", data) for kernel, files in p.artifacts.items()
              if adding is None or kernel in adding for name, data in files.items()]
    stored = decoded = 0
    for what, data in found:
        text = _decoded(data)
        if text is None:
            raise _pack.PackError("pack_member", f"{what} in the pack: its artifact's encoding is damaged")
        stored, decoded = stored + len(data), decoded + len(text)
        if len(text) > _VET_ONE_MAX or decoded > _VET_RATIO * stored + _VET_ONE_MAX:
            raise _pack.PackError("pack_too_large", f"{what} in the pack: its artifacts decode to more than an "
                                  f"import checks ({_VET_ONE_MAX >> 20} MiB one, {_VET_RATIO} times their size all)")
        try:
            # read as a browser reads it: a byte-order mark dropped and a bad byte replaced
            art = json.loads(text.decode("utf-8-sig", "replace"))
        except (ValueError, RecursionError):
            raise _pack.PackError("pack_member", f"{what} in the pack: its artifact is not JSON this serve reads") \
                from None
        del text
        why = _settings_error(what.removeprefix("artifact "), art) if what.startswith("artifact ") else None
        if why is not None:
            raise _pack.PackError("pack_member", f"{what} in the pack: {why}")
        bad, outside = artifact_view.bad_number(art), _file_outside(art)
        del art                             # so no two parsed artifacts are held at once
        if bad is not None:
            raise _pack.PackError("pack_member", f"{what} in the pack: its {bad} is not a whole number")
        if outside is not None:
            raise _pack.PackError("pack_member", f"{what} in the pack: its file {outside!r} is outside its source tree")


def _file_outside(art) -> "str | None":
    """The first path among the artifact's source files that leaves the source tree, or None. Later ops lay the files by
    these paths in folders of their own, and a build names each inside its tree. A binary import's artifact names
    the paths of its line table instead, which no op lays."""
    files = art.get("files") if isinstance(art, dict) and art.get("origin") != import_artifact.ORIGIN else None
    for f in files if isinstance(files, list) else ():
        rel = f.get("path") if isinstance(f, dict) else None
        if isinstance(rel, str) and any(part in ("", ".", "..") for part in rel.split("/")):
            return rel
    return None


def import_checked(data_dir: str, workdir: str, data: bytes, *, expand_max: int = _pack.MAX_PACK_BYTES,
                   flags_policy=None, also=None, batch=None) -> dict:
    """items.pack.import_pack with _vet_pack, the check every import gets; ``also(pack, workdir)`` sees the checked
    pack before anything is laid, as a posted import's _vet_artifacts does and a new person's import of the starting
    kernels' bake reads its cubins (starting_bake.take)."""
    def vet(p, wd):
        _vet_pack(p, wd, flags_policy=flags_policy)
        if why := relabelled_pack_refusal(p):
            raise _pack.PackError("pack_member", why)
        if also is not None:
            also(p, wd)
    return _pack.import_pack(data_dir, workdir, data, max_bytes=expand_max, vet=vet, batch=batch)


def _op_store_import(cfg: _OpConfig, body: dict, *,
                     expand_max: int = _pack.MAX_PACK_BYTES) -> Tuple[int, dict]:
    """Add a pack's kernels and projects that this serve does not have; one it has is skipped. A
    pack that unpacks to more than ``expand_max`` bytes is refused, and so is one that _vet_pack or
    _vet_artifacts refuses."""
    b64 = body.get("pack_b64")
    if not (isinstance(b64, str) and b64):
        return 400, {"ok": False, "stage": "request",
                     "error": "'pack_b64' must be the base64 of one "
                              ".kscopepack (GET /api/store_export makes "
                              "one)"}
    if len(b64) > (_IMPORT_MAX // 3) * 4:
        return 413, {"ok": False, "stage": "request",
                     "error": f"pack exceeds the {_IMPORT_MAX}-byte cap"}
    try:
        data = base64.b64decode(b64, validate=True)
    except Exception as e:
        return 400, {"ok": False, "stage": "request",
                     "error": f"'pack_b64' does not decode: {e}"}
    try:
        out = import_checked(cfg.data_dir, cfg.workdir, data, expand_max=expand_max,
                             flags_policy=getattr(cfg, "nvcc_flags_policy", None),
                             also=lambda p, wd: _vet_artifacts(p, wd, data_dir=cfg.data_dir))
    except items.ItemError as e:
        status = 503 if e.code in ("family_lock_unavailable", "kernel_lock_unavailable") else 409
        return status, {"ok": False, "stage": "import", "code": e.code, "error": str(e)}
    return 200, {"ok": True, "stage": "done", "imported": out["imported"],
                 "skipped": out["skipped"], "skipped_projects": out["skipped_projects"]}
