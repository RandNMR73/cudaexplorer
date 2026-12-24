"""Applies settings, kept as text, to an image."""
import json

import mlx.core as mx

text = json.dumps({"gains": [i / 5000 for i in range(20000)], "bias": 0.25})
image = mx.random.uniform(shape=(512, 512))
for frame in range(200):
    settings = json.loads(text)
    image = mx.clip(image * settings["gains"][frame] + settings["bias"], 0, 1)
    mx.eval(image)
print(float(image.sum()))
