import jax
import jax.numpy as jnp
from jax.sharding import Mesh, NamedSharding, PartitionSpec as P


def setup():
    mesh = Mesh(jax.devices(), ("chips",))
    n = len(jax.devices())
    x = jax.device_put(jnp.ones((1024 * n, 4096), jnp.bfloat16), NamedSharding(mesh, P(None, "chips")))
    w = jax.device_put(jnp.ones((4096, 4096), jnp.bfloat16), NamedSharding(mesh, P("chips", None)))
    return x, w


@jax.jit
def step(x, w):
    return jax.nn.relu(x @ w)
