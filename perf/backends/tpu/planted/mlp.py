import jax
import jax.numpy as jnp


def setup():
    k = jax.random.key(0)
    return jax.random.normal(k, (8192, 4096), jnp.bfloat16), [jax.random.normal(jax.random.key(i), (4096, 4096), jnp.bfloat16) for i in range(6)]


@jax.jit
def step(x, layers):
    for w in layers:
        x = jax.nn.relu(x @ w) * 0.015625
    return x
