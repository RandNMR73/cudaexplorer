import itertools

import jax
import jax.numpy as jnp

LENGTH = itertools.count(1000)


def setup():
    return (jnp.ones((256, 256), jnp.float32),)


@jax.jit
def encode(tokens, used, w):
    keep = jnp.arange(tokens.shape[0])[:, None] < used
    return (jnp.tanh(tokens @ w) * keep).sum()


def step(w):
    return encode(jnp.ones((2048, 256), jnp.float32), next(LENGTH) % 2048, w)
