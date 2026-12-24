"""Draw tokens one at a time from a small JAX model, choosing each on the GPU."""
import jax
import jax.numpy as jnp

w = jax.random.normal(jax.random.PRNGKey(0), (512, 50000))


@jax.jit
def draw(h, key):
    return jax.random.categorical(key, (jnp.tanh(h) @ w) / 50)


h, picked = jnp.ones(512), []
keys = jax.random.split(jax.random.PRNGKey(1), 1200)
for step in range(1200):
    picked.append(draw(h, keys[step]))
    h = h + 0.001
print(int(jnp.stack(picked).sum()))
