#!/bin/sh
# For a real Linux machine: builds slow.c and records each way to be slow, to check this backend where it has never been checked.
#   copy linux_record.sh, slow.c and programs.sh into one empty folder there, then: sh programs.sh
#   and copy the nine .linuxlog files back. It needs a C compiler, takes about a minute, and leaves everything in that folder.
# `crowd` starts four busy threads for each core for two seconds, so don't run it on a machine that others are using.
set -eu
cd "$(dirname "$0")"
${CC:-cc} -O2 -g -pthread slow.c -o slow
for k in chase guess chain add lock crowd nap disk pages; do
  sh linux_record.sh -o "$k.linuxlog" ./slow "$k"
done
echo "On the computer with the explorer, for each file: python3 explorer.py why chase.linuxlog"
