#!/usr/bin/env bash
# Records each remote button into codes/<name>.txt using the IR receiver.
# Usage: ./record_codes.sh            (records every button, asks before overwriting)
#        ./record_codes.sh mode3 dim  (records only the named buttons)
# Override the receive device with: IR_RX_DEVICE=/dev/lirc1 ./record_codes.sh
set -u
cd "$(dirname "$0")"
mkdir -p codes

detect_rx() {
  for dev in /dev/lirc*; do
    [ -e "$dev" ] || continue
    if ir-ctl -d "$dev" -f 2>&1 | grep -q "can receive raw IR"; then
      echo "$dev"; return
    fi
  done
}

RX="${IR_RX_DEVICE:-$(detect_rx)}"
if [ -z "$RX" ]; then
  echo "No IR receive device found. Check /boot/firmware/config.txt, reboot, and run: ls /dev/lirc*"
  exit 1
fi
echo "Using receiver: $RX"

# Prefer one-shot mode; fall back to a timed capture if this ir-ctl lacks it.
if ir-ctl --help 2>&1 | grep -q -e '--one-shot'; then
  CAPTURE=(timeout 8 ir-ctl -d "$RX" -r -1)
else
  CAPTURE=(timeout 3 stdbuf -oL ir-ctl -d "$RX" -r)
fi

NAMES=(on off dim brighten timer6 timer8 timer6639 timer_clear mode{1..11})
[ "$#" -gt 0 ] && NAMES=("$@")

for name in "${NAMES[@]}"; do
  file="codes/$name.txt"
  if [ -s "$file" ]; then
    read -r -p "$name already recorded. Re-record? [y/N] " yn
    [ "$yn" = "y" ] || continue
  fi
  while true; do
    read -r -p "Press Enter, then TAP the '$name' button once on the remote (aim at the receiver)... "
    rm -f "$file.tmp" "$file.err"
    "${CAPTURE[@]}" > "$file.tmp" 2> "$file.err"
    # Count the numbers, not the lines: one capture is usually a single long line.
    n=$(grep -o '[0-9]\+' "$file.tmp" | wc -l)
    if [ "$n" -ge 6 ]; then
      mv "$file.tmp" "$file"
      rm -f "$file.err"
      echo "  saved $file ($n pulse/space values)"
      break
    fi
    echo "  nothing usable received ($n values). ir-ctl said: $(head -c 200 "$file.err")"
    rm -f "$file.tmp" "$file.err"
    echo "  Try again (tap once, a few inches from the receiver)."
  done
done
echo "Done. Test one with: ir-ctl -d <TX device> --carrier 38000 --send codes/on.txt"
