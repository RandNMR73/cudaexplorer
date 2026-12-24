"""Your own labels for the profiler, in Python 3.9 and later. Copy this file beside a program; it needs nothing else.

    import perf_label as perf
    with perf.region("request"): ...            a region
    with perf.step("train", i): ...             the same, with a number: a training step, a frame, a batch
    for i in perf.steps("train", range(100)): ...       each turn of a loop as a step
    @perf.labelled                              every call of a function
    perf.event("cache miss")                    a moment
    perf.value("queue", len(queue))             a number that changes
    perf.begin("rpc", key); perf.end("rpc", key)        begun in one place, or on one thread, and ended in another

Without the profiler each one does nothing. A name should stay the same at one place in the code: put what changes into the number.
"""
import functools
import os
import sys

NONE = -(1 << 63)
_hooks = None


class _Nothing:
    __slots__ = ()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return None


_nothing = _Nothing()


def _find():
    """The profiler's functions, when its library is loaded into this process."""
    if not (os.environ.get("DYLD_INSERT_LIBRARIES") or os.environ.get("LD_PRELOAD") or os.environ.get("PERF_WHOLE_DIR")):
        return None                             # so that ctypes is only loaded when there can be one
    import ctypes as c
    text, u32, u64, i64 = c.c_char_p, c.c_uint32, c.c_uint64, c.c_int64

    class Hooks(c.Structure):
        _fields_ = [("version", u32), ("name", c.PYFUNCTYPE(u32, text, text, c.c_int)), ("begin", c.PYFUNCTYPE(None, u32, i64)), ("end", c.PYFUNCTYPE(None, u32)),
                    ("frame", c.PYFUNCTYPE(None, u32, i64)), ("event", c.PYFUNCTYPE(None, u32, i64)), ("value", c.PYFUNCTYPE(None, u32, c.c_double)),
                    ("begin_key", c.PYFUNCTYPE(None, u32, u64, i64)), ("end_key", c.PYFUNCTYPE(None, u32, u64))]
    try:
        f = c.CDLL(None).perf_label_hooks
    except (OSError, AttributeError):
        return None
    f.restype = c.POINTER(Hooks)
    got = f()
    return got.contents if got else None


try:
    _hooks = _find()
except Exception:  # noqa: BLE001 - a label must never stop the program
    _hooks = None

if _hooks is None:
    def region(name):
        return _nothing

    def step(name, number):
        return _nothing

    def steps(name, things):
        return things

    def labelled(f):
        return f

    def event(name, number=None):
        return None

    def value(name, number):
        return None

    def begin(name, key):
        return None

    def end(name, key):
        return None
else:
    _ids, _begin, _end, _event, _value, _begin_key, _end_key = {}, _hooks.begin, _hooks.end, _hooks.event, _hooks.value, _hooks.begin_key, _hooks.end_key

    def _id(name, up=2):
        got = _ids.get(name)
        if got is None:
            at = sys._getframe(up)
            got = _ids[name] = _hooks.name(str(name).encode(), at.f_code.co_filename.encode("utf-8", "replace"), at.f_lineno)
        return got

    class _Region:
        __slots__ = ("id", "number")

        def __init__(self, ident, number):
            self.id, self.number = ident, number

        def __enter__(self):
            _begin(self.id, self.number)
            return self

        def __exit__(self, *_):
            _end(self.id)

    def region(name):
        return _Region(_id(name), NONE)

    def step(name, number):
        return _Region(_id(name), int(number))

    def steps(name, things):
        ident = _id(name)

        def turns():
            for i, x in enumerate(things):
                _begin(ident, x if type(x) is int else i)
                try:
                    yield x
                finally:
                    _end(ident)
        return turns()

    def labelled(f):
        ident = _hooks.name(f.__qualname__.encode(), f.__code__.co_filename.encode("utf-8", "replace"), f.__code__.co_firstlineno)

        @functools.wraps(f)
        def call(*a, **k):
            _begin(ident, NONE)
            try:
                return f(*a, **k)
            finally:
                _end(ident)
        return call

    def _key(key):
        return hash(key) & 0xFFFFFFFFFFFFFFFF

    def event(name, number=None):
        _event(_id(name), NONE if number is None else int(number))

    def value(name, number):
        _value(_id(name), float(number))

    def begin(name, key):
        _begin_key(_id(name), _key(key), NONE)

    def end(name, key):
        _end_key(_id(name), _key(key))
