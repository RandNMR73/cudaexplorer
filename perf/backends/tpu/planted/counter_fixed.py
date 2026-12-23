import jax
import jax.numpy as jnp


def setup():
    return (jnp.ones((64, 64), jnp.float32),)


@jax.jit
def step(x):
    return jax.lax.fori_loop(0, 300, lambda i, x: x + i, x)
