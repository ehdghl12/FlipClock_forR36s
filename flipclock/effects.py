"""App-scoped backlight dimming and a short SDL2 flip click."""
import ctypes as C
import math
from pathlib import Path
import struct

BACKLIGHT = Path("/sys/class/backlight/backlight/brightness")
BRIGHTNESS_LEVELS = (100, 80, 60, 40, 20)
AUDIO_RATE = 44100
AUDIO_S16LSB = 0x8010
SDL_INIT_AUDIO = 0x10


class Brightness:
    def __init__(self, path=BACKLIGHT):
        self.path = path
        self.original = None
        self.applied = None
        self.overlay_alpha = 0

    def set_level(self, percent):
        if percent == 100:
            self.restore()
            return
        try:
            current = int(self.path.read_text())
            baseline = self.original if current == self.applied else current
            if baseline >= len(BRIGHTNESS_LEVELS):
                target = (baseline * percent + 50) // 100
                if target != current:
                    self.path.write_text("{}\n".format(target))
                self.original, self.applied = baseline, target
                self.overlay_alpha = 0
                return
        except (OSError, ValueError):
            # Some firmware images don't let unprivileged ports write the backlight.
            pass
        self.restore()
        self.overlay_alpha = round(255 * (100 - percent) / 100)

    def restore(self):
        self.overlay_alpha = 0
        if self.original is None:
            return
        try:
            # Leave an adjustment made by another app or a system hotkey in place.
            if int(self.path.read_text()) == self.applied:
                self.path.write_text("{}\n".format(self.original))
        except (OSError, ValueError) as error:
            print("Could not restore backlight:", error, flush=True)
        else:
            self.original = self.applied = None


class AudioSpec(C.Structure):
    _fields_ = [
        ("freq", C.c_int), ("format", C.c_uint16), ("channels", C.c_uint8),
        ("silence", C.c_uint8), ("samples", C.c_uint16), ("padding", C.c_uint16),
        ("size", C.c_uint32), ("callback", C.c_void_p), ("userdata", C.c_void_p),
    ]


def flip_click():
    samples = bytearray()
    for frame in range(round(AUDIO_RATE * .052)):
        t = frame / AUDIO_RATE
        attack = min(1, t / .0015)
        release = max(0, 1 - t / .052)
        ring = (math.sin(2 * math.pi * 540 * t) +
                .42 * math.sin(2 * math.pi * 1190 * t) +
                .16 * math.sin(2 * math.pi * 2350 * t))
        sample = round(5300 * attack * release * math.exp(-68 * t) * ring)
        samples.extend(struct.pack("<h", sample))
    return C.create_string_buffer(bytes(samples), len(samples))


class FlipSound:
    def __init__(self, sdl):
        self.sdl = sdl
        self.device = 0
        self.initialized = False
        self.samples = None

    def set_enabled(self, enabled):
        if not enabled:
            self.close()
        elif not self.device:
            self.open()

    def open(self):
        sdl = self.sdl
        spec = C.POINTER(AudioSpec)
        p, u, i = C.c_void_p, C.c_uint32, C.c_int
        signatures = {
            "QuitSubSystem": (None, [u]),
            "OpenAudioDevice": (u, [C.c_char_p, i, spec, spec, i]),
            "PauseAudioDevice": (None, [u, i]),
            "QueueAudio": (i, [u, p, u]),
            "CloseAudioDevice": (None, [u]),
        }
        try:
            for name, (result, arguments) in signatures.items():
                function = getattr(sdl, "SDL_" + name)
                function.restype = result
                function.argtypes = arguments
        except AttributeError as error:
            print("Flip sound unavailable:", error, flush=True)
            return
        if sdl.SDL_InitSubSystem(SDL_INIT_AUDIO) < 0:
            self.log_error()
            return
        self.initialized = True
        desired = AudioSpec(freq=AUDIO_RATE, format=AUDIO_S16LSB, channels=1, samples=512)
        obtained = AudioSpec()
        self.device = sdl.SDL_OpenAudioDevice(None, 0, C.byref(desired), C.byref(obtained), 0)
        if not self.device:
            self.log_error()
            self.close()
            return
        if self.samples is None:
            self.samples = flip_click()
        sdl.SDL_PauseAudioDevice(self.device, 0)

    def play(self):
        if self.device:
            if self.sdl.SDL_QueueAudio(self.device, self.samples, len(self.samples)) < 0:
                self.log_error()
                self.close()

    def close(self):
        if self.device:
            self.sdl.SDL_CloseAudioDevice(self.device)
            self.device = 0
        if self.initialized:
            self.sdl.SDL_QuitSubSystem(SDL_INIT_AUDIO)
            self.initialized = False

    def log_error(self):
        print("Flip sound unavailable:", self.sdl.SDL_GetError().decode(errors="replace"), flush=True)
