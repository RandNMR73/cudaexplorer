import jax
import jax.numpy as jnp


def setup():
    k = jax.random.key(0)
    return jax.random.normal(k, (1024, 257, 257), jnp.bfloat16), jax.random.normal(k, (1024, 257, 257), jnp.bfloat16)


@jax.jit
def step(a, b):
    return jnp.einsum("bij,bjk->bik", a, b)
