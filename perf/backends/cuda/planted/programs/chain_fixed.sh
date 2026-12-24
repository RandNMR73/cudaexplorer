set -e
cd "$(dirname "$0")"
nvcc -O3 -g chain_fixed.cu -o /tmp/chain_fixed
/tmp/chain_fixed
