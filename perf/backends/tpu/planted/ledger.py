import jax
import jax.numpy as jnp


def setup():
    n = 100_000_000
    return jnp.ones(n, jnp.float32), jnp.full(n, 2.0, jnp.float32), jnp.full(n, 3.0, jnp.float32)


@jax.jit
def fees(price, amount):
    return price * amount * 0.01


@jax.jit
def gross(price, amount):
    return price * amount


@jax.jit
def net(total, fee, tax):
    return total - fee - tax


def step(price, amount, tax):
    return net(gross(price, amount), fees(price, amount), tax)
