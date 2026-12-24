set -e
cd "$(dirname "$0")"
nvcc -O3 -g dots.cu -o /tmp/dots
/tmp/dots
