"""Small SDL2 renderer using the library already installed on ArkOS."""
import ctypes as C
import json
import os
import sys
import zlib
from pathlib import Path

WIDTH, HEIGHT = 640, 480
RGBA32 = 0x16762004 if sys.byteorder == "little" else 0x16462004
ROOT = Path(__file__).resolve().parent


class DisplayError(RuntimeError):
    pass


class Rect(C.Structure):
    _fields_ = [(name, C.c_int) for name in ("x", "y", "w", "h")]


class Event(C.Union):
    _fields_ = [("type", C.c_uint32), ("data", C.c_ubyte * 56), ("align", C.c_void_p)]


def load_sdl():
    specified = os.environ.get("FLIPCLOCK_SDL")
    if specified:
        candidates = [specified]
    else:
        candidates = ["libSDL2-2.0.so.0", "libSDL2.so", "libSDL2-2.0.0.dylib",
                      "/opt/homebrew/lib/libSDL2-2.0.0.dylib",
                      "/usr/local/lib/libSDL2-2.0.0.dylib"]
    for candidate in candidates:
        try:
            return C.CDLL(candidate)
        except OSError:
            continue
    raise DisplayError("SDL2 library was not found")


def bind_sdl():
    lib = load_sdl()
    p, i, u, b, s, v = C.c_void_p, C.c_int, C.c_uint32, C.c_uint8, C.c_char_p, None
    r, e = C.POINTER(Rect), C.POINTER(Event)
    signatures = {
        "Init": (i, u), "InitSubSystem": (i, u), "Quit": (v,),
        "GetError": (s,), "GetCurrentVideoDriver": (s,), "SetHint": (i, s, s),
        "CreateWindow": (p, s, i, i, i, i, u), "DestroyWindow": (v, p),
        "CreateRenderer": (p, p, i, u), "DestroyRenderer": (v, p),
        "RenderSetLogicalSize": (i, p, i, i), "SetRenderDrawBlendMode": (i, p, i),
        "SetRenderDrawColor": (i, p, b, b, b, b), "RenderClear": (i, p),
        "RenderFillRect": (i, p, r), "RenderPresent": (v, p), "ShowCursor": (i, i),
        "CreateTexture": (p, p, u, i, i, i), "DestroyTexture": (v, p),
        "UpdateTexture": (i, p, r, p, i), "SetTextureBlendMode": (i, p, i),
        "SetTextureColorMod": (i, p, b, b, b), "RenderCopy": (i, p, p, r, r),
        "RenderReadPixels": (i, p, r, u, p, i),
        "WaitEventTimeout": (i, e, i), "PollEvent": (i, e),
        "NumJoysticks": (i,), "JoystickOpen": (p, i), "JoystickClose": (v, p),
        "JoystickInstanceID": (i, p), "JoystickNameForIndex": (s, i),
        "IsGameController": (i, i), "GameControllerOpen": (p, i),
        "GameControllerGetJoystick": (p, p), "GameControllerClose": (v, p),
        "GameControllerEventState": (i, i), "JoystickEventState": (i, i),
    }
    for name, (result, *arguments) in signatures.items():
        function = getattr(lib, "SDL_" + name)
        function.restype = result
        function.argtypes = arguments
    return lib


class Display:
    def __init__(self, fullscreen):
        self.lib = bind_sdl()
        self.window = self.renderer = None
        self.textures = []
        sdl = self.lib
        if sdl.SDL_Init(0x20) < 0:  # SDL_INIT_VIDEO
            error = self.error("initialize video")
            sdl.SDL_Quit()
            raise error
        try:
            sdl.SDL_SetHint(b"SDL_RENDER_SCALE_QUALITY", b"linear")
            centered = 0x2FFF0000
            flags = 0x1001 if fullscreen else 0x04
            self.window = sdl.SDL_CreateWindow(b"Flip Clock", centered, centered, WIDTH, HEIGHT, flags)
            if not self.window:
                raise self.error("open the screen")
            for driver_flags in (0x02, 0):  # Accelerated, then any renderer.
                self.renderer = sdl.SDL_CreateRenderer(self.window, -1, driver_flags)
                if self.renderer:
                    break
            if not self.renderer:
                raise self.error("create a renderer")
            self.require(sdl.SDL_RenderSetLogicalSize(self.renderer, WIDTH, HEIGHT), "scale screen")
            sdl.SDL_SetRenderDrawBlendMode(self.renderer, 1)
            sdl.SDL_ShowCursor(0)
            print("Video driver:", sdl.SDL_GetCurrentVideoDriver().decode(), flush=True)
        except Exception:
            self.close()
            raise

    def error(self, action):
        message = self.lib.SDL_GetError().decode(errors="replace")
        return DisplayError("Could not {}: {}".format(action, message))

    def require(self, code, action):
        if code < 0:
            raise self.error(action)

    def close(self):
        sdl = self.lib
        for texture in self.textures:
            sdl.SDL_DestroyTexture(texture)
        if self.renderer:
            sdl.SDL_DestroyRenderer(self.renderer)
        if self.window:
            sdl.SDL_DestroyWindow(self.window)
        sdl.SDL_Quit()

    def clear(self, rgb):
        self.lib.SDL_SetRenderDrawColor(self.renderer, *rgb, 255)
        self.lib.SDL_RenderClear(self.renderer)

    def fill(self, x, y, w, h, rgb, alpha=255):
        if w > 0 and h > 0:
            self.lib.SDL_SetRenderDrawColor(self.renderer, *rgb, alpha)
            self.lib.SDL_RenderFillRect(self.renderer, Rect(x, y, w, h))

    def rounded(self, x, y, w, h, radius, color):
        self.fill(x, y + radius, w, h - 2 * radius, color)
        for row in range(radius):
            distance = radius - row - .5
            inset = round(radius - (radius * radius - distance * distance) ** .5)
            self.fill(x + inset, y + row, w - 2 * inset, 1, color)
            self.fill(x + inset, y + h - row - 1, w - 2 * inset, 1, color)

    def mask(self, raw, width, height):
        rgba = bytearray(b"\xff" * (width * height * 4))
        rgba[3::4] = raw
        texture = self.lib.SDL_CreateTexture(self.renderer, RGBA32, 0, width, height)
        if not texture:
            raise self.error("create a glyph texture")
        self.textures.append(texture)
        pixels = (C.c_ubyte * len(rgba)).from_buffer(rgba)
        self.require(self.lib.SDL_UpdateTexture(texture, None, pixels, width * 4), "upload glyphs")
        self.lib.SDL_SetTextureBlendMode(texture, 1)
        return texture

    def blit(self, texture, rgb, source, destination):
        self.lib.SDL_SetTextureColorMod(texture, *rgb)
        self.lib.SDL_RenderCopy(self.renderer, texture, Rect(*source), Rect(*destination))

    def present(self):
        self.lib.SDL_RenderPresent(self.renderer)

    def events(self, wait_ms):
        event = Event()
        if self.lib.SDL_WaitEventTimeout(C.byref(event), wait_ms):
            yield event
            while self.lib.SDL_PollEvent(C.byref(event)):
                yield event


class Glyphs:
    DIGIT_WIDTH, DIGIT_HEIGHT = 122, 182
    LETTER_WIDTH, LETTER_HEIGHT = 26, 36
    LETTER_COLUMNS = 16
    SPLIT = 91

    def __init__(self, display):
        self.display = display
        data = zlib.decompress((ROOT / "glyphs.dat").read_bytes())
        end = 2 + int.from_bytes(data[:2], "big")
        self.advances = json.loads(data[2:end])
        width, height = 5 * self.DIGIT_WIDTH, 2 * self.DIGIT_HEIGHT
        self.digits = display.mask(data[end:end + width * height], width, height)
        rows = (len(self.advances) + self.LETTER_COLUMNS - 1) // self.LETTER_COLUMNS
        self.letters = display.mask(data[end + width * height:], self.LETTER_COLUMNS * self.LETTER_WIDTH,
                                    rows * self.LETTER_HEIGHT)

    def draw_text(self, value, x, y, color, scale=1.0, align="left", tracking=1.0):
        indices = [ord(letter) - 32 for letter in value]
        widths = [(self.advances[i] + tracking) * scale for i in indices]
        if align == "right":
            x -= sum(widths)
        elif align == "center":
            x -= sum(widths) / 2
        w, h = self.LETTER_WIDTH, self.LETTER_HEIGHT
        for index, advance in zip(indices, widths):
            if index != 0:
                column, row = index % self.LETTER_COLUMNS, index // self.LETTER_COLUMNS
                self.display.blit(self.letters, color, (column * w, row * h, w, h),
                                  (round(x + (advance - w * scale) / 2), round(y - h * scale / 2),
                                   round(w * scale), round(h * scale)))
            x += advance

    def half(self, number, color, x, hinge, width, height, top):
        if height < 1:
            return
        char_width = round(width * .91)
        src_y = int(number) // 5 * self.DIGIT_HEIGHT
        if not top:
            src_y += self.SPLIT
        self.display.blit(self.digits, color,
                          (int(number) % 5 * self.DIGIT_WIDTH, src_y, self.DIGIT_WIDTH, self.SPLIT),
                          (x + (width - char_width) // 2, hinge - height if top else hinge,
                           char_width, height))
