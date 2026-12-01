#!/usr/bin/env bash
set -uo pipefail
mkdir -p audio-evidence || exit 1
diagnose() {
  local rc=0
  printf '\n=== %s ===\n' "$*"
  timeout 25 "$@" || rc=$?
  printf 'DIAG_EXIT=%s\n' "$rc"
}
{
  sdk="${ANDROID_SDK_ROOT:-${ANDROID_HOME:-/usr/local/lib/android/sdk}}"
  diagnose "$sdk/emulator/emulator" -version
  diagnose adb shell getprop ro.build.fingerprint
  diagnose adb shell getprop ro.vendor.build.fingerprint
  diagnose adb shell getprop ro.build.version.sdk
  diagnose adb shell uname -a
  diagnose adb shell lshal
  diagnose adb shell service list
  diagnose adb shell 'ls -l /vendor/bin/hw/*audio* /vendor/lib*/hw/*audio* /vendor/etc/vintf/manifest*'
  diagnose adb shell 'cat /vendor/etc/vintf/manifest.xml; for f in /vendor/etc/vintf/manifest/*.xml; do echo "$f"; cat "$f"; done'
  diagnose adb shell cat /proc/asound/cards
  diagnose adb shell cat /proc/asound/pcm
  diagnose adb shell cat /proc/modules
  diagnose adb shell ls -l /sys/bus/virtio/devices
  diagnose adb shell ls -l /sys/class/sound
  diagnose adb shell dumpsys media.audio_flinger
  diagnose adb shell dumpsys media.audio_policy
  diagnose adb shell 'ls -l /vendor/etc/audio*; ps -A | grep -i audio'
  diagnose adb shell 'cat /vendor/etc/audio_policy_configuration.xml'
  diagnose pactl list short sources
  diagnose pactl list short sinks
  echo 'DIAGNOSTIC_COLLECTION_COMPLETE'
} 2>&1 | tee audio-evidence/platform-diagnostics.txt
diag_rc=$?
adb logcat -b all -c || true
python3 audio-probe.py
probe_rc=$?
python3 audio-alsa-probe.py
alsa_rc=$?
printf 'DIRECT_ALSA_EXIT=%s\n' "$alsa_rc"
printf 'DIAGNOSTIC_PIPELINE_EXIT=%s PROBE_EXIT=%s\n' "$diag_rc" "$probe_rc"
if ! grep -q '^DIAGNOSTIC_COLLECTION_COMPLETE$' audio-evidence/platform-diagnostics.txt; then exit 2; fi
if [ "$diag_rc" -ne 0 ]; then exit 2; fi
if [ "$alsa_rc" -ne 0 ]; then exit 2; fi
exit "$probe_rc"
