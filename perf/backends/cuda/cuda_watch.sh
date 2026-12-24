# Builds cuda_watch.cpp against the CUPTI in this image. The newest record of each kind is the one CUPTI writes.
set -e
R=$(python -c "import nvidia,os; print(os.path.join(list(nvidia.__path__)[0],'cu13'))"); I=$R/include; ln -sfn $R /opt/cuda
newest() { grep -ohE "CUpti_Activity$1[0-9]*" $I/cupti_activity.h | sort -uV | tail -1; }
g++ -std=c++17 -O2 -fPIC -shared -I$I -DKERNEL_RECORD=$(newest Kernel) -DCOPY_RECORD=$(newest Memcpy) -DFILL_RECORD=$(newest Memset) \
  /opt/cuda_watch/cuda_watch.cpp -o /opt/cuda_watch/cuda_watch.so -L$R/lib -l:libcupti.so.13 -Wl,-rpath,$R/lib -ldl
g++ -std=c++17 -O2 -fPIC -shared /opt/cuda_watch/cuda_watch_start.cpp -o /opt/cuda_watch/cuda_watch_start.so -ldl
g++ -std=c++17 -O2 -fPIC -shared /opt/cuda_watch/cuda_calls.cpp -o /opt/cuda_watch/cuda_calls.so -ldl -lpthread
# Numba looks for this library where NVIDIA's installer puts it, not where the package does
if [ -e "$R/lib/libnvvm.so.4" ]; then
  mkdir -p "$R/nvvm/lib64"
  for name in libnvvm.so libnvvm.so.4 libnvvm.so.4.0.0; do ln -sfn "$R/lib/libnvvm.so.4" "$R/nvvm/lib64/$name"; done
fi
