import itertools

import jax
import jax.numpy as jnp

LENGTH = itertools.count(1000)


def setup():
    return (jnp.ones((256, 256), jnp.float32),)


@jax.jit
def encode(tokens, w):
    return jnp.tanh(tokens @ w).sum()


def step(w):
    return encode(jnp.ones((next(LENGTH), 256), jnp.float32), w)
