"""Fullscreen flip clock for R36S / ArkOS, Python 3.7+."""
import calendar
import json
import math
import os
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import NamedTuple, Tuple

from controls import Controls
from display import Display, DisplayError, Glyphs, HEIGHT, ROOT, WIDTH
from effects import BRIGHTNESS_LEVELS, Brightness, FlipSound

KST = timezone(timedelta(hours=9))
WEEKDAYS = "MONDAY TUESDAY WEDNESDAY THURSDAY FRIDAY SATURDAY SUNDAY".split()
MONTHS = "JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split()
STATE = ROOT / "settings.json"
FLIP_SECONDS = .46

BG = (16, 17, 16)
FRAME = (24, 26, 25)
LINE = (51, 53, 49)
MUTED = (159, 164, 153)
TEXT = (235, 233, 218)
AMBER = (255, 185, 104)
TOP = (39, 42, 40)
BOTTOM = (48, 50, 45)
INK_TOP = (220, 220, 208)
INK_BOTTOM = (243, 239, 221)


RGB = Tuple[int, int, int]


class Backdrop(NamedTuple):
    canvas: RGB
    top: RGB
    bottom: RGB
    frame: RGB
    rule: RGB


class TimeInk(NamedTuple):
    top: RGB
    bottom: RGB
    accent: RGB
    tick: RGB


BACKDROPS = (
    Backdrop(BG, TOP, BOTTOM, FRAME, LINE),  # Charcoal
    Backdrop((13, 24, 41), (29, 46, 72), (38, 58, 87), (21, 34, 54), (55, 73, 97)),
    Backdrop((14, 31, 25), (31, 58, 45), (42, 70, 55), (20, 44, 34), (54, 81, 65)),
    Backdrop((41, 20, 29), (67, 36, 49), (83, 45, 59), (51, 26, 38), (94, 59, 72)),
    Backdrop((27, 22, 43), (48, 40, 70), (62, 51, 86), (39, 31, 56), (77, 66, 101)),
    Backdrop((36, 25, 18), (61, 44, 32), (76, 56, 41), (47, 35, 27), (91, 70, 57)),
    Backdrop((26, 33, 38), (48, 58, 64), (60, 71, 78), (36, 45, 51), (71, 81, 86)),
)


def shade(rgb, change):
    return tuple(max(0, min(255, channel + change)) for channel in rgb)


def time_ink(color):
    return TimeInk(shade(color, -22), color, color, tuple(round(c * .48) for c in color))


TIME_INKS = (
    TimeInk(INK_TOP, INK_BOTTOM, AMBER, (126, 89, 49)),  # Ivory
    time_ink((174, 222, 255)),  # Ice blue
    time_ink((174, 245, 211)),  # Mint
    time_ink((255, 197, 127)),  # Amber
    time_ink((255, 181, 205)),  # Rose
    time_ink((218, 198, 255)),  # Lavender
    time_ink((223, 245, 158)),  # Lime
)


def palette_index(state, key, palette):
    value = state.get(key, 0)
    return value if type(value) is int and 0 <= value < len(palette) else 0


def uptime():
    if hasattr(time, "CLOCK_BOOTTIME"):
        return time.clock_gettime(time.CLOCK_BOOTTIME)
    return time.monotonic()


def boot_id():
    try:
        return Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    except OSError:
        return None


class Clock:
    def __init__(self, path=STATE):
        self.path = path
        self.boot = boot_id()
        self.twelve_hour = False
        self.background_index = 0
        self.time_color_index = 0
        self.brightness_level = 100
        self.flip_sound = False
        self.manual = None
        self.stale = False
        self.save_failed = False
        try:
            state = json.loads(path.read_text(encoding="utf-8"))
            self.twelve_hour = state.get("twelve_hour") is True
            self.background_index = palette_index(state, "background_index", BACKDROPS)
            self.time_color_index = palette_index(state, "time_color_index", TIME_INKS)
            level = state.get("brightness_level", 80 if state.get("dimmed") is True else 100)
            if type(level) is int and level in BRIGHTNESS_LEVELS:
                self.brightness_level = level
            self.flip_sound = state.get("flip_sound") is True
            manual = state.get("manual")
            if manual is not None:
                self.stale = True
                stamp = float(manual["stamp"])
                anchor = float(manual["uptime"])
                if (self.boot and manual["boot"] == self.boot and 0 <= anchor <= uptime()
                        and math.isfinite(stamp) and 2000 <= datetime.fromtimestamp(stamp, KST).year <= 2099):
                    self.manual = manual
                    self.stale = False
        except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError):
            pass

    def now(self):
        if self.manual:
            timestamp = float(self.manual["stamp"]) + uptime() - float(self.manual["uptime"])
        else:
            timestamp = time.time()
        return datetime.fromtimestamp(timestamp, KST)

    def set_manual(self, value):
        self.manual = {"stamp": value.timestamp(), "uptime": uptime(), "boot": self.boot}
        self.stale = False
        self.save()

    def use_system(self):
        self.manual = None
        self.stale = False
        self.save()

    def save(self):
        temp_path = None
        try:
            # Keep the time reminder when only display preferences change.
            manual = {"stamp": 0, "uptime": 0, "boot": None} if self.stale else self.manual
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.path.parent,
                                             prefix=".flipclock-", delete=False) as output:
                temp_path = Path(output.name)
                json.dump({"twelve_hour": self.twelve_hour, "manual": manual,
                           "background_index": self.background_index,
                           "time_color_index": self.time_color_index,
                           "brightness_level": self.brightness_level, "flip_sound": self.flip_sound}, output)
                output.write("\n")
            os.replace(temp_path, self.path)
            self.save_failed = False
        except OSError as error:
            print("Could not save preferences:", error, flush=True)
            self.save_failed = True
            if temp_path:
                try:
                    temp_path.unlink()
                except OSError:
                    pass


class Editor:
    fields = ("YEAR", "MONTH", "DAY", "HOUR", "MINUTE")

    def __init__(self, now, manual=False):
        earliest = 2000 if manual else 2024
        year = now.year if earliest <= now.year <= 2099 else 2026
        day = min(now.day, calendar.monthrange(year, now.month)[1])
        self.values = [year, now.month, day, now.hour, now.minute]
        self.selected = 3

    def move(self, step):
        self.selected = (self.selected + step) % len(self.fields)

    def adjust(self, step):
        year, month = self.values[:2]
        minimums = (2000, 1, 1, 0, 0)
        maximums = (2099, 12, calendar.monthrange(year, month)[1], 23, 59)
        index = self.selected
        low, high = minimums[index], maximums[index]
        self.values[index] = low + (self.values[index] - low + step) % (high - low + 1)
        self.values[2] = min(self.values[2], calendar.monthrange(*self.values[:2])[1])

    def value(self):
        return datetime(*self.values, tzinfo=KST)


class Face:
    def __init__(self, display):
        self.draw = display
        self.glyphs = Glyphs(display)
        self.text = self.glyphs.draw_text

    def panel(self, x, hinge, width, height, top, base, radius=12):
        radius = min(radius, height)
        start = 0
        while start < height:
            edge = start if top else height - start - 1
            if edge < radius:
                distance = radius - edge - .5
                inset = round(radius - (radius * radius - distance * distance) ** .5)
                rows = 1
            else:
                inset = 0
                rows = min(4, height - start - (0 if top else radius))
            gradient = round(5 * (1 - start / max(1, height - 1)))
            y = (hinge - height if top else hinge) + start
            self.draw.fill(x + inset, y, width - 2 * inset, rows, shade(base, gradient))
            start += rows

    def card(self, x, new, old, progress, backdrop, color):
        d = self.draw
        width, hinge, half = 126, 227, 105
        shadow = shade(backdrop.canvas, -7)
        seam = shade(backdrop.canvas, -4)
        d.rounded(x - 1, hinge - half + 4, width + 2, half * 2 + 6, 14, shadow)
        d.rounded(x, hinge - half, width, half * 2, 13, backdrop.frame)
        changing = old != new and progress < 1
        lower = old if changing else new
        self.panel(x + 1, hinge - 1, width - 2, half - 1, True, backdrop.top)
        self.panel(x + 1, hinge + 1, width - 2, half - 1, False, backdrop.bottom)
        self.glyphs.half(new, color.top, x, hinge, width, 91, True)
        self.glyphs.half(lower, color.bottom, x, hinge, width, 91, False)

        if changing:
            if progress < .5:
                scale = math.cos(progress * math.pi)
                digit, top, fill, ink = old, True, backdrop.top, color.top
            else:
                scale = -math.cos(progress * math.pi)
                digit, top, fill, ink = new, False, backdrop.bottom, color.bottom
                d.fill(x + 1, hinge + 2, width - 2, half - 12, (0, 0, 0), round(70 * (1 - scale)))
            inset = round(9 * (1 - scale))
            self.panel(x + inset + 1, hinge - 1 if top else hinge + 1,
                       width - 2 * inset - 2, round((half - 1) * scale), top,
                       shade(fill, -round(15 * (1 - scale))), radius=round(11 * scale))
            self.glyphs.half(digit, shade(ink, -round(52 * (1 - scale))),
                             x + inset, hinge, width - 2 * inset, round(91 * scale), top)

        d.fill(x + 1, hinge - 1, width - 2, 2, seam)
        for edge in (x + 4, x + width - 8):
            d.rounded(edge, hinge - 7, 4, 14, 2, seam)
            d.fill(edge + 1, hinge - 4, 2, 4, (107, 107, 92))

    def hint(self, x, y, button, label):
        width = 35 if len(button) > 1 else 22
        self.draw.rounded(x, y - 10, width, 20, 5, (38, 40, 36))
        self.text(button, x + width / 2, y - 1, TEXT, .69, "center", 0)
        self.text(label, x + width + 8, y - 1, MUTED, .77, tracking=.7)

    def direction_hint(self, x, y, horizontal, label):
        d = self.draw
        d.rounded(x, y - 10, 36, 20, 5, (38, 40, 36))
        for center, sign in ((x + 10, -1), (x + 26, 1)):
            for step in range(4):
                tip = (4 - step) * sign
                if horizontal:
                    d.fill(center + tip, y - step, 1, 1 + 2 * step, TEXT)
                else:
                    d.fill(center - step, y + tip, 1 + 2 * step, 1, TEXT)
            if horizontal:
                d.fill(min(center + sign, center - 4 * sign), y - 1, 6, 3, TEXT)
            else:
                d.fill(center - 1, min(y + sign, y - 4 * sign), 3, 6, TEXT)
        self.text(label, x + 44, y - 1, MUTED, .75, tracking=.75)

    def toggle(self, x, y, width, button, label, status, active):
        d = self.draw
        d.rounded(x, y - 22, width, 44, 8, LINE)
        d.rounded(x + 1, y - 21, width - 2, 42, 7, FRAME)
        self.hint(x + 12, y, button, label)
        self.text(status, x + width - 13, y - 1, AMBER if active else MUTED,
                  .72, "right", .55)

    def show_clock(self, moment, twelve, manual, warning, previous, progress, backdrop, color):
        d = self.draw
        d.clear(backdrop.canvas)
        date = "{}  {:02d} {} {}".format(WEEKDAYS[moment.weekday()], moment.day,
                                         MONTHS[moment.month - 1], moment.year)
        self.text(date, 28, 77, TEXT, .89, tracking=1.2)
        zone = "KST  /  " + (("AM" if moment.hour < 12 else "PM") if twelve else "24H")
        self.text(zone, 612, 77, AMBER, .86, "right", 1.2)
        d.fill(28, 103, 584, 1, backdrop.rule)
        hour = (moment.hour % 12 or 12) if twelve else moment.hour
        digits = "{:02d}{:02d}".format(hour, moment.minute)
        for index, x in enumerate((27, 163, 351, 487)):
            self.card(x, digits[index], previous[index] if previous else digits[index],
                      progress, backdrop, color)
        for y in (203, 239):
            d.rounded(315, y, 10, 10, 3, color.accent)

        seconds = moment.second
        for tick in range(60):
            height = 10 if tick % 5 == 0 else 5
            lane = 29 + tick * 9
            tick_color = color.accent if tick == seconds else color.tick if tick < seconds else backdrop.rule
            d.fill(lane, 367 - height, 2 if tick % 5 == 0 else 1, height, tick_color)
        self.text("{:02d}".format(seconds), 612, 359, color.accent, 1.20, "right", 1)
        d.fill(28, 391, 584, 1, backdrop.rule)
        self.hint(28, 420, "Y", "SETTINGS")
        self.hint(170, 420, "SEL", "12/24H")
        self.hint(298, 420, "B", "EXIT")
        if warning:
            self.text(warning, 612, 420, AMBER, .69, "right", .7)
        elif manual:
            self.text("MANUAL", 612, 420, MUTED, .72, "right", 1)
        self.direction_hint(28, 450, False, "BACKGROUND")
        self.direction_hint(218, 450, True, "TIME COLOR")

    def show_editor(self, editor, manual, stale, brightness_level, sound_enabled, audio_ready):
        d = self.draw
        d.clear(BG)
        self.text("SETTINGS", 28, 63, TEXT, 1.27, tracking=1.2)
        self.text("KST  /  UTC+9", 612, 63, AMBER, .85, "right", 1.2)
        d.fill(28, 89, 584, 1, LINE)
        for index, field in enumerate(editor.fields):
            x, width = 28 + index * 119, 108
            focus = index == editor.selected
            color = AMBER if focus else LINE
            self.text(field, x + width / 2, 125, AMBER if focus else MUTED, .79, "center")
            d.rounded(x, 149, width, 82, 11, color)
            d.rounded(x + 1, 150, width - 2, 80, 10, (39, 39, 33) if focus else FRAME)
            value = "{:02d}".format(editor.values[index])
            self.text(value, x + width / 2, 188, TEXT, 1.55, "center", .8)
            if focus:
                d.fill(x + 37, 220, 34, 2, AMBER)
        self.direction_hint(28, 258, True, "SELECT FIELD")
        self.direction_hint(218, 258, False, "CHANGE VALUE")
        if stale:
            source = "SET MANUAL TIME AGAIN"
        else:
            source = "CURRENT SOURCE  /  " + ("MANUAL TIME" if manual else "SYSTEM CLOCK")
        self.text(source, 28, 291, AMBER if stale else MUTED, .84)
        self.toggle(28, 353, 282, "L1", "BRIGHTNESS", "{}%".format(brightness_level),
                    brightness_level < 100)
        sound_status = "ON" if audio_ready else "UNAVAILABLE" if sound_enabled else "OFF"
        self.toggle(330, 353, 282, "R1", "FLIP SOUND", sound_status, sound_enabled)
        d.fill(28, 400, 584, 1, LINE)
        self.hint(28, 429, "A", "SAVE TIME")
        self.hint(188, 429, "X", "USE SYSTEM")
        self.hint(372, 429, "B", "CANCEL")
        self.text("DEVELOPED BY  /  github.com/ehdghl12", 612, 456, MUTED, .67, "right", .45)


class App:
    def __init__(self, display, clock):
        self.display = display
        self.clock = clock
        self.face = Face(display)
        self.brightness = Brightness()
        self.sound = FlipSound(display.lib)
        self.editor = None
        self.last_digits = self.previous_digits = None
        self.flip_at = 0.0

    def action(self, action):
        if action in ("quit", "start"):
            return False
        if self.editor:
            if action in ("left", "right"):
                self.editor.move(1 if action == "right" else -1)
            elif action in ("up", "down"):
                self.editor.adjust(1 if action == "up" else -1)
            elif action == "brightness":
                index = BRIGHTNESS_LEVELS.index(self.clock.brightness_level)
                self.clock.brightness_level = BRIGHTNESS_LEVELS[(index + 1) % len(BRIGHTNESS_LEVELS)]
                self.brightness.set_level(self.clock.brightness_level)
                self.clock.save()
            elif action == "sound":
                self.clock.flip_sound = not self.clock.flip_sound
                self.sound.set_enabled(self.clock.flip_sound)
                self.clock.save()
            elif action in ("accept", "system", "back", "settings"):
                if action == "accept":
                    self.clock.set_manual(self.editor.value())
                elif action == "system":
                    self.clock.use_system()
                self.editor = None
                self.last_digits = None
        elif action == "back":
            return False
        elif action == "settings":
            self.editor = Editor(self.clock.now(), self.clock.manual is not None)
        elif action == "format":
            self.clock.twelve_hour = not self.clock.twelve_hour
            self.clock.save()
        elif action in ("up", "down"):
            step = 1 if action == "up" else -1
            self.clock.background_index = (self.clock.background_index + step) % len(BACKDROPS)
            self.clock.save()
        elif action in ("left", "right"):
            step = 1 if action == "right" else -1
            self.clock.time_color_index = (self.clock.time_color_index + step) % len(TIME_INKS)
            self.clock.save()
        return True

    def run(self):
        controls = Controls(self.display.lib)
        last_second = None
        last_minute = None
        redraw = True
        try:
            self.brightness.set_level(self.clock.brightness_level)
            self.sound.set_enabled(self.clock.flip_sound)
            while True:
                now = self.clock.now()
                stamp = time.monotonic()
                second = now.replace(microsecond=0)
                if not self.editor:
                    minute = second.replace(second=0)
                    hour = (now.hour % 12 or 12) if self.clock.twelve_hour else now.hour
                    digits = (hour, now.minute)
                    if digits != self.last_digits:
                        self.previous_digits = ("{:02d}{:02d}".format(*self.last_digits)
                                                if self.last_digits else None)
                        self.last_digits = digits
                        self.flip_at = stamp
                        redraw = True
                        if self.previous_digits is not None and minute != last_minute:
                            self.sound.play()
                    last_minute = minute
                progress = min(1.0, (stamp - self.flip_at) / FLIP_SECONDS)
                animate = self.previous_digits is not None and not self.editor
                if redraw or animate or (not self.editor and second != last_second):
                    if self.editor:
                        self.face.show_editor(self.editor, self.clock.manual, self.clock.stale,
                                              self.clock.brightness_level, self.clock.flip_sound,
                                              bool(self.sound.device))
                    else:
                        warning = ("SAVE FAILED" if self.clock.save_failed else
                                   "CHECK TIME" if self.clock.stale or (not self.clock.manual and now.year < 2024) else "")
                        self.face.show_clock(now, self.clock.twelve_hour, self.clock.manual,
                                             warning, self.previous_digits, progress,
                                             BACKDROPS[self.clock.background_index],
                                             TIME_INKS[self.clock.time_color_index])
                    if self.brightness.overlay_alpha:
                        self.display.fill(0, 0, WIDTH, HEIGHT, (0, 0, 0), self.brightness.overlay_alpha)
                    self.display.present()
                    last_second, redraw = second, False
                    if progress >= 1.0:
                        self.previous_digits = None
                wait_ms = 32 if animate else (250 if self.editor else 1005 - now.microsecond // 1000)
                for event in self.display.events(wait_ms):
                    if event.type == 0x200:  # Restore after a display/window event.
                        redraw = True
                    action = controls.action(event)
                    if action:
                        if not self.action(action):
                            return
                        redraw = True
        finally:
            self.sound.close()
            self.brightness.restore()
            controls.close()


def main():
    try:
        display = Display(fullscreen="--windowed" not in sys.argv[1:])
    except DisplayError as error:
        print(error, file=sys.stderr, flush=True)
        return 20
    try:
        App(display, Clock()).run()
    finally:
        display.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
