import jax
import jax.numpy as jnp


def setup():
    k = jax.random.key(0)
    return jax.random.normal(k, (8192, 8192), jnp.bfloat16), jax.random.normal(k, (8192, 8192), jnp.bfloat16)


@jax.jit
def step(a, b):
    return a @ b
