#!/bin/bash
# Records everything the job view needs to be checked on real GPUs, in one short run. For a Linux machine with 2 or more NVIDIA GPUs (4 or more checks all of it), PyTorch, and Nsight Systems if it is there.
#
#     bash job/capture.sh OUT          about 5 minutes on 4 GPUs once PyTorch is installed (an estimate: it has not run yet). OUT will hold about 1 GB
#
# It installs nothing, changes no setting of the machine, and sends nothing anywhere. OUT holds this machine's name, but no serial numbers of its GPUs: look before you share it.
# What comes back, and what each part checks, is in docs/PERF_JOB.md, "What a real run must show".
set -u
out=${1:?Say where to: bash job/capture.sh OUT}
here=$(cd "$(dirname "$0")" && pwd)
mkdir -p "$out/topology"
out=$(cd "$out" && pwd)
gpus=$(nvidia-smi -L | wc -l)
[ "$gpus" -ge 2 ] || { echo "This needs 2 GPUs or more, and here there are $gpus."; exit 1; }
python3 -c 'import torch, sys; sys.exit(0 if torch.cuda.is_available() and torch.distributed.is_nccl_available() else 1)' || { echo "PyTorch with CUDA and NCCL is missing."; exit 1; }

keep() { local name=$1; shift; "$@" 2>&1 | sed -E 's/\(UUID[^)]*\)//; s/(GUID|LID).*/\1 (left out)/' > "$out/topology/$name.txt" || true; }
keep topo nvidia-smi topo -m
keep nvlink nvidia-smi nvlink -s
keep pcie nvidia-smi --query-gpu=index,name,pcie.link.gen.current,pcie.link.gen.max,pcie.link.width.current,pcie.link.width.max --format=csv
keep before nvidia-smi --query-gpu=index,clocks.sm,clocks.mem,temperature.gpu,power.draw,clocks_event_reasons.active,memory.used --format=csv
keep numa lscpu
command -v ibstat > /dev/null && keep ib ibstat
python3 -c 'import torch; print(torch.__version__, torch.version.cuda, torch.distributed.is_nccl_available() and torch.cuda.nccl.version())' > "$out/topology/versions.txt"

failed=0
one() {   # name, GPUs, case, more words
  local name=$1 n=$2 what=$3; shift 3
  echo "== $name: $what on $n GPUs"
  timeout 180 torchrun --standalone --nproc-per-node "$n" "$here/capture_torch.py" "$out/$name" --case "$what" "$@" > "$out/$name.log" 2>&1 || { echo "   failed: see $name.log"; failed=$((failed + 1)); }
}
for c in healthy more_work same_kernels input changes late_sender links exposed hidden; do one "$c" "$gpus" "$c"; done
[ "$gpus" -ge 4 ] && one groups "$gpus" groups
for ((n = 1; n < gpus; n *= 2)); do one "size_$n" "$n" healthy; done

if command -v nsys > /dev/null; then      # the same job through the other recorder: both must give the same split
  echo "== nsys"
  mkdir -p "$out/nsys"
  timeout 300 torchrun --standalone --nproc-per-node "$gpus" --no-python bash -c \
    'nsys profile -t cuda,nvtx -s none -o "'"$out"'/nsys/rank$RANK" python3 "'"$here"'/capture_torch.py" "'"$out"'/nsys_out" --case more_work --no-profile' > "$out/nsys.log" 2>&1 || { echo "   failed: see nsys.log"; failed=$((failed + 1)); }
  for r in "$out"/nsys/*.nsys-rep; do [ -e "$r" ] && nsys export --type sqlite --output "${r%.nsys-rep}.sqlite" "$r" >> "$out/nsys.log" 2>&1; done
else
  echo "Nsight Systems isn't here, so its reader stays unchecked."
fi
keep after nvidia-smi --query-gpu=index,clocks.sm,clocks.mem,temperature.gpu,power.draw,clocks_event_reasons.active,memory.used --format=csv
echo "Done, $failed failed. Then: for d in healthy more_work ...; do python3 explorer.py job $out/\$d --text; done"
[ "$failed" -eq 0 ]
