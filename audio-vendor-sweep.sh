#!/usr/bin/env bash
set -euo pipefail
mkdir -p audio-evidence
root() {
  timeout 30 adb root
  timeout 60 adb wait-for-device
  adb shell id | grep 'uid=0(root)'
}
reboot_checked() {
  local old new
  old=$(adb shell cat /proc/sys/kernel/random/boot_id | tr -d '\r')
  test -n "$old"
  timeout 30 adb reboot
  timeout 90 adb wait-for-device
  for i in $(seq 1 90); do
    new=$(timeout 10 adb shell cat /proc/sys/kernel/random/boot_id 2>/dev/null | tr -d '\r' || true)
    if [ -n "$new" ] && [ "$old" != "$new" ] && [ "$(timeout 10 adb shell getprop sys.boot_completed 2>/dev/null | tr -d '\r' || true)" = 1 ]; then
      root
      echo "REBOOT_CONFIRMED $old -> $new"
      return 0
    fi
    sleep 2
  done
  echo REBOOT_NOT_CONFIRMED
  return 2
}
remount_rw() {
  timeout 90 adb remount
  adb shell 'mount | grep vendor'
  adb shell 'awk '\''$2=="/vendor" && $4 ~ /(^|,)rw(,|$)/ {ok=1} END {exit !ok}'\'' /proc/mounts'
}
root
adb pull /vendor/build.prop audio-evidence/vendor-build.prop.original
timeout 90 adb remount
reboot_checked
remount_rw
adb pull /vendor/build.prop audio-evidence/vendor-build.prop.initial
cmp audio-evidence/vendor-build.prop.original audio-evidence/vendor-build.prop.initial
# Each case derives from original bytes, never from previous case.
cp audio-evidence/vendor-build.prop.original /tmp/echo-v17-original.prop
mkdir -p v17-results
printf 'label,count,multiplier,latency,probe_exit\n' > v17-results/summary.csv
failed=0
for spec in 'baseline 4 2 80' 'B 4 8 80' 'C 4 2 160' 'D 4 2 0' 'E 2 2 80'; do
  read -r label count multiplier latency <<< "$spec"
  echo "V17_CASE_BEGIN $label $count $multiplier $latency"
  mkdir -p "v17-results/$label"
  # Keep per-case files even if probe exits nonzero.
  cp /tmp/echo-v17-original.prop audio-evidence/vendor-build.prop.original
  python3 - "$count" "$multiplier" "$latency" <<'PY'
from pathlib import Path
import re,sys
s=Path('/tmp/echo-v17-original.prop').read_bytes()
for key,old,new in zip(['period_count','period_size_multiplier','host_latency_ms'],['4','2','80'],sys.argv[1:]):
    pattern=rb'(?m)^ro\.hardware\.audio\.tinyalsa\.'+key.encode()+rb'='+old.encode()+rb'(\r?)$'
    replacement=b'ro.hardware.audio.tinyalsa.'+key.encode()+b'='+new.encode()
    s,n=re.subn(pattern,lambda m: replacement+m.group(1),s)
    if n!=1:raise SystemExit('Unexpected original '+key)
Path('audio-evidence/vendor-build.prop.modified').write_bytes(s)
PY
  remount_rw
  adb push audio-evidence/vendor-build.prop.modified /data/local/tmp/echo-build.prop
  adb shell 'cat /data/local/tmp/echo-build.prop > /vendor/build.prop && sync'
  adb pull /vendor/build.prop audio-evidence/vendor-build.prop.readback
  cmp audio-evidence/vendor-build.prop.modified audio-evidence/vendor-build.prop.readback
  reboot_checked
  adb pull /vendor/build.prop audio-evidence/vendor-build.prop.after-reboot
  cmp audio-evidence/vendor-build.prop.modified audio-evidence/vendor-build.prop.after-reboot
  rc=0
  bash audio-property-probe.sh "$multiplier" "$latency" "$count" 2>&1 | tee "v17-results/$label/probe.log" || rc=${PIPESTATUS[0]}
  printf '%s,%s,%s,%s,%s\n' "$label" "$count" "$multiplier" "$latency" "$rc" >> v17-results/summary.csv
  echo "V17_CASE_END $label rc=$rc"
  cp -a audio-evidence/. "v17-results/$label/"
  rm -rf audio-evidence
  mkdir audio-evidence
  if [ "$rc" -ne 0 ]; then failed=1; fi
done
# Restore original in the disposable emulator; no host image is edited.
remount_rw
adb push /tmp/echo-v17-original.prop /data/local/tmp/echo-build.prop
adb shell 'cat /data/local/tmp/echo-build.prop > /vendor/build.prop && sync'
adb pull /vendor/build.prop v17-results/vendor-build.prop.restored
cmp /tmp/echo-v17-original.prop v17-results/vendor-build.prop.restored
echo V17_ORIGINAL_FILE_RESTORED
cat v17-results/summary.csv
echo V17_SWEEP_COMPLETE
exit "$failed"
