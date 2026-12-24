# /// script
# requires-python = ">=3.11"
# dependencies = ["modal==1.5.5"]
# ///
"""Builds measure.cu, or caches.cu, and runs it once on a GPU in the person's Modal workspace. Started by measure.py. Nothing stays: the app ends with the run."""
import os
import subprocess
from pathlib import Path

import modal

HERE = Path(__file__).resolve().parent
PROGRAM = os.environ.get("MEASURE_PROGRAM", "measure.cu")


def image():
    if not modal.is_local():
        return None
    find = "import nvidia,os; print(os.path.join(list(nvidia.__path__)[0],'cu13'))"
    return (modal.Image.debian_slim(python_version="3.12").apt_install("build-essential", "binutils")
            .uv_pip_install("nvidia-cuda-nvcc", "nvidia-cuda-crt", "nvidia-nvvm", "nvidia-cuda-runtime")
            .add_local_file(HERE / PROGRAM, "/opt/measure.cu", copy=True)
            .run_commands(f'ln -sfn "$(python -c "{find}")" /opt/cuda', "/opt/cuda/bin/nvcc -O3 -std=c++17 /opt/measure.cu -o /opt/measure"))


app = modal.App("gpu-measure")


@app.function(image=image(), gpu=os.environ.get("MEASURE_GPU", "L4"), cpu=2, memory=4096, timeout=600, max_containers=1)
def run():
    p = subprocess.run(["/opt/measure"], capture_output=True, text=True, timeout=540)
    if p.returncode:
        raise RuntimeError((p.stderr or p.stdout)[-900:])
    return p.stdout


@app.local_entrypoint()
def main():
    Path(os.environ["MEASURE_REPLY"]).write_text(run.remote(), encoding="utf-8")
