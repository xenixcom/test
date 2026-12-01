#!/usr/bin/env bash
set -euo pipefail
mkdir -p audio-evidence
root() {
  local expected="${1:-}" attempt state identity actual ready
  for attempt in $(seq 1 12); do
    echo "V18_1_ROOT_ATTEMPT $attempt"
    state=$(timeout 5 adb get-state 2>&1 || true)
    if [ "$state" = device ]; then
      identity=$(timeout 5 adb shell id 2>&1 || true)
      if [[ "$identity" != *"uid=0(root)"* ]]; then
        timeout 10 adb root || true
        timeout 10 adb wait-for-device || true
      fi
      sleep 2
      identity=$(timeout 5 adb shell id 2>&1 || true)
      actual=$(timeout 5 adb shell cat /proc/sys/kernel/random/boot_id 2>/dev/null | tr -d '\r' || true)
      ready=$(timeout 5 adb shell getprop sys.boot_completed 2>/dev/null | tr -d '\r' || true)
      if [[ "$identity" == *"uid=0(root)"* ]] && [ -n "$actual" ] && [ "$ready" = 1 ] && { [ -z "$expected" ] || [ "$expected" = "$actual" ]; }; then
        sleep 2
        if [ "$(timeout 5 adb get-state 2>/dev/null || true)" = device ] && [ "$(timeout 5 adb shell cat /proc/sys/kernel/random/boot_id 2>/dev/null | tr -d '\r' || true)" = "$actual" ] && [[ "$(timeout 5 adb shell id 2>/dev/null || true)" == *"uid=0(root)"* ]]; then
          echo "V18_1_ROOT_STABLE attempt=$attempt boot=$actual"
          return 0
        fi
      fi
    fi
    echo "V18_1_ROOT_RETRY attempt=$attempt state=$state"
    sleep 3
  done
  echo V18_1_ROOT_STABILITY_FAILED
  return 2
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
      root "$new"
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
cp audio-evidence/vendor-build.prop.original /tmp/echo-v18-original.prop
mkdir -p v18-results
printf 'label,count,multiplier,latency,probe_exit\n' > v18-results/summary.csv
for spec in 'A1 4 2 80' 'B1 4 8 80' 'A2 4 2 80' 'B2 4 8 80'; do
  read -r label count multiplier latency <<< "$spec"
  echo "V18_CASE_BEGIN $label $count $multiplier $latency"
  mkdir -p "v18-results/$label"
  # Keep per-case files even if probe exits nonzero.
  cp /tmp/echo-v18-original.prop audio-evidence/vendor-build.prop.original
  python3 - "$count" "$multiplier" "$latency" <<'PY'
from pathlib import Path
import re,sys
s=Path('/tmp/echo-v18-original.prop').read_bytes()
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
  set +e
  bash audio-property-probe.sh "$multiplier" "$latency" "$count" 2>&1 | tee "v18-results/$label/probe.log"
  codes=("${PIPESTATUS[@]}")
  set -e
  rc="${codes[0]}"
  if [ "${codes[1]}" -ne 0 ]; then echo V18_EVIDENCE_WRITE_FAILED; exit 2; fi
  printf '%s,%s,%s,%s,%s\n' "$label" "$count" "$multiplier" "$latency" "$rc" >> v18-results/summary.csv
  echo "V18_CASE_END $label rc=$rc"
  cp -a audio-evidence/. "v18-results/$label/"
  rm -rf audio-evidence
  mkdir audio-evidence
done
# Restore original in the disposable emulator; no host image is edited.
remount_rw
adb push /tmp/echo-v18-original.prop /data/local/tmp/echo-build.prop
adb shell 'cat /data/local/tmp/echo-build.prop > /vendor/build.prop && sync'
adb pull /vendor/build.prop v18-results/vendor-build.prop.restored
cmp /tmp/echo-v18-original.prop v18-results/vendor-build.prop.restored
echo V18_ORIGINAL_FILE_RESTORED
cat v18-results/summary.csv
echo V18_SWEEP_COMPLETE
# A measured negative control is distinct from a broken probe.
python3 - <<'PY'
import csv,json
from pathlib import Path
root=Path('v18-results')
expected=[('A1',2,1),('B1',8,0),('A2',2,1),('B2',8,0)]
rows=list(csv.DictReader((root/'summary.csv').open()))
assert len(rows)==len(expected), 'Incomplete sweep'
verdict=[]
for row,(label,multiplier,expected_rc) in zip(rows,expected):
    try:
        assert (row['label'],int(row['count']),int(row['multiplier']),int(row['latency']))==(label,4,multiplier,80)
        log=(root/label/'probe.log').read_text()
        assert 'PROPERTY_READBACK_MATCH' in log
        assert f"V17_PROBE_EXIT={row['probe_exit']} LOGCAT_EXIT=0" in log
        guest=json.loads((root/label/'report.json').read_text())
        host=json.loads((root/label/'host-report.json').read_text())
        for report in (host,guest):
            assert [r['frequency'] for r in report]==[0,733,1237]
            assert all(r['samples']==288000 for r in report)
            assert report[0]['rms']<100
        def detected(r,target,other,silence):
            a=r['amplitude']
            return a[target]>100 and a[target]>5*max(a[other],a['220'],a['440'],silence['amplitude'][target],1)
        assert all(detected(r,t,o,host[0]) for r,t,o in [(host[1],'733','1237'),(host[2],'1237','733')]),'Host control invalid'
        observed=[detected(r,t,o,guest[0]) for r,t,o in [(guest[1],'733','1237'),(guest[2],'1237','733')]]
        match=int(row['probe_exit'])==expected_rc and (all(observed) if multiplier==8 else all(r['rms']==0 for r in guest[1:]))
        verdict.append(dict(label=label,multiplier=multiplier,guest_rms=[r['rms'] for r in guest],tones_detected=observed,probe_exit=int(row['probe_exit']),expected_pattern=match))
    except Exception as e:
        verdict.append(dict(label=label,expected_pattern=False,evidence_error=repr(e)))
(root/'repeatability-verdict.json').write_text(json.dumps(verdict,indent=2))
print('V18_REPEATABILITY_VERDICT',json.dumps(verdict),flush=True)
if not all(r['expected_pattern'] for r in verdict):
    raise SystemExit('V18_PATTERN_NOT_CONFIRMED')
print('V18_ABAB_PATTERN_CONFIRMED')
PY
