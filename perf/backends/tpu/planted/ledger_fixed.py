import jax
import jax.numpy as jnp


def setup():
    n = 100_000_000
    return jnp.ones(n, jnp.float32), jnp.full(n, 2.0, jnp.float32), jnp.full(n, 3.0, jnp.float32)


@jax.jit
def step(price, amount, tax):
    total = price * amount
    return total - total * 0.01 - tax
