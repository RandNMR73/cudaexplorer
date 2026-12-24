"""Notes each garbage collection of a watched Python program, in cuda_calls.cpp's file. Python runs this at its start as `sitecustomize`."""
import gc
import os
import threading
import time


def _watch():
    to, began = os.environ.get("CUDA_CALLS_OUT"), {}
    if not to:
        return

    def note(phase, info):
        me = threading.get_native_id()
        if phase == "start":
            began[me] = time.time_ns()
        elif me in began:
            a, b = began.pop(me), time.time_ns()
            if b - a >= 20000:
                fd = os.open(f"{to}.{os.getpid()}", os.O_WRONLY | os.O_APPEND)
                os.write(fd, f"B\t{a}\t{b}\t{me}\tg\tcollect garbage, generation {info['generation']}\t0\t0\t\t\n".encode())
                os.close(fd)
    gc.callbacks.append(note)


_watch()
