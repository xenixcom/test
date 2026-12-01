#!/usr/bin/env bash
set -euo pipefail
mkdir -p audio-evidence
exec > >(tee audio-evidence/vendor-remount.txt) 2>&1
root() {
  timeout 30 adb root
  timeout 60 adb wait-for-device
  adb shell id | grep 'uid=0(root)'
}
bootwait() {
  timeout 90 adb wait-for-device
  for i in $(seq 1 90); do
    if [ "$(adb shell getprop sys.boot_completed | tr -d '\r')" = 1 ]; then return 0; fi
    sleep 2
  done
  return 1
}
root
adb shell getprop ro.hardware.audio.tinyalsa.period_size_multiplier
adb pull /vendor/build.prop audio-evidence/vendor-build.prop.original
# Only the one known key may change; abort if original differs or is duplicated.
python3 - <<'PY'
from pathlib import Path
import re
p=Path('audio-evidence/vendor-build.prop.original')
s=p.read_bytes()
s,n=re.subn(rb'(?m)^ro\.hardware\.audio\.tinyalsa\.period_size_multiplier=2(\r?)$',rb'ro.hardware.audio.tinyalsa.period_size_multiplier=4\1',s)
if n!=1: raise SystemExit('Unexpected original property; abort')
Path('audio-evidence/vendor-build.prop.modified').write_bytes(s)
PY
adb shell 'ls -lZ /vendor/build.prop; mount | grep vendor'
# Try remount first; no automatic verity changes.
if ! timeout 90 adb remount; then
  echo REMOUNT_FAILED
  exit 2
fi
adb push audio-evidence/vendor-build.prop.modified /data/local/tmp/echo-build.prop
# Overwrite contents in place to preserve file metadata.
if ! adb shell 'cat /data/local/tmp/echo-build.prop > /vendor/build.prop && sync'; then
  echo VENDOR_WRITE_FAILED
  exit 2
fi
adb pull /vendor/build.prop audio-evidence/vendor-build.prop.readback
cmp audio-evidence/vendor-build.prop.modified audio-evidence/vendor-build.prop.readback
echo VENDOR_FILE_READBACK_MATCH
timeout 30 adb reboot
bootwait
root
adb pull /vendor/build.prop audio-evidence/vendor-build.prop.after-reboot
cmp audio-evidence/vendor-build.prop.modified audio-evidence/vendor-build.prop.after-reboot
echo VENDOR_REBOOT_FILE_MATCH
# Existing gate also checks period count and host latency.
bash audio-property-probe.sh 4 80
