#!/bin/bash
# pi_record.sh: runs a program on a Raspberry Pi under Linux perf and writes a recording that `perf why` can explain.
#
#   ./pi_record.sh [-o OUT.boardlog] ./program ARGS...
#
# Build the program with -g, so that time can be given to source lines. Copy OUT.boardlog to your computer and run
#   python3 explorer.py perf why OUT.boardlog
#
# It needs perf (sudo apt install linux-perf) and permission to count your own programs:
#   sudo sysctl kernel.perf_event_paranoid=1      (until the next restart)
# It runs the program several times, once for each small group of counters, so that none of them has to be estimated. It changes no
# setting, needs no root and sends nothing anywhere. The recording holds the command you typed and your program's file and function names.
# Not tried on a real Pi yet.
set -u
export LC_ALL=C
out=recording.boardlog
if [ "${1:-}" = "-o" ]; then out=${2:?a file name after -o}; shift 2; fi
if [ $# -eq 0 ]; then sed -n '2,15s/^# \{0,1\}//p' "$0"; exit 2; fi
command -v perf >/dev/null || { echo "perf isn't installed: sudo apt install linux-perf" >&2; exit 1; }

part=$(awk -F': *' '/^CPU part/ {print $2; exit}' /proc/cpuinfo)
case $part in
  0xd03) board=pi3; groups=("r01,r03,r17,r10" "re7,re4,re5,re6" "re8,re1,re2,re0") ;;     # Cortex-A53: what each stalled cycle waited for
  0xd08) board=pi4; groups=("r01,r03,r17,r10" "r05,r02,r12,r08") ;;                       # Cortex-A72: counts only, no stalled cycles
  0xd0b) board=pi5; groups=("r23,r24,r10,r0f" "r01,r03,r17,r2a" "r05,r2d,r37,r14") ;;     # Cortex-A76: cycles the front or back end stalled
  *) echo "This isn't a Pi the reader knows (CPU part $part)." >&2; exit 1 ;;
esac

data=$(mktemp) && said=$(mktemp) || exit 1
trap 'rm -f "$data" "$said"' EXIT
{
  echo "boardlog 1"
  echo "kind pi"
  echo "board $board"
  echo "model $(tr -d '\0' </proc/device-tree/model 2>/dev/null)"
  echo "part $part"
  echo "command $*"
  echo "kernel $(uname -r)"
  for c in /sys/devices/system/cpu/cpu0/cache/index*; do
    [ -r "$c/size" ] && echo "cache L$(cat "$c/level") $(cat "$c/type") $(cat "$c/size")"
  done
  [ -r /sys/devices/system/cpu/cpu0/cpufreq/scaling_cur_freq ] && echo "clock $(cat /sys/devices/system/cpu/cpu0/cpufreq/scaling_cur_freq)000"
  command -v vcgencmd >/dev/null && echo "$(vcgencmd get_throttled | tr = ' ') before"
} >"$out"

for g in "${groups[@]}"; do
  echo "stat" >>"$out"
  # :u counts your program and not the kernel. The braces make the group count together or not at all.
  events=$(echo "cycles,instructions,$g" | sed 's/,/:u,/g; s/$/:u/')
  if ! perf stat -x, -o "$said" -e task-clock -e "{$events}" -- "$@" >/dev/null; then
    echo "The program failed, or perf couldn't count. perf said:" >&2; cat "$said" >&2; exit 1
  fi
  grep -v '^#' "$said" | grep . >>"$out"
done

if perf record -q -e cycles:u -o "$data" -- "$@" >/dev/null; then
  echo "report" >>"$out"
  perf report -i "$data" --stdio -q --percent-limit 0.5 -t '|' -F overhead,sym,srcline 2>/dev/null | grep '|' >>"$out"
fi
command -v vcgencmd >/dev/null && echo "$(vcgencmd get_throttled | tr = ' ') after" >>"$out"
echo "end" >>"$out"
echo "Wrote $out"
