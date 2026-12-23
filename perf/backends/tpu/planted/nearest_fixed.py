import jax
import jax.numpy as jnp


def setup():
    k = jax.random.key(0)
    return jax.random.normal(k, (2048, 256), jnp.float32), jax.random.normal(k, (16384, 256), jnp.float32)


@jax.jit
def step(queries, points):
    return (queries @ points.T).max(axis=1)
