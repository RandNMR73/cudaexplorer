import jax
import jax.numpy as jnp


def setup():
    k = jax.random.key(0)
    return jax.random.normal(k, (1024, 256, 256), jnp.bfloat16), jax.random.normal(k, (1024, 256, 256), jnp.bfloat16)


@jax.jit
def step(a, b):
    return jnp.matmul(jnp.matmul(a, b) * 0.0625, b)
