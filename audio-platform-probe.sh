#!/usr/bin/env bash
set -eu
mkdir -p audio-evidence
{
  echo '=== Emulator ==='
  emulator -version
  echo '=== System image ==='
  adb shell getprop ro.build.fingerprint
  adb shell getprop ro.vendor.build.fingerprint
  adb shell getprop ro.build.version.sdk
  adb shell uname -a
  echo '=== HAL services ==='
  adb shell lshal || true
  adb shell service list || true
  adb shell 'ls -l /vendor/bin/hw/*audio* /vendor/lib*/hw/*audio* /vendor/etc/vintf/manifest*' || true
  adb shell 'cat /vendor/etc/vintf/manifest.xml; cat /proc/asound/cards; cat /proc/asound/pcm; cat /proc/modules' || true
  adb shell 'ls -l /sys/bus/virtio/devices; ls -l /sys/class/sound' || true
  adb shell dumpsys media.audio_flinger || true
  adb shell dumpsys media.audio_policy || true
  pactl list short sources
  pactl list short sinks
} 2>&1 | tee audio-evidence/platform-diagnostics.txt
python3 audio-probe.py
