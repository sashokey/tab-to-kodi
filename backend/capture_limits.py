from decimal import Decimal


MAX_QUEUE_BYTES = 32 * 1024 * 1024
FPS_ROUNDING_TOLERANCE = 0.0001
NUMBER_RULES = {
    "max-width": {"min": 320, "max": 1920, "step": 1},
    "max-height": {"min": 180, "max": 1080, "step": 1},
    "fps": {"min": 1, "max": 60, "step": "any"},
    "video-mbps": {"min": 1, "max": 100, "step": 0.1},
    "audio-kbps": {"min": 32, "max": 320, "step": 1},
    "kodi-port": {"min": 1, "max": 65535, "step": 1},
    "keyframe-ms": {"min": 500, "max": 6000, "step": 100},
    "chunk-ms": {"min": 250, "max": 1000, "step": 50},
    "playlist-size": {"min": 3, "max": 20, "step": 1},
    "segment-seconds": {"min": 1, "max": 10, "step": 0.1},
    "start-buffer": {"min": 1, "max": 200, "step": 0.1},
}


def valid_number(name, value):
    rule = NUMBER_RULES[name]
    if type(value) not in (int, float) or not rule["min"] <= value <= rule["max"]:
        return False
    step = rule["step"]
    if step == "any":
        return True
    if isinstance(step, int):
        return type(value) is int and (value - rule["min"]) % step == 0
    return (Decimal(str(value)) - rule["min"]) % Decimal(str(step)) == 0


def capture_display_mode(mode):
    width, height, fps = mode["width"], mode["height"], mode["fps"]
    maximum_fps = NUMBER_RULES["fps"]["max"]
    if maximum_fps < fps <= maximum_fps + FPS_ROUNDING_TOLERANCE:
        fps = maximum_fps
    if not (valid_number("max-width", width) and valid_number("max-height", height) and valid_number("fps", fps)):
        raise ValueError(f"Kodi's display mode {width} × {height} at {fps:g} Hz is outside the capture limits.")
    return {"width": width, "height": height, "fps": fps}


def capture_number(options, key, default, field):
    value = options.get(key, default)
    if not valid_number(field, value):
        raise ValueError(f"Invalid value for {key}.")
    return value


def bit_rate(options, key, default, field, units):
    value = options.get(key, default)
    if type(value) is not int or not 0 <= value <= NUMBER_RULES[field]["max"] * units:
        raise ValueError(f"Invalid value for {key}.")
    if field == "audio-kbps" and value == 0:
        return 0
    whole, remainder = divmod(value, units)
    if not valid_number(field, whole if not remainder else value / units):
        raise ValueError(f"Invalid value for {key}.")
    return value
