import jax
import jax.numpy as jnp


def setup():
    return jnp.ones((1024, 1024), jnp.float32), jnp.ones((1024, 1024), jnp.float32), 0.1


@jax.jit
def step(w, g, rate):
    return w - rate * (g + 0.01 * w)
