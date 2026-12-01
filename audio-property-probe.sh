#!/usr/bin/env bash
set -uo pipefail
mkdir -p audio-evidence || exit 2
expected_multiplier="$1"
expected_latency="$2"
expected_count=4
# ro.* may be rejected at boot; read back before any recording.
{
  adb shell getprop ro.build.fingerprint
  adb shell uname -a
  adb shell getprop | grep -E 'audio|tinyalsa'
  adb shell ps -A | grep -i audio
} 2>&1 | tee audio-evidence/property-diagnostics.txt
valid=1
for pair in "period_count:$expected_count" "period_size_multiplier:$expected_multiplier" "host_latency_ms:$expected_latency"; do
  key="${pair%%:*}"
  expected="${pair#*:}"
  actual=$(adb shell getprop "ro.hardware.audio.tinyalsa.$key" | tr -d '\r')
  printf 'PROPERTY_CHECK %s expected=%s actual=%s\n' "$key" "$expected" "$actual" | tee -a audio-evidence/property-diagnostics.txt
  if [ "$actual" != "$expected" ]; then valid=0; fi
done
if [ "$valid" -ne 1 ]; then
  echo 'PROPERTY_OVERRIDE_INVALID' | tee -a audio-evidence/property-diagnostics.txt
  exit 2
fi
echo 'PROPERTY_READBACK_MATCH' | tee -a audio-evidence/property-diagnostics.txt
adb logcat -b all -c || true
python3 audio-probe.py
probe_rc=$?
adb logcat -b all -d -v threadtime > audio-evidence/audio-record-logcat.txt
log_rc=$?
grep -E 'pcmRead:|TinyalsaSource::|EchoMic' audio-evidence/audio-record-logcat.txt || true
printf 'V13_PROBE_EXIT=%s LOGCAT_EXIT=%s\n' "$probe_rc" "$log_rc"
if [ "$log_rc" -ne 0 ]; then exit 2; fi
exit "$probe_rc"
