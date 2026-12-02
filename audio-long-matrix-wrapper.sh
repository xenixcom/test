#!/usr/bin/env bash
set -uo pipefail
mkdir -p audio-evidence
adb logcat -b all -c || true
python3 audio-probe.py
baseline=$?
adb logcat -b all -d -v threadtime > audio-evidence/v24-baseline-logcat.txt
baseline_log=$?
echo "V24_BASELINE_EXIT=$baseline LOGCAT_EXIT=$baseline_log"
if [ "$baseline" -ne 0 ] || [ "$baseline_log" -ne 0 ]; then
  echo V24_BASELINE_FAILED
  exit 1
fi
adb logcat -b all -c || true
python3 audio-long-matrix-probe.py
lifecycle=$?
adb logcat -b all -d -v threadtime > audio-evidence/v24-lifecycle-logcat.txt
lifecycle_log=$?
grep -E 'EchoV24|pcmRead:|TinyalsaSource::' audio-evidence/v24-lifecycle-logcat.txt || true
echo "V24_LIFECYCLE_EXIT=$lifecycle LOGCAT_EXIT=$lifecycle_log"
if [ "$lifecycle_log" -ne 0 ]; then exit 2; fi
exit "$lifecycle"
