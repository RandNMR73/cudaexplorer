"""Load shedding at the serve (docs/ops/LOAD_SHEDDING.md): what each level refuses, judged at the dispatch's entry
(dispatch.py) and at a people front's (people.py), before any work is queued.

The level is rsi_core.shed's file in this serve's work directory. A person's serve, which may not see that file,
has it from its front's word (people.FRONT_HEADER's ``shed``), as it has a release's notice (release_notice.py).

    level 1  GPU work in every form of its op (gpu_ops.GPU_OPS, gpu_use), the CPU work that only prepares it (ktime's
             check and plan, a run's dry run), and the CPU reads of stored GPU results (gpu_ops.GPU_READ_OPS: Warp
             Timeline, traces, profiles, sweeps, captured values, and History's diffs of them)
    level 2  nothing more here: it is the door's (no sign-up or sign-in, persons served as visitors)
    level 3  also every op that runs a tool (compile, assemble, edit, import): what a serve started with
             --no-allow-run refuses (op_table's hermetic flag), and the few hermetic ops that still run the
             assembler, the scheduler or an import (_TOOL_OPS)

A cancel and a pending run's or a CompileIQ campaign's status and result always pass, and so does a run a restart
handed over (dispatch.py),
so work that already runs finishes within its own caps and its answer can be read. Collecting a phased build's early
run or its upgrade is new work at the level that refuses it, because a miss would start the run or the build again.
"""
from __future__ import annotations

from rsi_core import shed as _shed

# The GET routes that read a stored GPU result without the dispatch, each judged as the op it reads like: the serve
# refuses them (handler.py), and so does a people front, before it wakes a person's serve for one (people.py), each
# by the request's path as it came, before its query
GET_OPS = {"/api/profile_report": "profile_get", "/api/h5_raw": "h5_slice"}
# a CompileIQ campaign's reads, GPU ops only because they ask its server: a running campaign is read as a pending run is
_COMPILEIQ_READS = frozenset({"compileiq_capabilities", "compileiq_list", "compileiq_result", "compileiq_servers",
                              "compileiq_status"})
# History's diffs that read stored GPU results, through the code of the GPU_READ_OPS ops (history_ops._op_diff)
_GPU_DIFF_KINDS = frozenset({"ncu", "ktime", "trace"})
# hermetic ops that still run a tool on the CPU: the assembler (an edit's checks), the scheduler and a store's import
_TOOL_OPS = frozenset({"crossval_asm", "inline_sass_optimize", "sass_check", "sass_lint", "store_import"})
# what a POST listing of the source's marks asks to start a capture's worker with (ktime_marks._prewarm); the page's
# GET drops it at any level instead (handler_api._ktime_marks_get)
_PREWARM = ("true", "1")


def level_for(srv) -> int:
    """The level for the serve ``srv``: a person's serve's from its front's word, any other serve's from the file in
    its work directory (one stat)."""
    person = getattr(srv, "person", None)
    if person is not None:
        got = (person.front or {}).get("shed")
        return got if type(got) is int and got in _shed.LEVELS else 0
    workdir = getattr(srv, "workdir", None)
    return 0 if workdir is None else _shed.level(_shed.path(workdir))


def refuses(level: int, op, body) -> bool:
    """Whether ``level`` refuses a request for the op or MCP tool ``op`` with the JSON ``body``. A name that is no op
    (None, or a page's own POST route, which starts with "/") is never refused."""
    if level < 1 or not isinstance(op, str) or op.startswith("/"):
        return False
    from .drain import _AGENT_PAST_GRACE
    from .gpu_ops import GPU_OPS, GPU_READ_OPS, MCP_NAMED_OPS, gpu_use
    name = MCP_NAMED_OPS.get(op, op)
    body = body if isinstance(body, dict) else {}
    if name in _AGENT_PAST_GRACE or name in _COMPILEIQ_READS:
        return False                    # a cancel, and a pending run's or campaign's status and result
    kind = body.get("kind")
    if (name in GPU_OPS or name in GPU_READ_OPS or name == "ktime" or gpu_use(name, body) is not None
            or name == "diff" and isinstance(kind, str) and kind in _GPU_DIFF_KINDS
            or name == "ktime_marks" and (body.get("prewarm") is True or body.get("prewarm") in _PREWARM)):
        return True
    if level >= 3:
        from .op_table import _OPERATIONS, _op_is_hermetic
        return name in _TOOL_OPS or name in _OPERATIONS and not _op_is_hermetic(name, body)
    return False


def refusal_for(srv, op, body) -> "dict | None":
    """The refusal (rsi_core.shed.refusal, sent with 503) of a request the serve ``srv``'s level refuses, or None."""
    level = level_for(srv)
    return _shed.refusal(level) if refuses(level, op, body) else None


def field(srv) -> "dict | None":
    """The ``shed`` field of a page's activity poll: the level's banner words, or None at level 0."""
    return _shed.words(level_for(srv))
