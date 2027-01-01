"""Speaks text with the voices of Windows, in a process of its own. Reads one JSON order per line: say, stop, voice, rate.

Started with a file name, it writes the sound there instead of playing it, which is how the tests listen."""
import ctypes as c
import json
import queue
import sys
import threading

ASYNC, PURGE, PLAIN = 1, 2, 16


class GUID(c.Structure):
    _fields_ = [("a", c.c_uint32), ("b", c.c_uint16), ("c", c.c_uint16), ("d", c.c_ubyte * 8)]


def guid(text):
    made = GUID()
    c.windll.ole32.CLSIDFromString(c.c_wchar_p(text), c.byref(made))
    return made


class Object:
    """One COM object. Methods are called by their place in its table, which never changes for a published interface."""
    def __init__(self, kind, interface):
        self.at = c.c_void_p()
        if c.windll.ole32.CoCreateInstance(c.byref(guid(kind)), None, 23, c.byref(guid(interface)), c.byref(self.at)) < 0:
            raise OSError("Windows has no speech output.")

    def call(self, place, *arguments, types=()):
        table = c.cast(self.at, c.POINTER(c.POINTER(c.c_void_p))).contents
        return c.WINFUNCTYPE(c.c_int32, c.c_void_p, *types)(table[place])(self.at, *arguments)


class Format(c.Structure):
    _pack_ = 1
    _fields_ = [("tag", c.c_uint16), ("channels", c.c_uint16), ("rate", c.c_uint32), ("bytes", c.c_uint32), ("block", c.c_uint16), ("bits", c.c_uint16), ("extra", c.c_uint16)]


def main():
    c.windll.ole32.CoInitializeEx(None, 0)
    voice = Object("{96749377-3391-11D2-9EE3-00C04F797396}", "{6C44DF74-72B9-4992-A1EC-EF996E0422D4}")
    stream = None
    if len(sys.argv) > 1:
        stream = Object("{715D9C59-4442-11D2-9605-00C04F8EE628}", "{12E3CCA9-7518-44C5-A5E7-BA5A79CB929E}")
        sound = Format(1, 1, 22050, 44100, 2, 16, 0)
        wave = guid("{C31ADBAE-527F-4FF5-A230-F62BB61FF70C}")
        if stream.call(17, sys.argv[1], 3, c.byref(wave), c.byref(sound), 0, types=(c.c_wchar_p, c.c_int, c.c_void_p, c.c_void_p, c.c_ulonglong)) < 0:
            raise OSError("no file")
        voice.call(13, stream.at, 1, types=(c.c_void_p, c.c_int))
    orders = queue.Queue()

    def read():
        for line in sys.stdin:
            orders.put(json.loads(line))
        orders.put(None)
    threading.Thread(target=read, daemon=True).start()

    def tell(**news):
        sys.stdout.write(json.dumps(news) + "\n")
        sys.stdout.flush()
    tell(ready=True)
    speaking = False
    while True:
        try:
            order = orders.get(timeout=None if not speaking else .04)
        except queue.Empty:
            order = {}
        if order is None:
            if stream:
                voice.call(32, 60_000, types=(c.c_uint32,))
                stream.call(18)
            return
        if order.get("voice"):
            token = Object("{EF411752-3736-4CB4-9C8C-8EF4CCB58EFE}", "{14056589-E16C-11D2-BB90-00C04F8EE6C0}")
            if token.call(15, None, order["voice"], 0, types=(c.c_wchar_p, c.c_wchar_p, c.c_int)) >= 0:
                voice.call(18, token.at, types=(c.c_void_p,))
        if "rate" in order:
            voice.call(28, int(order["rate"]), types=(c.c_long,))
        if order.get("stop"):
            voice.call(20, None, ASYNC | PURGE, None, types=(c.c_wchar_p, c.c_uint32, c.c_void_p))
        if order.get("say"):
            if voice.call(20, order["say"], ASYNC | PLAIN, None, types=(c.c_wchar_p, c.c_uint32, c.c_void_p)) < 0:
                tell(error="Windows could not speak. Check the sound output.")
            elif not speaking:
                speaking = True
                tell(speaking=True)
        # 0: everything is said. 1: still busy.
        if speaking and orders.empty() and voice.call(32, 0, types=(c.c_uint32,)) == 0:
            speaking = False
            tell(speaking=False)


if __name__ == "__main__":
    main()
