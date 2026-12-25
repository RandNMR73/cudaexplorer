"""Python runs this when it starts, in a program that is being watched: explain.watching() puts this folder on PYTHONPATH.

It reads the names PyTorch's record_function is given, as labels. PyTorch itself keeps them only while its own profiler runs. Nothing is imported here that the program doesn't
import itself, and a sitecustomize of the person's own still runs.
"""
import sys


def _next():
    """The sitecustomize that this one hides."""
    import importlib.util
    import os
    here = os.path.dirname(os.path.abspath(__file__))
    others = [p for p in sys.path if os.path.abspath(p or ".") != here]
    try:
        spec = importlib.machinery.PathFinder.find_spec("sitecustomize", others)
        if spec and spec.loader:
            module = importlib.util.module_from_spec(spec)
            sys.modules["sitecustomize"] = module
            spec.loader.exec_module(module)
    except ImportError:
        pass


class _Watch:
    """Waits for torch.autograd.profiler to be imported, lets the usual finders load it, and wraps two methods afterwards."""

    def find_spec(self, name, path=None, target=None):
        if name != "torch.autograd.profiler":
            return None
        import importlib.util
        sys.meta_path.remove(self)
        spec = importlib.util.find_spec(name)
        if spec and spec.loader and hasattr(spec.loader, "exec_module"):
            run = spec.loader.exec_module

            def exec_module(module):
                run(module)
                try:
                    _wrap(module.record_function)
                except Exception:           # noqa: BLE001  another version of PyTorch: its labels aren't read, and the program is left as it is
                    pass
            spec.loader.exec_module = exec_module
        return spec


def _wrap(kind):
    import ctypes
    lib = ctypes.PyDLL(None)                # PyDLL keeps the interpreter's lock: letting go of it for 50 ns costs more, and changes who runs
    begin, hooks = lib.perf_label_text, lib.perf_label_hooks
    begin.argtypes, begin.restype, hooks.restype = [ctypes.c_char_p], ctypes.c_uint32, ctypes.c_void_p
    table = hooks()
    if not table:
        return
    end = ctypes.PYFUNCTYPE(None, ctypes.c_uint32)(ctypes.c_void_p.from_address(table + 24).value)       # struct perf_hooks: version, name, begin, end
    enter, leave = kind.__enter__, kind.__exit__

    def __enter__(self):
        self._perf_label = begin(str(self.name).encode())
        return enter(self)

    def __exit__(self, *why):
        try:
            return leave(self, *why)
        finally:
            i = self.__dict__.pop("_perf_label", 0)
            if i:
                end(i)
    kind.__enter__, kind.__exit__ = __enter__, __exit__


import importlib.machinery                  # noqa: E402  Python has loaded it already
sys.meta_path.insert(0, _Watch())
_next()
