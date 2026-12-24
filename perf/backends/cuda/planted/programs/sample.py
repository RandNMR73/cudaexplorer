"""Draw tokens one at a time from a small JAX model, choosing each on the CPU."""
import jax
import jax.numpy as jnp
import numpy as np

w = jax.random.normal(jax.random.PRNGKey(0), (512, 50000))


@jax.jit
def logits(h):
    return jnp.tanh(h) @ w


h, picked = jnp.ones(512), []
rng = np.random.default_rng(0)
for step in range(1200):
    p = np.exp(np.asarray(logits(h), dtype=np.float64) / 50)
    order = np.argsort(-p)
    p = p[order] / p.sum()
    picked.append(int(order[rng.choice(len(p), p=p / p.sum())]))
    h = h + 0.001
print(sum(picked))
