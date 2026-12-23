# saxpy in plain Python: y = a * x + y, one element at a time.
# The listing is bytecode. After a run, the Interpreter tab shows how often each
# instruction ran and which ones Python rewrote into faster forms.
#@ n = 4096
#@ a = 2.5
#@ x: f32[n]
#@ out y: f32[n]
#@ flops = 2*n


def kernel(n, a, x, y):
    for i in range(n):
        y[i] = a * x[i] + y[i]


def reference(n, a, x, y):
    y[:] = type(y)("f", [a * p + q for p, q in zip(x, y)])
