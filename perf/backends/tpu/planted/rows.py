import jax
import jax.numpy as jnp


def setup():
    k = jax.random.key(0)
    return jax.random.normal(k, (4096, 1024), jnp.float32), jax.random.normal(k, (1024, 1024), jnp.float32)


@jax.jit
def step(x, w):
    return jax.lax.map(lambda row: jnp.tanh(w @ row), x)
