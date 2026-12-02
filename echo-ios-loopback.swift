import Foundation
import CoreAudio
import AVFoundation

func check(_ rc: OSStatus) throws {
    if rc != 0 { throw NSError(domain:"CoreAudio",code:Int(rc)) }
}
let system = AudioObjectID(kAudioObjectSystemObject)
func address(_ selector: AudioObjectPropertySelector) -> AudioObjectPropertyAddress {
    AudioObjectPropertyAddress(mSelector:selector,mScope:kAudioObjectPropertyScopeGlobal,mElement:kAudioObjectPropertyElementMain)
}
func devices() throws -> [AudioDeviceID] {
    var a=address(kAudioHardwarePropertyDevices), size:UInt32=0
    try check(AudioObjectGetPropertyDataSize(system,&a,0,nil,&size))
    var ids=[AudioDeviceID](repeating:0,count:Int(size)/MemoryLayout<AudioDeviceID>.size)
    if ids.isEmpty { return [] }
    try check(ids.withUnsafeMutableBytes { AudioObjectGetPropertyData(system,&a,0,nil,&size,$0.baseAddress!) })
    return ids
}
func string(_ id:AudioDeviceID,_ selector:AudioObjectPropertySelector) -> String {
    var a=address(selector), value:CFString?=nil
    var size=UInt32(MemoryLayout<CFString?>.size)
    let rc=withUnsafeMutablePointer(to:&value){ AudioObjectGetPropertyData(id,&a,0,nil,&size,$0) }
    return rc==0 ? (value.map { $0 as String } ?? "") : "OSStatus:\(rc)"
}
func get(_ selector:AudioObjectPropertySelector) throws -> AudioDeviceID {
    var a=address(selector), id:AudioDeviceID=0, size=UInt32(MemoryLayout<AudioDeviceID>.size)
    try check(AudioObjectGetPropertyData(system,&a,0,nil,&size,&id))
    return id
}
func set(_ selector:AudioObjectPropertySelector,_ id:AudioDeviceID) throws {
    var a=address(selector), value=id
    try check(AudioObjectSetPropertyData(system,&a,0,nil,UInt32(MemoryLayout<AudioDeviceID>.size),&value))
    guard try get(selector)==id else { throw NSError(domain:"route mismatch",code:1) }
}
let input=kAudioHardwarePropertyDefaultInputDevice, output=kAudioHardwarePropertyDefaultOutputDevice
let ids=try devices()
for id in ids { print("DEVICE id=\(id) name=\(string(id,kAudioObjectPropertyName)) uid=\(string(id,kAudioDevicePropertyDeviceUID)) manufacturer=\(string(id,kAudioObjectPropertyManufacturer))") }
let oldIn=try get(input), oldOut=try get(output)
let targetName=ProcessInfo.processInfo.environment["ECHO_LOOPBACK_DEVICE"] ?? "Null Audio Device"
guard let null=ids.first(where:{string($0,kAudioObjectPropertyName)==targetName}) else { fatalError("requested loopback device missing: \(targetName)") }
func experiment() throws {
    defer {
        do {try set(input,oldIn)} catch {print("RESTORE_INPUT_ERROR \(error)")}
        do {try set(output,oldOut)} catch {print("RESTORE_OUTPUT_ERROR \(error)")}
        print("ROUTE_RESTORE_ATTEMPTED")
    }
    try set(input,null);try set(output,null)
    print("ROUTE input=\(try get(input)) output=\(try get(output))")
    let engine=AVAudioEngine()
    let node=engine.inputNode
    let fmt=node.outputFormat(forBus:0)
    print("INPUT_FORMAT \(fmt)")
    guard fmt.sampleRate>0 && fmt.channelCount>0 else { throw NSError(domain:"invalid input format",code:2) }
    let path=URL(fileURLWithPath:"ios-audio-evidence/null-input.caf")
    let file=try AVAudioFile(forWriting:path,settings:fmt.settings,commonFormat:fmt.commonFormat,interleaved:fmt.isInterleaved)
    let lock=NSLock()
    var writeError:Error?=nil
    node.installTap(onBus:0,bufferSize:1024,format:fmt){ buffer,_ in
        lock.lock(); defer {lock.unlock()}
        do {try file.write(from:buffer)} catch {writeError=error}
    }
    var tapInstalled=true
    defer { engine.stop();if tapInstalled {node.removeTap(onBus:0)} }
    try engine.start()
    Thread.sleep(forTimeInterval:0.5)
    let p=Process()
    p.executableURL=URL(fileURLWithPath:"/usr/bin/afplay")
    p.arguments=["ios-audio-evidence/reference.wav"]
    try p.run()
    p.waitUntilExit()
    Thread.sleep(forTimeInterval:0.5)
    engine.stop();node.removeTap(onBus:0);tapInstalled=false
    lock.lock();let error=writeError;let frames=file.length;lock.unlock()
    if let e=error {throw e}
    guard p.terminationStatus==0 else {throw NSError(domain:"afplay",code:Int(p.terminationStatus))}
    print("CAPTURE_FRAMES \(frames)")
    guard frames>0 else {throw NSError(domain:"empty capture",code:3)}
}
try experiment()
guard try get(input)==oldIn, try get(output)==oldOut else {fatalError("route restoration failed")}
print("HOST_CAPTURE_COMPLETE")
