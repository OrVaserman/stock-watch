#!/bin/sh
# Keeps scanning inside one workflow run, because GitHub's own schedule often skips runs for hours.
# Every 5 minutes on trading days (Mon-Fri, 09:00-23:59 Israel time, covering Tel Aviv and New York),
# every 15 minutes otherwise. After LOOP_MINUTES the run asks GitHub to start the next one, so the
# chain continues; the hourly schedule in scan.yml restarts it if a run ever dies.
set -u
LOOP_MINUTES=${LOOP_MINUTES:-330}
# a scan takes one minute, and ten at the very most when every source drags (net.py). One that hangs is ended after 25, and
# the next round starts anew
SCAN_CMD=${SCAN_CMD:-"timeout -k 20 1500 python -u scanner/scan.py"}
PUBLISH_CMD=${PUBLISH_CMD:-"sh scanner/pages.sh publish"}
DISPATCH_CMD=${DISPATCH_CMD:-"gh api -X POST repos/${GITHUB_REPOSITORY:-x/y}/actions/workflows/scan.yml/dispatches -f ref=main"}

start=$(date +%s)
end=$(( start + LOOP_MINUTES * 60 ))
n=0
while :; do
  n=$((n + 1))
  echo "=== scan $n at $(TZ=Asia/Jerusalem date '+%a %H:%M') Israel time"
  $SCAN_CMD || echo "[warn] scan $n failed; trying again next round"
  $PUBLISH_CMD || echo "[warn] publish $n failed; trying again next round"

  day=$(TZ=Asia/Jerusalem date +%u)    # 1 = Monday ... 7 = Sunday
  hour=$(TZ=Asia/Jerusalem date +%H | sed 's/^0//')
  if [ "$day" -le 5 ] && [ "${hour:-0}" -ge 9 ]; then gap=300; else gap=900; fi
  now=$(date +%s)
  wait=$(( gap - now % gap ))           # line up with :00/:05/:10... (or :00/:15/:30/:45)
  [ "$wait" -lt 45 ] && wait=$(( wait + gap ))
  if [ $(( now + wait )) -ge "$end" ]; then break; fi
  # a key was refused, or the machine's network is slow: hand over to a fresh run after 20 minutes. Only a new run sees fixed
  # secrets, and it gets another machine
  if [ -f /tmp/stock-watch-restart ] && [ $(( now - start )) -ge 1200 ]; then echo "=== $(cat /tmp/stock-watch-restart): handing over to a fresh run"; break; fi
  sleep "$wait"
done

echo "=== $n scans done; starting the next run"
$DISPATCH_CMD && echo "next run requested" || echo "[warn] could not start the next run; the hourly schedule will"
