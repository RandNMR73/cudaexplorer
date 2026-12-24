"""Move particles under gravity with Warp, reading them from a list at every step."""
import numpy as np
import warp as wp


@wp.kernel
def move(pos: wp.array(dtype=wp.vec3), vel: wp.array(dtype=wp.vec3), dt: float):
    i = wp.tid()
    vel[i] = vel[i] + wp.vec3(0.0, -9.8, 0.0) * dt
    pos[i] = pos[i] + vel[i] * dt


wp.init()
places = np.random.rand(20000, 3).tolist()
vel = wp.zeros(20000, dtype=wp.vec3, device="cuda")
for step in range(900):
    pos = wp.array(places, dtype=wp.vec3, device="cuda")
    wp.launch(move, dim=20000, inputs=[pos, vel, 0.01], device="cuda")
    places = pos.numpy().tolist()
print(places[0])
