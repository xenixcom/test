#!/usr/bin/env bash
set -uo pipefail
mkdir -p audio-evidence
adb logcat -b all -c || true
python3 audio-live-probe.py
rc=$?
adb logcat -b all -d -v threadtime > audio-evidence/live-logcat.txt
logrc=$?
grep -E 'pcmRead:|TinyalsaSource::|EchoMic|xrun|virtio_snd' audio-evidence/live-logcat.txt || true
python3 - <<'PY'
from pathlib import Path
import json,re
root=Path('audio-evidence')
summary=[]
for path in sorted(root.glob('live-*.jsonl')):
    rows=[json.loads(l) for l in path.read_text().splitlines()]
    available=[]
    for row in rows:
        data=row['pcm'].get('stdout','')
        files=re.split(r'(?m)^FILE ',data)[1:]
        for f in files:
            name,_,body=f.partition('\n')
            text,_,rc=body.rpartition('FILE_RC=')
            if rc.strip()=='0' and text.strip() not in ('','closed'):
                available.append(dict(index=row['index'],path=name,content=text.strip()))
    item=dict(file=path.name,samples=len(rows),available_count=len(available),available=available[:20])
    summary.append(item)
    print('V19_LIVE_SUMMARY',json.dumps(item),flush=True)
(root/'live-summary.json').write_text(json.dumps(summary,indent=2))
PY
summaryrc=$?
echo "V19_PROBE_EXIT=$rc LOGCAT_EXIT=$logrc SUMMARY_EXIT=$summaryrc"
if [ "$logrc" != 0 ] || [ "$summaryrc" != 0 ]; then exit 2; fi
exit "$rc"
