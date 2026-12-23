import jax
import jax.numpy as jnp
from jax.sharding import Mesh, NamedSharding, PartitionSpec as P


def setup():
    mesh = Mesh(jax.devices(), ("chips",))
    n = len(jax.devices())
    x = jax.device_put(jnp.ones((1024 * n, 4096), jnp.bfloat16), NamedSharding(mesh, P("chips", None)))
    w = jax.device_put(jnp.ones((4096, 4096), jnp.bfloat16), NamedSharding(mesh, P(None, "chips")))
    return x, w


@jax.jit
def step(x, w):
    for _ in range(3):
        x = jax.nn.relu(x @ w) * 0.0002
    return x
