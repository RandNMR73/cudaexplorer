import jax
import jax.numpy as jnp


def setup():
    return (jnp.arange(200_000_000, dtype=jnp.float32),)


@jax.jit
def step(x):
    x = jnp.clip(x * 0.5 - 3.0, -1e6, 1e6)
    return x * x
