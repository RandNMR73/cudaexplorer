import jax
import jax.numpy as jnp


def setup():
    return (jnp.arange(200_000_000, dtype=jnp.float32),)


@jax.jit
def scale(x):
    return x * 0.5


@jax.jit
def shift(x):
    return x - 3.0


@jax.jit
def clip(x):
    return jnp.clip(x, -1e6, 1e6)


@jax.jit
def square(x):
    return x * x


def step(x):
    return square(clip(shift(scale(x))))
