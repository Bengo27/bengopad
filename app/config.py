"""Settings file: %APPDATA%\\BengoPad\\config.json

The mapping is stored the way the controller screen shows it:
controller button -> keyboard/mouse key (one key per button), plus combos
(one key -> several buttons).
"""
import copy
import json
import os

LAYOUT_VERSION = 12

# GTA VI profile (same layout as ConsoleProPS5's screenshot)
GTA6_BUTTONS = {
    "L2": "MOUSE_RIGHT", "R2": "MOUSE_LEFT",
    "L1": "Q", "R1": "TAB",
    "UP": "UP", "DOWN": "DOWN", "LEFT": "LEFT", "RIGHT": "RIGHT",
    "SHARE": "F1", "TOUCHPAD": "M", "OPTIONS": "ESC",
    "TRIANGLE": "F", "SQUARE": "R", "CIRCLE": "C", "CROSS": "SPACE",
    "LS_UP": "W", "LS_DOWN": "S", "LS_LEFT": "A", "LS_RIGHT": "D",
    "L3": "LSHIFT", "R3": "V", "PS": "HOME",
}
GTA6_COMBOS = [{"key": "MOUSE_X1", "buttons": "L3+R3"}]

DEFAULTS = {
    "layout_version": LAYOUT_VERSION,
    "host": "",
    "user": "",
    "profile": "GTA VI",
    "toggle_key": "F9",            # start / stop playing
    "buttons": copy.deepcopy(GTA6_BUTTONS),
    "combos": copy.deepcopy(GTA6_COMBOS),
    # Driving: "auto"   = detected from the PS5's trigger effects (W gas, S brake)
    #          "mouse"  = no driving mode, LMB = gas, RMB = brake
    #          "manual" = drive_key switches the driving mode
    "drive_mode": "auto",
    "drive_key": "",
    "lmb_punch": True,      # on foot: LMB punches, RMB + LMB shoots
    # Radio: hold the wheel button = hold D-pad ◀ (radio wheel); while holding,
    # scroll (or move the mouse) to pick a station, let go to choose.
    "radio_hold": True,
    # Flying: press air_key in an aircraft (W/S throttle, A/D yaw, mouse = fly,
    # Shift = landing gear, LMB = shoot). Press again / get out to leave.
    "air_key": "G",
    "air_mouse": True,
    "air_invert": False,     # True = mouse up pulls the nose up
    "air_range": 300,
    "radio_key": "MOUSE_MIDDLE",
    # Hold = the mouse moves that stick and it stays there (hotwire, slim jim)
    "grab_right_key": "CAPSLOCK",
    "grab_left_key": "",
    "minigame_range": 250,
    "hide_when_playing": False,
    # Car test markers that work while playing (empty = off)
    "marker_keys": {},
    "beeps": True,
    "mouse": {
        "sensitivity": 1.0,
        "curve": 1.0,
        "anti_deadzone": 0.08,
        "smoothing": 0.2,
        "invert_y": False,
    },
}

BUTTON_LABELS = {
    "L2": "L2", "R2": "R2", "L1": "L1", "R1": "R1",
    "UP": "D-pad ▲", "DOWN": "D-pad ▼", "LEFT": "D-pad ◀", "RIGHT": "D-pad ▶",
    "SHARE": "Create", "TOUCHPAD": "Touchpad", "OPTIONS": "Options",
    "TRIANGLE": "△", "SQUARE": "□", "CIRCLE": "○", "CROSS": "✕",
    "LS_UP": "LS ▲", "LS_DOWN": "LS ▼", "LS_LEFT": "LS ◀", "LS_RIGHT": "LS ▶",
    "L3": "L3", "R3": "R3", "PS": "PS",
}

KEY_LABELS = {
    "MOUSE_LEFT": "LMB", "MOUSE_RIGHT": "RMB", "MOUSE_MIDDLE": "MMB",
    "MOUSE_X1": "Mouse 4", "MOUSE_X2": "Mouse 5",
    "WHEEL_UP": "Wheel ▲", "WHEEL_DOWN": "Wheel ▼",
    "UP": "↑", "DOWN": "↓", "LEFT": "←", "RIGHT": "→",
    "LSHIFT": "L-Shift", "RSHIFT": "R-Shift", "LCTRL": "L-Ctrl", "RCTRL": "R-Ctrl",
    "LALT": "L-Alt", "RALT": "R-Alt", "SPACE": "Space", "ESC": "Esc",
    "TAB": "Tab", "ENTER": "Enter", "CAPSLOCK": "Caps", "HOME": "Home",
    "BACKSPACE": "Bksp", "DELETE": "Del", "INSERT": "Ins", "END": "End",
    "PAGEUP": "PgUp", "PAGEDOWN": "PgDn", "BACKQUOTE": "`",
}


def key_label(key: str) -> str:
    if not key:
        return "—"
    return KEY_LABELS.get(key, key.title() if len(key) > 3 else key)


def build_layout(cfg: dict):
    """Turn the button->key mapping into what the mapper uses (key->target)."""
    foot = {}
    for button, key in cfg.get("buttons", {}).items():
        if not key:
            continue
        foot[key] = f"{foot[key]}+{button}" if key in foot else button
    for combo in cfg.get("combos", []):
        key, buttons = combo.get("key"), combo.get("buttons", "")
        if key and buttons:
            foot[key] = buttons
    mode = cfg.get("drive_mode", "auto")
    r2_key = cfg.get("buttons", {}).get("R2")
    if cfg.get("lmb_punch", True) and mode != "mouse" and r2_key and foot.get(r2_key) == "R2":
        foot[r2_key] = "ATTACK"          # punch (□), or shoot (R2) while aiming
    vehicle = {}
    if mode != "mouse":
        b = cfg.get("buttons", {})
        vehicle = {b.get("LS_UP") or "W": "R2", b.get("LS_DOWN") or "S": "L2"}
        if r2_key:
            vehicle[r2_key] = "R1"       # shoot from the car

    b = cfg.get("buttons", {})
    aircraft = {b.get("LS_UP") or "W": "R2", b.get("LS_DOWN") or "S": "L2",
                b.get("LS_LEFT") or "A": "SQUARE", b.get("LS_RIGHT") or "D": "CIRCLE"}
    cfg["on_foot"] = foot
    cfg["vehicle"] = vehicle
    cfg["aircraft"] = aircraft
    # names the input hooks / mapper still use
    cfg["vehicle_key"] = cfg.get("drive_key", "") if mode == "manual" else ""
    cfg["auto_vehicle_key"] = ""
    cfg["minigame_key"] = cfg.get("grab_right_key", "")
    cfg["minigame_left_key"] = cfg.get("grab_left_key", "")
    return cfg


def apply_profile(cfg: dict, name: str = "GTA VI"):
    cfg["profile"] = name
    cfg["buttons"] = copy.deepcopy(GTA6_BUTTONS)
    cfg["combos"] = copy.deepcopy(GTA6_COMBOS)
    build_layout(cfg)


def config_dir() -> str:
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    path = os.path.join(base, "BengoPad")
    os.makedirs(path, exist_ok=True)
    return path


def config_path() -> str:
    return os.path.join(config_dir(), "config.json")


def _merge(base: dict, extra: dict) -> dict:
    out = copy.deepcopy(base)
    for key, val in extra.items():
        if isinstance(val, dict) and isinstance(out.get(key), dict) and key != "buttons":
            out[key] = _merge(out[key], val)
        else:
            out[key] = val
    return out


def load() -> dict:
    path = config_path()
    user = {}
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as f:
                user = json.load(f)
        except (OSError, ValueError):
            user = {}
    user.pop("marker_keys", None)   # 1-4 test markers are gone
    if user.get("layout_version") != LAYOUT_VERSION:
        # new layout: keep only the connection
        user = {k: user[k] for k in ("host", "user") if k in user}
    cfg = build_layout(_merge(DEFAULTS, user))
    save(cfg)
    return cfg


def save(cfg: dict):
    data = {k: v for k, v in cfg.items()
            if k not in ("on_foot", "vehicle", "aircraft", "vehicle_key", "auto_vehicle_key", "driving",
                         "minigame_key", "minigame_left_key")}
    with open(config_path(), "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
