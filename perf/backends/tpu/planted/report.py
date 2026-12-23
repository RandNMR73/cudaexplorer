import numpy as np
import jax
import jax.numpy as jnp


def setup():
    return jnp.ones((4096, 2048), jnp.float32), jnp.ones((2048, 4096), jnp.float32)


@jax.jit
def forward(x, w):
    return x @ w


def step(x, w):
    out = np.asarray(forward(x, w))
    return float(out[:, 0].mean())
