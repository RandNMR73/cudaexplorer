import jax
import jax.numpy as jnp


def setup():
    return jnp.ones((16, 128), jnp.float32), jnp.eye(128, dtype=jnp.float32)


@jax.jit
def token(h, w):
    return jnp.tanh(h @ w)


def step(h, w):
    for _ in range(200):
        h = token(h, w)
    return h
