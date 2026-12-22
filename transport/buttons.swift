// Prints the MiniToo's buttons as they are pressed, and whether the Mac is playing sound.
// One word per line: play, prev, next, attached, detached, "audio 1", "audio 0", "open 0x0".
// Only listens. desk.py decides which keys macOS should ignore (hidutil). Ends when its input closes.
import CoreAudio
import Foundation
import IOKit.hid

setvbuf(stdout, nil, _IOLBF, 0)
let keys: [UInt32: String] = [0xCD: "play", 0xB6: "prev", 0xB5: "next"]

let manager = IOHIDManagerCreate(kCFAllocatorDefault, IOOptionBits(kIOHIDOptionsTypeNone))
IOHIDManagerSetDeviceMatching(manager, [kIOHIDVendorIDKey: 0x4c4a, kIOHIDProductIDKey: 0x4e55] as CFDictionary)
IOHIDManagerRegisterDeviceMatchingCallback(manager, { _, _, _, _ in print("attached") }, nil)
IOHIDManagerRegisterDeviceRemovalCallback(manager, { _, _, _, _ in print("detached") }, nil)
IOHIDManagerRegisterInputValueCallback(manager, { _, _, _, value in
    let element = IOHIDValueGetElement(value)
    guard IOHIDElementGetUsagePage(element) == 0x0C, IOHIDValueGetIntegerValue(value) == 1,
          let key = keys[IOHIDElementGetUsage(element)] else { return }
    print(key)
}, nil)
IOHIDManagerScheduleWithRunLoop(manager, CFRunLoopGetMain(), CFRunLoopMode.commonModes.rawValue)
print("open 0x" + String(UInt32(bitPattern: IOHIDManagerOpen(manager, IOOptionBits(kIOHIDOptionsTypeNone))), radix: 16))

func playing() -> Bool {
    var address = AudioObjectPropertyAddress(mSelector: kAudioHardwarePropertyDefaultOutputDevice,
                                             mScope: kAudioObjectPropertyScopeGlobal, mElement: 0)
    var device = AudioDeviceID(0), running = UInt32(0), size = UInt32(4)
    guard AudioObjectGetPropertyData(AudioObjectID(kAudioObjectSystemObject), &address, 0, nil, &size, &device) == noErr
    else { return false }
    address.mSelector = kAudioDevicePropertyDeviceIsRunningSomewhere
    return AudioObjectGetPropertyData(device, &address, 0, nil, &size, &running) == noErr && running != 0
}

var heard: Bool?
let timer = Timer(timeInterval: 0.5, repeats: true) { _ in
    let now = playing()
    if now != heard { heard = now; print(now ? "audio 1" : "audio 0") }
}
RunLoop.main.add(timer, forMode: .common)
Thread.detachNewThread { while readLine() != nil {}; exit(0) }
RunLoop.main.run()
