"""Themes, palettes, style tokens, text sizes and icons shared by both renderers."""

import os

DEFAULT_THEME = "clean_dark"
THEME_ORDER = ("clean_dark", "light", "classic")

_CLASSIC_COLORS = {
    "bg": (11, 13, 12),              # #0B0D0C base
    "sunken": (8, 10, 9),            # #080A09 sunken / keypad display
    "nav_bg": (15, 18, 17),          # #0F1211 bottom tab bar
    "card": (21, 24, 23),            # #151817 surface/1
    "surface2": (28, 32, 30),        # #1C201E surface/2
    "surface3": (36, 41, 39),        # #242927 surface/3
    "surface4": (46, 52, 49),        # #2E3431 surface/4
    "button": (28, 32, 30),          # #1C201E secondary button fill
    "border_subtle": (38, 43, 41),   # #262B29 card border
    "border_default": (51, 57, 55),  # #333937 button border
    "border_strong": (69, 76, 72),   # #454C48 selected segment / key border
    "divider": (31, 36, 34),         # #1F2422 hairlines
    "text": (243, 246, 244),         # #F3F6F4 primary text
    "muted": (167, 175, 171),        # #A7AFAB secondary text
    "tertiary": (118, 126, 122),     # #767E7A metadata / inactive tab
    "accent": (0, 174, 66),          # #00AE42 green accent
    "primary": (0, 174, 66),         # #00AE42 primary CTA
    "on_accent": (6, 19, 11),        # #06130B text on green CTA
    "on_danger": (26, 5, 6),         # #1A0506 text on red danger
    "active": (12, 42, 24),          # #0C2A18 green tint surface
    "active_text": (150, 229, 175),  # #96E5AF text on green tint
    "active_icon": (94, 214, 132),   # #5ED684 icon on green tint
    "ok": (43, 197, 95),             # #2BC55F ready / success
    "warn": (242, 169, 59),          # #F2A93B heating / paused / warning
    "danger": (229, 72, 77),         # #E5484D danger / stop
    "danger_bg": (53, 17, 20),       # #351114 error card / outline danger bg
    "danger_border": (110, 33, 38),  # #6E2126 error card border
    "danger_text": (255, 138, 142),  # #FF8A8E text on danger_bg
    "info": (76, 154, 255),          # #4C9AFF info
    "ghost": (11, 13, 12),           # #0B0D0C transparent fallback
    "disabled": (28, 32, 30),        # #1C201E disabled button fill
    "disabled_text": (75, 82, 78),   # #4B524E disabled text
    "track": (36, 41, 39),           # #242927 bar / arc track
    "spool_rim": (58, 64, 61),       # #3A403D spool outer ring
    "icon_card": (167, 175, 171),    # matches muted
    "icon_normal": (243, 246, 244),  # matches text
    "icon_ghost": (167, 175, 171),   # matches muted
    "icon_chevron": (118, 126, 122), # matches tertiary
    "icon_tab": (118, 126, 122),     # matches tertiary
    "toggle_off_track": (51, 57, 55),# matches border_default
    "toggle_knob_on": (243, 246, 244),
}

_CLASSIC_STYLE = {
    "card_radius": 12,
    "button_radius": 10,
    "segment_radius": 8,
    "segmented_radius": 10,
    "button_normal_border": "border_default",
    "tab_bar_height": 3,
    "tab_bar_width": 32,
    "tab_bar_radius": 2,
    "ring_width": 7,
}

_CLEAN_DARK_COLORS = {
    "bg": (18, 20, 22),              # #121416 soft matte charcoal base
    "sunken": (12, 14, 16),          # #0C0E10 sunken / keypad / chart bg
    "nav_bg": (14, 16, 18),          # #0E1012 quiet bottom tab bar
    "card": (27, 30, 34),            # #1B1E22 clean elevated graphite card
    "surface2": (34, 38, 43),        # #22262B surface/2 & segmented track
    "surface3": (43, 48, 54),        # #2B3036 surface/3 & pressed card
    "surface4": (52, 58, 65),        # #343A41 active segment & keypad key
    "button": (32, 36, 41),          # #202429 clean secondary button fill
    "border_subtle": (39, 44, 50),   # #272C32 subtle hairline card/button border
    "border_default": (48, 54, 62),  # #30363E understated control border
    "border_strong": (68, 76, 86),   # #444C56 selected segment / key border
    "divider": (33, 37, 43),         # #21252B clean hairline divider
    "text": (238, 241, 244),         # #EEF1F4 off-white primary text
    "muted": (162, 171, 180),        # #A2ABB4 balanced secondary text
    "tertiary": (114, 124, 134),     # #727C86 metadata / inactive tab text
    "accent": (0, 186, 78),          # #00BA4E clean emerald green accent
    "primary": (0, 186, 78),         # #00BA4E primary CTA
    "on_accent": (6, 20, 11),        # #06140B high-contrast text on green CTA
    "on_danger": (28, 6, 7),         # #1C0607 text on red danger
    "active": (16, 48, 30),          # #10301E calm green tint active surface
    "active_text": (144, 232, 176),  # #90E8B0 crisp mint-white text on active
    "active_icon": (54, 214, 118),   # #36D676 bright emerald icon on active
    "ok": (46, 204, 113),            # #2ECC71 ready / success
    "warn": (245, 176, 65),          # #F5B041 warm amber heating / paused
    "danger": (229, 77, 82),         # #E54D52 danger / E-stop
    "danger_bg": (50, 20, 23),       # #321417 error card / outline danger bg
    "danger_border": (116, 39, 44),  # #74272C error card border
    "danger_text": (255, 148, 152),  # #FF9498 text on danger_bg
    "info": (88, 166, 255),          # #58A6FF info
    "ghost": (18, 20, 22),           # #121416 transparent fallback
    "disabled": (25, 28, 32),        # #191C20 subdued disabled button fill
    "disabled_text": (78, 85, 93),   # #4E555D disabled text
    "track": (40, 45, 51),           # #282D33 clean bar / arc track
    "spool_rim": (62, 69, 77),       # #3E454D spool outer ring
    "icon_card": (132, 192, 154),    # #84C09A soft sage-silver icons on cards
    "icon_normal": (212, 224, 218),  # #D4E0DA off-white-sage icons on buttons
    "icon_ghost": (194, 204, 212),   # #C2CCD4 crisp off-white back/ghost icons
    "icon_chevron": (102, 114, 122), # #66727A understated trailing chevrons
    "icon_tab": (122, 132, 142),     # #7A848E clean neutral inactive tab icons
    "toggle_off_track": (45, 51, 58),# #2D333A sleek off toggle track
    "toggle_knob_on": (246, 250, 248),
}

_CLEAN_DARK_STYLE = {
    "card_radius": 14,
    "button_radius": 12,
    "segment_radius": 9,
    "segmented_radius": 11,
    "button_normal_border": "border_subtle",
    "tab_bar_height": 2,
    "tab_bar_width": 26,
    "tab_bar_radius": 1,
    "ring_width": 6,
}


_LIGHT_COLORS = {
    "bg": (240, 243, 246),           # #F0F3F6 soft cool grey base
    "sunken": (229, 233, 238),       # #E5E9EE sunken / keypad display / chart bg
    "nav_bg": (255, 255, 255),       # #FFFFFF bottom tab bar
    "card": (255, 255, 255),         # #FFFFFF card
    "surface2": (234, 238, 242),     # #EAEEF2 surface/2 & segmented track
    "surface3": (224, 229, 235),     # #E0E5EB surface/3 & pressed card
    "surface4": (255, 255, 255),     # #FFFFFF active segment (raised on the grey track) & keypad key
    "button": (232, 236, 241),       # #E8ECF1 secondary button fill
    "border_subtle": (221, 226, 232),  # #DDE2E8 card border
    "border_default": (205, 212, 220), # #CDD4DC button border
    "border_strong": (160, 170, 181),  # #A0AAB5 selected segment / key border
    "divider": (226, 231, 236),      # #E2E7EC hairlines
    "text": (24, 29, 34),            # #181D22 primary text (16:1 on card)
    "muted": (84, 94, 104),          # #545E68 secondary text (6.5:1)
    "tertiary": (105, 115, 125),     # #69737D metadata / inactive tab (4.7:1)
    "accent": (0, 140, 56),          # #008C38 green accent (4.4:1 on white)
    "primary": (0, 140, 56),         # #008C38 primary CTA (white text 4.4:1)
    "on_accent": (255, 255, 255),    # white on green CTA
    "on_danger": (255, 255, 255),    # white on red
    "active": (214, 242, 224),       # #D6F2E0 green tint surface
    "active_text": (4, 92, 38),      # #045C26 text on green tint (7:1)
    "active_icon": (0, 134, 54),     # #008636 icon on green tint
    "ok": (0, 138, 56),              # #008A38 ready / success text
    "warn": (176, 104, 0),           # #B06800 amber text (4.6:1)
    "danger": (208, 40, 48),         # #D02830 danger / stop
    "danger_bg": (253, 232, 233),    # #FDE8E9 error card
    "danger_border": (238, 164, 168),# #EEA4A8 error border
    "danger_text": (160, 20, 30),    # #A0141E text on danger_bg
    "info": (16, 104, 214),          # #1068D6 info
    "ghost": (240, 243, 246),        # transparent fallback = bg
    "disabled": (233, 237, 241),     # #E9EDF1 disabled fill
    "disabled_text": (150, 159, 168),# #969FA8 disabled text
    "track": (219, 225, 231),        # #DBE1E7 bar / arc track
    "spool_rim": (180, 188, 197),    # #B4BCC5 spool outer ring
    "icon_card": (0, 134, 54),       # #008636 icons on cards
    "icon_normal": (52, 61, 70),     # #343D46 icons on buttons
    "icon_ghost": (72, 82, 92),      # #48525C back / ghost icons
    "icon_chevron": (150, 159, 168), # #969FA8 trailing chevrons
    "icon_tab": (112, 122, 132),     # #707A84 inactive tab icons
    "toggle_off_track": (196, 203, 211),  # #C4CBD3 off toggle track
    "toggle_knob_on": (255, 255, 255),
}

_LIGHT_STYLE = {
    "card_radius": 14,
    "button_radius": 12,
    "segment_radius": 9,
    "segmented_radius": 11,
    "button_normal_border": "border_default",
    "tab_bar_height": 2,
    "tab_bar_width": 26,
    "tab_bar_radius": 1,
    "ring_width": 6,
}

THEMES = {
    "clean_dark": {
        "name": "Koyu tema",
        "desc": "Varsayılan, koyu zemin",
        "colors": _CLEAN_DARK_COLORS,
        "style": _CLEAN_DARK_STYLE,
    },
    "light": {
        "name": "Açık tema",
        "desc": "Aydınlık ortam için",
        "colors": _LIGHT_COLORS,
        "style": _LIGHT_STYLE,
    },
    "classic": {
        "name": "Klasik tema",
        "desc": "Önceki sürümün görünümü",
        "colors": _CLASSIC_COLORS,
        "style": _CLASSIC_STYLE,
    },
}

_active_theme = DEFAULT_THEME
COLORS = dict(THEMES[DEFAULT_THEME]["colors"])
STYLE = dict(THEMES[DEFAULT_THEME]["style"])


def available_themes():
    """Return list of (code, turkish_name, turkish_desc) in display order."""
    return [(code, THEMES[code]["name"], THEMES[code]["desc"]) for code in THEME_ORDER]


def theme_codes():
    return list(THEME_ORDER)


def is_supported_theme(code):
    if not isinstance(code, str):
        return False
    return code.strip().lower() in THEMES


def normalize_theme(code, default=DEFAULT_THEME):
    if isinstance(code, str):
        norm = code.strip().lower()
        if norm in THEMES:
            return norm
    return default


def theme_name(code):
    norm = normalize_theme(code)
    return THEMES[norm]["name"]


def current_theme():
    return _active_theme


def apply_theme(code):
    """Switch active palette and style tokens in place (zero per-frame lookup overhead)."""
    global _active_theme
    norm = normalize_theme(code)
    spec = THEMES[norm]
    COLORS.update(spec["colors"])
    for key in tuple(COLORS):
        if key not in spec["colors"]:
            del COLORS[key]
    STYLE.update(spec["style"])
    for key in tuple(STYLE):
        if key not in spec["style"]:
            del STYLE[key]
    _active_theme = norm
    return norm


def load_theme(env=None, rinkhals_home=None, app_name=None, config_path=None):
    """Load persisted UI theme from `.config`, falling back to `KOBRA_THEME` or `DEFAULT_THEME`."""
    from . import i18n, touch_cal

    env = os.environ if env is None else env
    candidates = []
    if config_path or (env.get("KOBRA_CONFIG") or env.get("KOBRA_TOUCH_CONFIG") or "").strip():
        candidates.append(i18n.resolve_persistent_config_path(
            env=env, rinkhals_home=rinkhals_home, app_name=app_name, config_path=config_path
        ))
    else:
        name = app_name or env.get("KOBRA_APP_NAME") or "kobra-screen"
        candidates.append(i18n.resolve_persistent_config_path(
            env=env, rinkhals_home=rinkhals_home, app_name=app_name, config_path=None
        ))
        if rinkhals_home is None:
            candidates.append(os.path.join("/tmp/rinkhals/apps", name + ".config"))

    for path in candidates:
        data = touch_cal._read_json_dict(path)
        raw_theme = data.get("theme")
        if is_supported_theme(raw_theme):
            return normalize_theme(raw_theme)

    env_theme = env.get("KOBRA_THEME")
    if is_supported_theme(env_theme):
        return normalize_theme(env_theme)
    return DEFAULT_THEME


def save_theme(code, env=None, rinkhals_home=None, app_name=None, config_path=None):
    """Persist UI theme into Rinkhals `.config` JSON while preserving existing keys."""
    from . import i18n, touch_cal

    if not is_supported_theme(code):
        raise ValueError("Unsupported theme: %r" % (code,))
    norm = normalize_theme(code)
    env = os.environ if env is None else env
    path = i18n.resolve_persistent_config_path(
        env=env, rinkhals_home=rinkhals_home, app_name=app_name, config_path=config_path
    )
    touch_cal.update_json_config(path, {"theme": norm}, ensure_ascii=False)
    return path
FONT_SIZES = {
    "tab": 11,
    "small": 12,
    "med": 14,
    "normal": 16,
    "h2": 18,
    "big": 22,
    "num": 28,
    "huge": 34,
    "hero": 44,
}
ICON_SIZES = {"small": 16, "normal": 20, "big": 24, "xl": 32}

# Material Icons codepoints (MaterialIcons-Regular.ttf shipped with Rinkhals)
ICONS = {
    "home": 0xE88A, "tune": 0xE429, "settings": 0xE8B8, "build": 0xE869, "folder": 0xE2C7, "play": 0xE037,
    "pause": 0xE034, "stop": 0xE047, "nozzle": 0xE80E, "bed": 0xE3EC, "fan": 0xE332, "layers": 0xE53B,
    "time": 0xE8B5, "speed": 0xE9E4, "drop": 0xE91C, "back": 0xE5C4, "next": 0xE5CC, "prev": 0xE5CB,
    "up": 0xE5D8, "down": 0xE5DB, "left": 0xE5C4, "right": 0xE5C8, "add": 0xE145, "remove": 0xE15B,
    "check": 0xE5CA, "close": 0xE5CD, "warning": 0xE002, "power": 0xE8AC, "refresh": 0xE5D5, "light": 0xE90F,
    "level": 0xE41C, "heal": 0xE3F3, "file": 0xE24D, "load": 0xE258, "unload": 0xE25A, "thermo": 0xF076,
    "air": 0xEFD8, "clean": 0xF0FF, "info": 0xE88E, "error": 0xE000, "move": 0xE89F, "zoffset": 0xE8D5,
    "vibration": 0xE62D, "chart": 0xE922, "palette": 0xE40A, "flash": 0xE3E7, "edit": 0xE3C9, "spool": 0xE86A,
    "print": 0xE8AD, "lock": 0xE897, "extension": 0xE87B, "wifi": 0xE63E, "wifi_off": 0xE648,
    "backspace": 0xE14A, "delete": 0xE872, "usb": 0xE1E0, "copy": 0xE14D,
}
