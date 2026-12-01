#!/usr/bin/env bash
set -uo pipefail
mkdir -p audio-evidence || exit 2
expected_multiplier="$1"
expected_latency="$2"
expected_count="${3:-4}"
# ro.* may be rejected at boot; read back before any recording.
{
  adb shell getprop ro.build.fingerprint
  adb shell uname -a
  adb shell getprop | grep -E 'audio|tinyalsa'
  adb shell ps -A | grep -i audio
} 2>&1 | tee audio-evidence/property-diagnostics.txt
echo 'PRE_ROOT_PROPERTIES' | tee -a audio-evidence/property-diagnostics.txt
adb shell id | tee -a audio-evidence/property-diagnostics.txt
for key in period_count period_size_multiplier host_latency_ms; do
  actual=$(adb shell getprop "ro.hardware.audio.tinyalsa.$key" | tr -d '\r')
  printf 'PRE_ROOT %s actual=%s\n' "$key" "$actual" | tee -a audio-evidence/property-diagnostics.txt
done
timeout 30 adb root 2>&1 | tee -a audio-evidence/property-diagnostics.txt
root_rc=${PIPESTATUS[0]}
timeout 60 adb wait-for-device || exit 2
identity=$(adb shell id)
echo "$identity" | tee -a audio-evidence/property-diagnostics.txt
if [ "$root_rc" -ne 0 ] || [[ "$identity" != *"uid=0(root)"* ]]; then
  echo ROOT_UNAVAILABLE | tee -a audio-evidence/property-diagnostics.txt
  exit 2
fi
echo 'POST_ROOT_PROPERTIES' | tee -a audio-evidence/property-diagnostics.txt
adb shell getprop | grep -E 'audio|tinyalsa' | tee -a audio-evidence/property-diagnostics.txt
adb shell 'for f in /vendor/build.prop /vendor/default.prop /odm/etc/build.prop /system/build.prop /product/etc/build.prop; do if [ -f "$f" ]; then echo "$f"; grep -n tinyalsa "$f"; fi; done' | tee -a audio-evidence/property-diagnostics.txt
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
printf 'V17_PROBE_EXIT=%s LOGCAT_EXIT=%s\n' "$probe_rc" "$log_rc"
if [ "$log_rc" -ne 0 ]; then exit 2; fi
exit "$probe_rc"
