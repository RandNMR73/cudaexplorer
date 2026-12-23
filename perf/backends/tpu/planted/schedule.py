import jax
import jax.numpy as jnp


def setup():
    return jnp.ones((1024, 1024), jnp.float32), jnp.ones((1024, 1024), jnp.float32), 0.1


def step(w, g, rate):
    update = jax.jit(lambda w, g: w - rate * (g + 0.01 * w))
    return update(w, g)
