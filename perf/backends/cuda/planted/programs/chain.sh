set -e
cd "$(dirname "$0")"
nvcc -O3 -g chain.cu -o /tmp/chain
/tmp/chain
