#!/bin/bash
set -euo pipefail
mkdir -p ios-audio-evidence
exec > >(tee ios-audio-evidence/inventory.log) 2>&1
echo '=== Runner ==='
sw_vers
uname -m
xcodebuild -version
xcrun simctl list -j devices available > ios-audio-evidence/devices.json
xcrun simctl list -j runtimes > ios-audio-evidence/runtimes.json
system_profiler SPAudioDataType -json > ios-audio-evidence/host-audio.json
cat ios-audio-evidence/host-audio.json
ls -la /Library/Audio/Plug-Ins/HAL /System/Library/Audio/Plug-Ins/HAL || true
echo '=== Simulator selection ==='
udid="$(python3 -c 'import json; d=json.load(open("ios-audio-evidence/devices.json"))["devices"]; print(next((x["udid"] for k in sorted(d,reverse=True) if "iOS" in k for x in d[k] if x.get("isAvailable") and x["name"].startswith("iPhone")),""))')"
test -n "$udid"
echo "SIMULATOR_UDID=$udid"
trap 'xcrun simctl shutdown "$udid" || true' EXIT
xcrun simctl boot "$udid"
xcrun simctl bootstatus "$udid" -b
xcrun simctl help privacy > ios-audio-evidence/privacy-help.txt 2>&1 || true
xcrun simctl spawn "$udid" launchctl list > ios-audio-evidence/sim-services.txt || true
xcrun simctl list devices
echo '=== CoreAudio actual host device enumeration ==='
cat > /tmp/echo-audio-inventory.swift <<'SWIFT'
import Foundation
import CoreAudio
func devices() throws -> [AudioDeviceID] {
    var a = AudioObjectPropertyAddress(mSelector:kAudioHardwarePropertyDevices,mScope:kAudioObjectPropertyScopeGlobal,mElement:kAudioObjectPropertyElementMain)
    var size: UInt32 = 0
    var rc = AudioObjectGetPropertyDataSize(AudioObjectID(kAudioObjectSystemObject), &a, 0, nil, &size)
    guard rc == 0 else { throw NSError(domain:"CoreAudio",code:Int(rc)) }
    var ids = [AudioDeviceID](repeating:0,count:Int(size)/MemoryLayout<AudioDeviceID>.size)
    rc = ids.withUnsafeMutableBytes { AudioObjectGetPropertyData(AudioObjectID(kAudioObjectSystemObject), &a, 0, nil, &size, $0.baseAddress!) }
    guard rc == 0 else { throw NSError(domain:"CoreAudio",code:Int(rc)) }
    return ids
}
func streamCount(_ id:AudioDeviceID,_ scope:AudioObjectPropertyScope) -> Int {
    var a = AudioObjectPropertyAddress(mSelector:kAudioDevicePropertyStreams,mScope:scope,mElement:kAudioObjectPropertyElementMain)
    var size:UInt32 = 0
    let rc = AudioObjectGetPropertyDataSize(id,&a,0,nil,&size)
    return rc == 0 ? Int(size)/MemoryLayout<AudioStreamID>.size : -1
}
for id in try devices() {
    print("DEVICE id=\(id) inputStreams=\(streamCount(id,kAudioDevicePropertyScopeInput)) outputStreams=\(streamCount(id,kAudioDevicePropertyScopeOutput))")
}
SWIFT
swift /tmp/echo-audio-inventory.swift | tee ios-audio-evidence/coreaudio-devices.txt
echo IOS_INVENTORY_COMPLETE
echo 'Inventory only: no claim of virtual input or recording success.'
