"""Use the R36S internal layout and SDL mappings for external controllers."""
import struct


R36S = {0: "back", 1: "accept", 2: "system", 3: "settings", 4: "brightness", 5: "sound",
        8: "up", 9: "down",
        10: "left", 11: "right", 12: "format", 13: "start", 16: "quit"}
CONTROLLER = {0: "accept", 1: "back", 2: "system", 3: "settings", 4: "format",
              5: "quit", 6: "start", 9: "brightness", 10: "sound",
              11: "up", 12: "down", 13: "left", 14: "right"}
KEYBOARD = {13: "accept", 27: "back", 97: "accept", 98: "back", 120: "system",
            121: "settings", 32: "format", 113: "quit", 100: "brightness", 115: "sound",
            1073741903: "right", 1073741904: "left",
            1073741905: "down", 1073741906: "up"}
HAT = {1: "up", 2: "right", 4: "down", 8: "left"}


class Controls:
    def __init__(self, sdl):
        self.sdl = sdl
        self.opened = {}
        if sdl.SDL_InitSubSystem(0x0200 | 0x2000) < 0:
            print("Controller initialization:", sdl.SDL_GetError().decode(errors="replace"), flush=True)
            return
        sdl.SDL_JoystickEventState(1)
        sdl.SDL_GameControllerEventState(1)
        for index in range(sdl.SDL_NumJoysticks()):
            self.add(index)

    def add(self, index):
        sdl = self.sdl
        name = (sdl.SDL_JoystickNameForIndex(index) or b"").decode(errors="replace")
        normalized = name.lower()
        internal = any(part in normalized for part in ("go-super", "odroid", "r36", "rk3326"))
        controller = None
        if not internal and sdl.SDL_IsGameController(index):
            controller = sdl.SDL_GameControllerOpen(index)
        joystick = sdl.SDL_GameControllerGetJoystick(controller) if controller else sdl.SDL_JoystickOpen(index)
        if not joystick:
            return
        device = sdl.SDL_JoystickInstanceID(joystick)
        if device in self.opened:
            self.release(joystick, controller)
        else:
            self.opened[device] = (joystick, controller)
            print("Controller:", name, "(SDL mapping)" if controller else "(R36S mapping)", flush=True)

    def release(self, joystick, controller):
        if controller:
            self.sdl.SDL_GameControllerClose(controller)
        else:
            self.sdl.SDL_JoystickClose(joystick)

    def close(self):
        for joystick, controller in self.opened.values():
            self.release(joystick, controller)

    def action(self, event):
        event_type = event.type
        data = event.data
        if event_type == 0x100:
            return "quit"
        if event_type == 0x300:
            key = struct.unpack_from("=i", data, 20)[0]
            action = KEYBOARD.get(key)
            return action if not data[13] or action in ("up", "down", "left", "right") else None
        if event_type not in (0x602, 0x603, 0x605, 0x606, 0x651):
            return None
        device = struct.unpack_from("=i", data, 8)[0]
        if event_type == 0x605:
            self.add(device)
        elif event_type == 0x606:
            item = self.opened.pop(device, None)
            if item:
                self.release(*item)
        elif device in self.opened:
            mapped = bool(self.opened[device][1])
            if event_type == 0x651 and mapped:
                return CONTROLLER.get(data[12])
            if event_type == 0x603 and not mapped:
                return R36S.get(data[12])
            if event_type == 0x602 and not mapped:
                return HAT.get(data[13])
        return None
