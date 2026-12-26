"""Writes the made-up recordings of machine learning programs. Run: python3 perf/backends/trace/planted/ml_make.py

Nothing here was recorded. Each file follows the recipe that ml_answers.json gives in words, with the answer worked out by hand first. The events have the shape Kineto writes
(libkineto/src/output_json.cpp at ae1f4eb): categories, arguments, `ac2g` flows, and times in microseconds from baseTimeNanoseconds.
"""
import gzip
import io
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
MAIN, BACK, PID = 100, 200, 4242
CARD = {"id": 0, "name": "Made-up GPU", "totalGlobalMem": 25769803776, "computeMajor": 8, "computeMinor": 9, "maxThreadsPerBlock": 1024, "numSms": 60}


class Trace:
    """Times are milliseconds here and microseconds in the file."""

    def __init__(self):
        self.rows, self.link, self.free = [], 1000, {}
        for pid, tid, key, said in ((PID, 0, "process_name", "python3"), (PID, MAIN, "thread_name", "thread 100 (pt_main_thread)"), (PID, BACK, "thread_name", "thread 200 (pt_autograd_0)"),
                                    (0, 0, "process_name", "python3"), (0, 7, "thread_name", "stream 7"), (0, 20, "thread_name", "stream 20")):
            self.rows.append({"ph": "M", "name": key, "ts": 0, "pid": pid, "tid": tid, "args": {"name": said}})

    def on(self, cat, name, a, b, tid=MAIN, pid=PID, **args):
        self.rows.append({"ph": "X", "cat": cat, "name": name, "pid": pid, "tid": tid, "ts": round(a * 1000, 3), "dur": round((b - a) * 1000, 3), "args": args})

    def gpu(self, name, call, start, takes, tid=MAIN, stream=7, cat="kernel", runtime="cudaLaunchKernel", **args):
        """`call` is (start, end) of the host's call. The work starts at `start`, or when its stream is free. Gives its end."""
        self.link += 1
        a = max(start, self.free.get(stream, 0.0))
        self.on("cuda_runtime", runtime, *call, tid=tid, cbid=211, correlation=self.link)
        self.on(cat, name, a, a + takes, tid=stream, pid=0, device=0, context=1, stream=stream, correlation=self.link, **args)
        for ph, pid, t, at in (("s", PID, tid, call[0]), ("f", 0, stream, a)):
            self.rows.append({"ph": ph, "id": self.link, "pid": pid, "tid": t, "ts": round(at * 1000, 3), "cat": "ac2g", "name": "ac2g", **({"bp": "e"} if ph == "f" else {})})
        self.free[stream] = a + takes
        return a + takes

    def op(self, name, a, b, kernel, takes, tid=MAIN, call=0.01, stream=7, shape=(64, 256), **args):
        """An operator that starts one kernel with a call at its end."""
        self.on("cpu_op", name, a, b, tid=tid, **{"Input Dims": [list(shape)], "Input type": ["float"]})
        return self.gpu(kernel, (b - call, b), b, takes, tid=tid, stream=stream, grid=[64, 1, 1], block=[256, 1, 1], **{"est. achieved occupancy %": 40}, **args)

    def back(self, a, b, op="aten::item"):
        """The program reads a value back: it stands in the call until the GPU is done."""
        self.on("cpu_op", op, a, b)
        self.on("cuda_runtime", "cudaStreamSynchronize", a, b, cbid=131, correlation=0)

    def python(self, file, line, name, a, b, tid=MAIN):
        self.on("python_function", f"{file}({line}): {name}", a, b, tid=tid)

    def step(self, i, a, b):
        self.on("user_annotation", f"ProfilerStep#{i}", a, b)

    def text(self):
        doc = {"schemaVersion": 1, "deviceProperties": [CARD], "distributedInfo": {"backend": "nccl", "rank": 1, "world_size": 4}, "made_up": "by perf/backends/trace/planted/ml_make.py, not recorded",
               "displayTimeUnit": "ms", "baseTimeNanoseconds": 1700000000000000000, "traceEvents": self.rows, "traceName": "made_up.json"}
        return json.dumps(doc, separators=(",", ":"))


def loader(wait=60.0):
    t = Trace()
    for i in range(5):
        a = i * (40 + wait)
        t.step(10 + i, a, a + 40 + wait)
        t.on("user_annotation", "enumerate(DataLoader)#_MultiProcessingDataLoaderIter.__next__", a, a + wait)
        for k in range(20):
            done = t.op("aten::conv2d", a + wait + k / 2, a + wait + (k + 1) / 2, "void at::native::conv_kernel<float>(float*, int)", 1.0, shape=(32, 64, 56, 56))
        t.back(a + wait + 10, done)
    return t


def ops(takes=0.5):
    t = Trace()
    for i in range(5):
        a = i * 200 * takes
        t.step(10 + i, a, a + 200 * takes)
        for k in range(200):
            t.op("aten::mul" if k % 2 else "aten::add", a + k * takes, a + (k + 1) * takes, "void at::native::vectorized_elementwise_kernel<4, float>(int)", 0.1)
    return t


def item(back=True):
    """Without the reading back, each turn is the operator alone and the GPU works behind the program's back."""
    t = Trace()
    for i in range(5):
        a = i * (100 if back else 30)
        t.step(10 + i, a, a + (100 if back else 30))
        t.python("train.py", 20, "train_step", a, a + (100 if back else 30))
        for k in range(50):
            b = a + (2 if back else 0.6) * k
            done = t.op("aten::linear", b, b + 0.6, "void at::native::gemm<float>(float)", 0.6)
            if back:
                t.back(b + 0.6, done)
                t.python("train.py", 40, "log", done, b + 2)
    return t


def comm(together=False):
    t = Trace()
    for i in range(5):
        a = i * (71 if together else 100)
        t.step(10 + i, a, a + (71 if together else 100))
        begins = max(a + 0.5, t.free.get(7, 0.0))
        done = t.op("aten::mm", a, a + 0.5, "void at::native::gemm<float>(float)", 15)
        t.on("cpu_op", "record_param_comms", a + 0.05, a + 0.3, **{"Collective name": "allreduce", "dtype": "Float", "In msg nelems": 25000000, "Out msg nelems": 25000000, "Group size": 4,
                                                                 "Process Group Name": "0", "Process Group Ranks": "[0, 1, 2, 3]", "Seq": i + 1})
        sent = t.gpu("ncclKernel_AllReduce_RING_LL_Sum_float(ncclWorkElem)", (a + 0.2, a + 0.21), begins + 10, 70, stream=20)
        t.gpu("void at::native::softmax<float>(float)", (a + 0.4, a + 0.41), done if together else sent, 20)
    return t


def copy(pinned=False):
    t = Trace()
    for i in range(5):
        takes = 7 if pinned else 70
        a = i * (30 + takes)
        t.step(10 + i, a, a + 30 + takes)
        t.on("cpu_op", "aten::to", a, a + takes, **{"Input Dims": [[256, 3, 224, 224]], "Input type": ["float"]})
        t.gpu(f"Memcpy HtoD ({'Pinned' if pinned else 'Pageable'} -> Device)", (a, a + takes), a, takes, cat="gpu_memcpy", runtime="cudaMemcpyAsync", bytes=154140672)
        done = t.op("aten::conv2d", a + takes, a + takes + 0.5, "void at::native::conv_kernel<float>(float*, int)", 29)
        t.back(a + takes + 0.5, done)
    return t


def single(load=70):
    t = Trace()
    for i in range(5):
        a = i * (30 + load)
        t.step(10 + i, a, a + 30 + load)
        t.python("train.py", 20, "train_step", a, a + 30 + load)
        t.on("user_annotation", "enumerate(DataLoader)#_SingleProcessDataLoaderIter.__next__", a, a + load)
        t.python("dataset.py", 12, "__getitem__", a, a + load)
        done = t.op("aten::conv2d", a + load, a + load + 0.5, "void at::native::conv_kernel<float>(float*, int)", 25)
        t.back(a + load + 0.5, done)
    return t


def malloc(takes=7.5):
    t = Trace()
    for i in range(5):
        for k in range(10):
            a = (i * 10 + k) * (2.5 + takes)
            if not k:
                t.step(10 + i, a, a + 10 * (2.5 + takes))
            if takes:
                t.on("cuda_runtime", "cudaMalloc", a + 0.2, a + 0.2 + takes, cbid=20, correlation=0)
            done = t.op("aten::embedding", a, a + 0.5 + takes, "void at::native::gemm<float>(float)", 2, call=0.1)
            t.back(a + 0.5 + takes, done)
    return t


def file(takes=60):
    t = Trace()
    for i in range(5):
        a = i * (40 + takes)
        t.step(10 + i, a, a + 40 + takes)
        t.python("data.py", 8, "load", a, a + takes)
        t.on("python_function", "<method 'read' of '_io.BufferedReader' objects>", a, a + takes)
        t.op("ConvolutionBackward0", a + takes, a + takes + 1, "void at::native::conv_kernel<float>(float*, int)", 39, tid=BACK)
    return t


def full():
    t = Trace()
    for i in range(5):
        a = i * 100
        t.step(10 + i, a, a + 100)
        for k in range(100):
            t.op("aten::mm", a + k / 10, a + (k + 1) / 10, "void at::native::gemm<float>(float)", 1.0)
    return t


def files():
    """name -> the file's text, before it is zipped."""
    return {"torch_loader.json.gz": loader().text(), "torch_loader_fixed.json.gz": loader(4.0).text(), "torch_ops.json.gz": ops().text(), "torch_ops_fixed.json.gz": ops(0.12).text(),
            "torch_item.json.gz": item().text(), "torch_item_fixed.json.gz": item(False).text(), "torch_comm.json.gz": comm().text(), "torch_comm_fixed.json.gz": comm(True).text(),
            "torch_copy.json.gz": copy().text(), "torch_copy_fixed.json.gz": copy(True).text(), "torch_single.json.gz": single().text(), "torch_single_fixed.json.gz": single(5).text(),
            "torch_malloc.json.gz": malloc().text(), "torch_malloc_fixed.json.gz": malloc(0).text(), "torch_file.json.gz": file().text(), "torch_file_fixed.json.gz": file(3).text(),
            "torch_full.json.gz": full().text()}


def zipped(text) -> bytes:
    out = io.BytesIO()
    with gzip.GzipFile("", "wb", 9, out, 0) as f:
        f.write(text.encode())
    return out.getvalue()


if __name__ == "__main__":
    for name, text in files().items():
        (HERE / name).write_bytes(zipped(text))
