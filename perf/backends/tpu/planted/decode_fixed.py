import jax
import jax.numpy as jnp


def setup():
    return jnp.ones((16, 128), jnp.float32), jnp.eye(128, dtype=jnp.float32)


@jax.jit
def step(h, w):
    return jax.lax.scan(lambda h, _: (jnp.tanh(h @ w), None), h, None, length=200)[0]
