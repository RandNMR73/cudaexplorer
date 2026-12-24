"""Move particles under gravity with Warp, keeping them on the GPU."""
import numpy as np
import warp as wp


@wp.kernel
def move(pos: wp.array(dtype=wp.vec3), vel: wp.array(dtype=wp.vec3), dt: float):
    i = wp.tid()
    vel[i] = vel[i] + wp.vec3(0.0, -9.8, 0.0) * dt
    pos[i] = pos[i] + vel[i] * dt


wp.init()
pos = wp.array(np.random.rand(20000, 3).tolist(), dtype=wp.vec3, device="cuda")
vel = wp.zeros(20000, dtype=wp.vec3, device="cuda")
for step in range(900):
    wp.launch(move, dim=20000, inputs=[pos, vel, 0.01], device="cuda")
print(pos.numpy()[0])
