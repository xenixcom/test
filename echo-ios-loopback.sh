#!/usr/bin/env bash
set -euo pipefail
mkdir -p ios-audio-evidence
python3 echo-ios-loopback-probe.py generate
swiftc echo-ios-loopback.swift -o /tmp/echo-ios-loopback
python3 - <<'PY'
import subprocess
with open("ios-audio-evidence/host-capture.log","w") as f:
    try:
        r=subprocess.run(["/tmp/echo-ios-loopback"],stdout=f,stderr=subprocess.STDOUT,timeout=90)
    except subprocess.TimeoutExpired:
        raise SystemExit("host capture timed out; route restoration not confirmed")
    finally:
        f.flush()
        print(open("ios-audio-evidence/host-capture.log").read())
    if r.returncode:raise SystemExit(r.returncode)
PY
afconvert -f WAVE -d LEI16 ios-audio-evidence/null-input.caf ios-audio-evidence/null-input.wav
python3 echo-ios-loopback-probe.py analyze
