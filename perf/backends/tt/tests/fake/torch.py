"""Just enough of torch for the planted programs to run against the stand-in."""
bfloat16, int32 = "bfloat16", "int32"


class Fake:
    dtype = None

    def __getattr__(self, name):
        return lambda *a, **k: self


def _new(*a, **k):
    return Fake()


rand = randn = randint = ones = zeros = _new
