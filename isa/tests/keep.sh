#!/bin/sh
# keep.sh PROFILE: ends the browser that runs on this profile folder when the test that started both is gone, however it ended.
# The test holds our stdin open; the kernel closes it even when the test is killed. A browser left behind keeps ~100 MB, and on a
# Mac a click on Chrome's icon goes to it instead of opening a window. Only a program with exactly this profile is ended.
cat >/dev/null
only="--user-data-dir=$(printf %s "$1" | sed 's/[][\.*+?^${}()|]/\\&/g')( |\$)"
pkill -TERM -f -- "$only"
for _ in 1 2 3 4 5 6; do pgrep -f -- "$only" >/dev/null || exit 0; sleep 0.5; done
pkill -KILL -f -- "$only"
exit 0
