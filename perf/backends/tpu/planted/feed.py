import numpy as np
import jax
import jax.numpy as jnp


def setup():
    return np.ones((4096, 4096), np.float32), jnp.ones((4096, 256), jnp.float32)


@jax.jit
def score(batch, w):
    return (batch @ w).sum()


def step(batch, w):
    return score(batch, w)
