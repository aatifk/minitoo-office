"""Keep the Mac's selected CoreAudio devices across a MiniToo Bluetooth reconnect."""
import ctypes as C
import sys
import time


ROLES = {"input": "dIn ", "output": "dOut", "system": "sOut"}
SYSTEM = 1
UTF8 = 0x08000100


def tag(text):
    return int.from_bytes(text.encode("ascii"), "big")


class Address(C.Structure):
    _fields_ = [(field, C.c_uint32) for field in ("selector", "scope", "element")]

    def __init__(self, selector):
        super().__init__(tag(selector), tag("glob"), 0)


class CoreAudio:
    def __init__(self):
        self.hal = C.CDLL("/System/Library/Frameworks/CoreAudio.framework/CoreAudio")
        self.cf = C.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        fields = [C.c_uint32, C.POINTER(Address), C.c_uint32, C.c_void_p]
        self.hal.AudioObjectGetPropertyData.argtypes = fields + [C.POINTER(C.c_uint32), C.c_void_p]
        self.hal.AudioObjectSetPropertyData.argtypes = fields + [C.c_uint32, C.c_void_p]
        self.cf.CFStringCreateWithCString.argtypes = [C.c_void_p, C.c_char_p, C.c_uint32]
        self.cf.CFStringCreateWithCString.restype = C.c_void_p
        self.cf.CFStringGetCString.argtypes = [C.c_void_p, C.c_void_p, C.c_long, C.c_uint32]
        self.cf.CFStringGetCString.restype = C.c_bool
        self.cf.CFRelease.argtypes = [C.c_void_p]
        self.cf.CFRelease.restype = None

    def get(self, identifier, selector, storage=C.c_uint32, qualifier=None):
        result = storage()
        length = C.c_uint32(C.sizeof(result))
        status = self.hal.AudioObjectGetPropertyData(
            identifier, C.byref(Address(selector)), C.sizeof(qualifier) if qualifier else 0,
            C.byref(qualifier) if qualifier else None, C.byref(length), C.byref(result))
        if status:
            raise OSError(f"CoreAudio {selector.strip()} read returned {status}")
        return result.value

    def uid(self, device):
        ref = self.get(device, "uid ", C.c_void_p)
        if not ref:
            raise OSError("CoreAudio returned an empty device UID")
        try:
            buffer = C.create_string_buffer(4096)
            if not self.cf.CFStringGetCString(ref, buffer, len(buffer), UTF8):
                raise OSError("Unable to read CoreAudio device UID")
            return buffer.value.decode("utf-8")
        finally:
            self.cf.CFRelease(ref)

    def resolve(self, uid):
        ref = self.cf.CFStringCreateWithCString(None, uid.encode("utf-8"), UTF8)
        if not ref:
            raise OSError("Unable to look up CoreAudio device UID")
        try:
            return self.get(SYSTEM, "uidd", qualifier=C.c_void_p(ref))
        finally:
            self.cf.CFRelease(ref)

    def select(self, role, device):
        value = C.c_uint32(device)
        status = self.hal.AudioObjectSetPropertyData(
            SYSTEM, C.byref(Address(role)), 0, None, C.sizeof(value), C.byref(value))
        if status:
            raise OSError(f"CoreAudio {role.strip()} restore returned {status}")


def snapshot(audio):
    defaults = {}
    for name, role in ROLES.items():
        try:
            device = audio.get(SYSTEM, role)
            if device:
                defaults[role] = audio.uid(device)
        except OSError as error:
            print(f"Could not read the Mac's {name} route: {error}", file=sys.stderr)
    return defaults


def restore_after_reconnect(audio, originals, mac):
    # These are the MiniToo's actual CoreAudio Bluetooth UIDs on this Mac.
    address = mac.replace(":", "-").upper()
    expected = {role: f"{address}:{'input' if name == 'input' else 'output'}"
                for name, role in ROLES.items()}
    pending = dict(originals)
    last_error = {}
    deadline = time.monotonic() + 2.5
    while pending:
        for role, original in list(pending.items()):
            try:
                device = audio.get(SYSTEM, role)
                if not device:
                    continue
                current = audio.uid(device)
                if current == original:
                    last_error.pop(role, None)
                    continue
                if current.upper() != expected[role].upper():
                    # Somebody chose a different route during connection.
                    del pending[role]
                    last_error.pop(role, None)
                    continue
                if audio.get(device, "tran") != tag("blue"):
                    del pending[role]
                    continue
                previous = audio.resolve(original)
                if previous and audio.get(previous, "livn") and audio.get(SYSTEM, role) == device:
                    audio.select(role, previous)
                    last_error.pop(role, None)
            except OSError as error:
                last_error[role] = error
        remaining = deadline - time.monotonic()
        if not pending or remaining <= 0:
            break
        time.sleep(min(0.2, remaining))
    for role, error in last_error.items():
        print(f"Could not preserve {role.strip()} audio route: {error}", file=sys.stderr)
