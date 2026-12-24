set -e
cd "$(dirname "$0")"
nvcc -O3 -g dots_fixed.cu -o /tmp/dots_fixed
/tmp/dots_fixed
