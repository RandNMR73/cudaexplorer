import numpy as np
import jax
import jax.numpy as jnp


def setup():
    return jax.device_put(np.ones((4096, 4096), np.float32)), jnp.ones((4096, 256), jnp.float32)


@jax.jit
def step(batch, w):
    return (batch @ w).sum()
