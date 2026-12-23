import jax
import jax.numpy as jnp


def setup():
    return (jnp.ones((64, 64), jnp.float32),)


@jax.jit
def add(x, i):
    return x + i


def step(x):
    for i in range(300):
        x = add(x, i)
    return x
