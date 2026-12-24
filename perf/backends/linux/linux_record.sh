#!/bin/sh
# linux_record.sh: runs a program on a Linux machine, of any processor, and writes one file that says where its time went.
#
#   sh linux_record.sh [-o FILE.linuxlog] [--no-lines] [--] PROGRAM ARGS...
#   sh linux_record.sh --check          says what it could record on this machine, and runs nothing of yours
#
# Copy this one file to the machine, and copy the .linuxlog back. On the computer that has the explorer:
#   python3 explorer.py why FILE.linuxlog
#
# It starts your program once. It needs a shell and awk, uses perf when that is there and allowed, asks for no root, installs nothing,
# changes no setting and sends nothing. Without perf it still gives the time, the waits and the page faults, from /proc.
# In the file: the processor's name, the kernel's version, the number of cores, the program's name, the names of its threads, functions,
# libraries and source files (without their folders), and counts. Not in it: the program's arguments, its output, its environment, folders,
# or this machine's name. It is plain text, so read it before you send it to anyone. Build the program with -g for source lines.
set -u
LC_ALL_WAS=${LC_ALL-unset}
P=${LINUXLOG_ROOT:-}/proc S=${LINUXLOG_ROOT:-}/sys                      # another root is for this script's own tests
out= lines=yes check=no
while [ $# -gt 0 ]; do
  case $1 in
    -o) [ $# -gt 1 ] || { echo "A file name goes after -o." >&2; exit 2; }; out=$2; shift 2 ;;
    --no-lines) lines=no; shift ;;
    --check) check=yes; shift ;;
    --) shift; break ;;
    -*) echo "There is no option $1." >&2; exit 2 ;;
    *) break ;;
  esac
done
if [ $# -eq 0 ] && [ $check = no ]; then sed -n '2,14s/^# \{0,1\}//p' "$0"; exit 2; fi
if [ ! -r "$P/uptime" ]; then echo "This isn't Linux: there is no /proc here. Run it on the Linux machine." >&2; exit 1; fi
command -v awk >/dev/null 2>&1 || { echo "It needs awk." >&2; exit 1; }
umask_was=$(umask)
umask 077
tmp=$(mktemp -d "${TMPDIR:-/tmp}/linuxlog.XXXXXX") || exit 1
trap 'rm -rf "$tmp"' EXIT
trap 'exit 130' INT TERM HUP

p() { LC_ALL=C DEBUGINFOD_URLS= perf "$@" </dev/null; }                 # perf may ask a server for symbols when that variable is set

# ---- what perf can do here, tried on `true`
stat=no record=no metrics= events= why="perf isn't installed"
if command -v perf >/dev/null 2>&1; then
  if p stat -x, -o "$tmp/t" -e task-clock -- true >/dev/null 2>"$tmp/e" && grep -q '^[0-9]' "$tmp/t"; then
    stat=yes why=
    for g in TopdownL1,TopdownL2 PipelineL1,PipelineL2 TopdownL1 PipelineL1; do
      if p stat -x, -o "$tmp/t" -M $g -- true >/dev/null 2>&1 && grep -qi 'retiring' "$tmp/t" && ! grep -q '<not supported>' "$tmp/t"; then metrics=$g; break; fi
    done
    more=
    [ -z "$metrics" ] && more="stalled-cycles-frontend stalled-cycles-backend cache-misses dTLB-load-misses"
    for e in duration_time task-clock context-switches cpu-migrations page-faults major-faults cycles instructions branch-misses $more; do
      if p stat -x, -o "$tmp/t" -e "$e" -- true >/dev/null 2>&1 && grep -q '^[0-9]' "$tmp/t"; then events="$events${events:+,}$e"; fi
    done
    for e in cycles cycles:u cpu-clock cpu-clock:u; do
      if p record -q -N -F 499 -e $e -o "$tmp/d" -- true >/dev/null 2>&1; then record=$e; break; fi
    done
  else
    why="perf is here but didn't work: $(cat "$tmp/e" "$tmp/t" 2>/dev/null | grep -v '^#' | grep . | head -n 1 | cut -c1-160)"
  fi
fi
rapl() {                                                                # name, count and size of every energy counter that may be read
  for z in "$S"/class/powercap/*:[0-9]*; do
    case ${z##*/} in *mmio*) continue ;; esac
    [ -r "$z/name" ] && [ -r "$z/energy_uj" ] && v=$(cat "$z/energy_uj" 2>/dev/null) && [ -n "$v" ] || continue
    echo "${z##*/} $(cat "$z/name") $v $(cat "$z/max_energy_range_uj" 2>/dev/null || echo 0)"
  done
}
rapl >"$tmp/e0"
if [ -s "$tmp/e0" ]; then energy=yes; elif ls "$S"/class/powercap/*:[0-9]*/energy_uj >/dev/null 2>&1; then energy=refused; else energy=none; fi
paranoid=$(cat "$P/sys/kernel/perf_event_paranoid" 2>/dev/null)
if [ $check = yes ]; then
  echo "Processor: $(uname -m). Time, waits and page faults: yes, from /proc."
  if [ $stat = yes ]; then echo "Counters: ${events:-none}. Top-down: ${metrics:-not offered here}. Hot functions: $([ "$record" = no ] && echo no || echo "yes, by $record")."
  else echo "Counters and hot functions: no, $why."; fi
  echo "Energy counters: $energy. kernel.perf_event_paranoid: ${paranoid:-not known}."
  exit 0
fi
name=${1##*/}
[ -n "$out" ] || out=$name.linuxlog
if [ -e "$out" ] && [ "$(head -n 1 "$out" 2>/dev/null)" != "linuxlog 1" ]; then echo "$out exists and isn't a recording, so it stays. Choose another name with -o." >&2; exit 1; fi
command -v "$1" >/dev/null 2>&1 || { echo "There is no program $1 here." >&2; exit 127; }
: >"$out" || exit 1

# ---- the run
throttle() { awk '$1 == "nr_throttled" || $1 == "throttled_usec" {printf "%s ", $2}' "$S/fs/cgroup/cpu.stat" 2>/dev/null; }
held=$(throttle) load=$(cut -d' ' -f1 "$P/loadavg" 2>/dev/null)
nap=0.05 weight=1
sleep 0.05 2>/dev/null || { nap=1; weight=20; }
watch() {                                                               # what every thread of the program is doing, about 20 times a second
  tick=0
  while [ ! -s "$tmp/inner" ]; do [ -e "$tmp/done" ] && return; sleep $nap; done
  read -r root <"$tmp/inner"
  while [ ! -e "$tmp/done" ]; do
    tick=$((tick + 1)) seen=0 todo=
    for c in "$P/$root"/task/*/children; do k=; read -r k <"$c"; todo="$todo $k"; done
    while [ -n "${todo# }" ] && [ $seen -lt 256 ]; do
      next=
      for pid in $todo; do
        for t in "$P/$pid"/task/*; do
          line= w=0 a=0 b=0 k=
          read -r line <"$t/stat" || continue
          read -r w <"$t/wchan"
          read -r a b _ <"$t/schedstat"
          read -r k <"$t/children"
          next="$next $k" seen=$((seen + 1))
          rest=${line##*) } comm=${line#*(}
          printf '%s\n' "$tick $weight ${t##*/} ${rest%% *} ${w:-0} ${a:-0} ${b:-0} ${comm%)*}"
        done
      done
      todo=${next# }
      case $todo in *[0-9]*) ;; *) todo= ;; esac
    done
    [ $tick -eq 6000 ] && [ $nap = 0.05 ] && nap=0.5 weight=10          # after five minutes, less often
    sleep $nap
  done
}
watch >"$tmp/watch" 2>/dev/null &
watcher=$!
# the small shell in between reads what the system counted for the program alone, without perf's own work
inner='echo $$ >"$0/inner"; root=$1 keep=$2; umask "$3"; shift 3; if [ "$keep" = unset ]; then unset LC_ALL; else LC_ALL=$keep; export LC_ALL; fi
read -r a _ <"$root/uptime"; "$@"; code=$?; read -r b _ <"$root/uptime"; read -r s <"$root/$$/stat"
echo "$code $a $b ${s##*) }" >"$0/ended"; exit $code'
set -- sh -c "$inner" "$tmp" "$P" "$LC_ALL_WAS" "$umask_was" "$@"
if [ $stat = yes ]; then
  set -- perf stat -x, -o "$tmp/stat" ${events:+-e "$events"} ${metrics:+-M "$metrics"} -- "$@"
  # on the outside, so that the counters leave out what perf record does when the program has ended. -N: no copies of your programs in ~/.debug
  [ "$record" != no ] && set -- perf record -q -N -F 499 -e "$record" -o "$tmp/data" -- "$@"
  LC_ALL=C "$@"
else
  "$@"
fi
code=$?
: >"$tmp/done"
wait $watcher 2>/dev/null
rapl >"$tmp/e1"

# ---- the file
{
  echo "linuxlog 1"
  echo "arch $(uname -m)"
  awk -F': *' 'BEGIN {n = split("model name|cpu model|cpu|uarch|isa|machine|CPU implementer|CPU part|vendor_id|Model Name", w, "|")}
    {k = $1; gsub(/[ \t]+$/, "", k); for (i = 1; i <= n; i++) if (k == w[i] && !(k in said)) {said[k] = 1; gsub(/ /, "_", k); print "cpu " k " " $2}}' "$P/cpuinfo" 2>/dev/null
  echo "cores $(getconf _NPROCESSORS_ONLN 2>/dev/null || echo 0)"
  echo "kernel $(uname -r)"
  echo "program $name"
  echo "load ${load:-0}"
  echo "paranoid ${paranoid:-unknown}"
  [ $stat = yes ] || echo "no_perf $why"
  [ -s "$tmp/ended" ] && awk -v hz="$(getconf CLK_TCK 2>/dev/null || echo 100)" '{printf "exit %d\nwall %.2f\nuser %.2f\nsystem %.2f\nminor_faults %d\nmajor_faults %d\n", $1, $3 - $2, $17 / hz, $18 / hz, $12, $14}' "$tmp/ended"
  now=$(throttle)
  [ -n "$held" ] && [ -n "$now" ] && echo "container_limit $held$now"
  echo "energy_state $energy"
  [ $energy = yes ] && awk 'NR == FNR {a[$1] = $3; next} $1 in a {print "energy", $1, $2, a[$1], $3, $4}' "$tmp/e0" "$tmp/e1"
  echo "watched"
  awk '
    function shut(  k) {if (tick) {k = busy ? "running" : waits; m[k] += w}; busy = 0; waits = ""; split("", had)}
    $1 != tick {shut(); tick = $1; w = $2}
    {id = $3; s = $4; c = $5; if (!(id in n)) {nm = $0; for (i = 1; i <= 7; i++) sub(/^[^ ]+ /, "", nm); name[id] = nm; order[++many] = id}
     n[id] += $2; if (s == "R") {busy = 1; r[id] += $2} else {if (s == "D") c = "D:" c; if (!(c in had)) {had[c] = 1; waits = waits (waits == "" ? "" : "+") c}}
     a1[id] = $6; b1[id] = $7}
    END {shut(); for (k in m) print "moment", m[k], k; for (i = 1; i <= many; i++) {id = order[i]; printf "thread %d %d %.0f %.0f %s\n", n[id], r[id], a1[id], b1[id], name[id]}}' "$tmp/watch" |
    sort -k1,1 -k4,4nr | awk '$1 != "thread" || ++t <= 64; END {if (t > 64) print "more_threads", t - 64}'
  if [ -s "$tmp/stat" ]; then echo "counts"; grep -v '^#' "$tmp/stat" | grep .; fi
  if [ -s "$tmp/data" ]; then
    echo "functions $record"
    p report -i "$tmp/data" --stdio -q --percent-limit 0.3 -t '|' -F overhead,comm,dso,sym 2>/dev/null | grep '|' | grep -v '|perf|' | sed 's/^\([^|]*|[^|]*|\)[^|]*\//\1/' | head -n 200
    if [ $lines = yes ] && command -v timeout >/dev/null 2>&1; then
      echo "lines"                                                      # can take long for a big program, so it gets a minute
      LC_ALL=C DEBUGINFOD_URLS= timeout 60 perf report -i "$tmp/data" --stdio -q --percent-limit 0.3 -t '|' -F overhead,srcline,sym 2>/dev/null </dev/null | grep '|' | sed 's/^\([^|]*|\)[^|]*\//\1/' | head -n 200
    fi
  fi
  echo "end"
} | LC_ALL=C tr -cd '\11\12\40-\176' >"$out"
echo "Wrote $out. It is plain text: look through it before you share it." >&2
exit $code
