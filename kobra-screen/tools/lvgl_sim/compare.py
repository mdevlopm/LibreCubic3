#!/usr/bin/env python3
"""Render PIL and real ARM LVGL 9 previews side by side and quantify every pixel difference.

Outputs:
  - preview/pages_<theme>_<lang>/NN.png      (PIL reference)
  - preview/lvgl_<theme>_<lang>/NN.png       (real ARM uclibc LVGL 9)
  - preview/compare_<theme>_<lang>.png       (contact sheet: left PIL, right LVGL, bottom diff heatmap)
  - optional JSON metrics file (--json-out)
"""

import argparse
import json
import math
import os
import shutil
import subprocess
import sys

from PIL import Image, ImageChops, ImageDraw

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
_KOBRA_SCREEN_DIR = os.path.dirname(os.path.dirname(_THIS_DIR))
if _KOBRA_SCREEN_DIR not in sys.path:
    sys.path.insert(0, _KOBRA_SCREEN_DIR)

import make_preview  # noqa: E402
from kobra_screen import i18n, theme  # noqa: E402
from kobra_screen.widgets import HEIGHT, WIDTH  # noqa: E402

CACHE_ROOT = os.path.join(_THIS_DIR, ".cache", "rinkhals", "rinkhals")

# Default pixel mismatch threshold (per-channel diff > CHANNEL_TOL counts as a differing pixel).
# TinyTTF (stb_truetype in LVGL) vs FreeType (Pillow) differ slightly in subpixel glyph anti-aliasing,
# so a channel tolerance of 24 ignores AA edge fringes while catching color, border, layout, icon,
# and missing-element discrepancies immediately.
DEFAULT_CHANNEL_TOL = 24
DEFAULT_MAX_DIFF_PCT = 6.0

SCREEN_NAMES = {
    1: "home_idle",
    2: "files",
    3: "file_detail",
    4: "tool_map",
    5: "home_printing",
    6: "tune",
    7: "print_objects",
    8: "control_heat",
    9: "heat_chart",
    10: "keypad",
    11: "heat_confirm",
    12: "control_move",
    13: "control_more",
    14: "filament_slots",
    15: "filament_dryer",
    16: "filament_drying",
    17: "slot_page",
    18: "spool_remaining",
    19: "slot_detail",
    20: "ace_status",
    21: "ace_features",
    22: "ace_ops",
    23: "settings",
    24: "settings_printer",
    25: "settings_cal",
    26: "bed_mesh",
    27: "bed_mesh_drag",
    28: "bed_mesh_confirm",
    29: "auto_cal",
    30: "auto_cal_confirm",
    31: "settings_screen",
    32: "brightness_sleep",
    33: "theme_picker",
    34: "sound",
    35: "lang_picker",
    36: "touch_cal_intro",
    37: "touch_cal_corner",
    38: "touch_cal_verify",
    39: "touch_cal_confirm",
    40: "wifi_list",
    41: "wifi_qwerty",
    42: "wifi_detail",
    43: "settings_maint",
    44: "history_list",
    45: "history_detail",
    46: "event_log",
    47: "maint_reminders",
    48: "cold_pull",
    49: "settings_adv",
    50: "limits_cats",
    51: "limits_temp",
    52: "sysinfo",
    53: "settings_system",
    54: "updates",
    55: "estop_confirm",
}


def find_qemu():
    for name in ("qemu-arm-static", "qemu-arm"):
        path = shutil.which(name)
        if path:
            return path
    return None


def sim_available(root=CACHE_ROOT):
    return (
        find_qemu() is not None
        and os.path.isfile(os.path.join(root, "usr", "bin", "python3"))
        and os.path.isfile(os.path.join(root, "opt", "rinkhals", "ui", "lvgl", "lvgl-arm-linux-uclibc.so"))
        and os.path.isfile(os.path.join(root, "lib", "ld-uClibc.so.0"))
    )


def run_lvgl_render(themes, langs, out_root, screens=None, root=CACHE_ROOT):
    qemu = find_qemu()
    if not qemu:
        raise RuntimeError("qemu-arm-static / qemu-arm not found in PATH")
    if not sim_available(root):
        raise RuntimeError(
            "Rinkhals ARM cache missing at %s. Run %s first."
            % (root, os.path.join(_THIS_DIR, "setup_cache.sh"))
        )
    cmd = [
        qemu,
        "-L", root,
        "-E", "LD_LIBRARY_PATH=%s:%s" % (os.path.join(root, "lib"), os.path.join(root, "usr", "lib")),
        "-E", "PYTHONHOME=%s" % os.path.join(root, "usr"),
        "-E", "PYTHONPATH=%s:%s" % (os.path.join(root, "opt", "rinkhals", "ui"), _KOBRA_SCREEN_DIR),
        "-E", "RINKHALS_ROOT=%s" % root,
        "-E", "RINKHALS_UI=%s" % os.path.join(root, "opt", "rinkhals", "ui"),
        "-E", "KOBRA_SCREEN_FONT=%s" % os.path.join(_KOBRA_SCREEN_DIR, "fonts", "AlibabaSans-Regular.ttf"),
        "-E", "KOBRA_SCREEN_ICON_FONT=%s" % os.path.join(_KOBRA_SCREEN_DIR, "fonts", "MaterialIcons-Regular.ttf"),
        os.path.join(root, "usr", "bin", "python3"),
        os.path.join(_THIS_DIR, "render_arm.py"),
        "--themes", ",".join(themes),
        "--langs", ",".join(langs),
        "--out-root", out_root,
    ]
    if screens:
        cmd.extend(["--screens", ",".join(str(s) for s in screens)])
    subprocess.run(cmd, check=True)


def run_pil_render(themes, langs, out_root):
    for theme_name in themes:
        for lang in langs:
            make_preview.render_sheet(
                lang,
                os.path.join(out_root, "sheet_%s_%s.png" % (theme_name, lang)),
                pages_dir=os.path.join(out_root, "pages_%s_%s" % (theme_name, lang)),
                theme_name=theme_name,
            )


def _heatmap_color(val):
    """Map amplified diff intensity 0..255 to dark-blue -> cyan -> yellow -> red."""
    if val <= 4:
        return (12, 14, 18)
    if val < 64:
        t = val / 64.0
        return (0, int(80 * t), int(140 + 115 * t))
    if val < 128:
        t = (val - 64) / 64.0
        return (int(255 * t), int(80 + 175 * t), int(255 * (1.0 - t)))
    t = min(1.0, (val - 128) / 127.0)
    return (255, int(255 * (1.0 - t)), 0)


_HEAT_LUT = [_heatmap_color(v) for v in range(256)]


def compute_diff(pil_img, lvgl_img, channel_tol=DEFAULT_CHANNEL_TOL):
    """Return (metrics_dict, heatmap_rgb_image) comparing two RGB images of equal size."""
    pil_rgb = pil_img.convert("RGB")
    lvgl_rgb = lvgl_img.convert("RGB")
    if pil_rgb.size != lvgl_rgb.size:
        raise ValueError("Size mismatch: PIL=%s vs LVGL=%s" % (pil_rgb.size, lvgl_rgb.size))

    diff = ImageChops.difference(pil_rgb, lvgl_rgb)
    data = diff.get_flattened_data() if hasattr(diff, "get_flattened_data") else diff.getdata()
    total_px = pil_rgb.size[0] * pil_rgb.size[1]
    sum_abs = 0
    sum_sq = 0
    diff_px = 0
    big_diff_px = 0  # channel diff > 60 (structural/color mismatch, not AA)
    max_ch = 0
    heat_pixels = []
    for r, g, b in data:
        m = r if r >= g and r >= b else (g if g >= b else b)
        sum_abs += r + g + b
        sum_sq += r * r + g * g + b * b
        if m > max_ch:
            max_ch = m
        if m > channel_tol:
            diff_px += 1
        if m > 60:
            big_diff_px += 1
        amp = min(255, m * 3)
        heat_pixels.append(_HEAT_LUT[amp])

    heatmap = Image.new("RGB", pil_rgb.size)
    heatmap.putdata(heat_pixels)
    mae = sum_abs / float(total_px * 3)
    rmse = math.sqrt(sum_sq / float(total_px * 3))
    diff_pct = 100.0 * diff_px / float(total_px)
    big_diff_pct = 100.0 * big_diff_px / float(total_px)
    return {
        "mae": round(mae, 3),
        "rmse": round(rmse, 3),
        "diff_pct": round(diff_pct, 3),
        "big_diff_pct": round(big_diff_pct, 3),
        "max_ch": max_ch,
    }, heatmap


def build_compare_sheet(pil_dir, lvgl_dir, out_path, channel_tol=DEFAULT_CHANNEL_TOL, columns=5, screens=None):
    """Build contact sheet with left=PIL, right=LVGL, bottom=diff heatmap for every screen."""
    names = sorted(n for n in os.listdir(lvgl_dir) if n.endswith(".png"))
    if screens:
        wanted = {"%02d.png" % s for s in screens}
        names = [n for n in names if n in wanted]
    tiles = []
    results = []
    header_h = 22
    gap = 4
    tile_w = WIDTH * 2 + gap
    tile_h = header_h + HEIGHT + gap + HEIGHT // 2

    for name in names:
        idx = int(os.path.splitext(name)[0])
        pil_path = os.path.join(pil_dir, name)
        lvgl_path = os.path.join(lvgl_dir, name)
        if not os.path.exists(pil_path):
            continue
        pil_img = Image.open(pil_path).convert("RGB")
        lvgl_img = Image.open(lvgl_path).convert("RGB")
        metrics, heatmap = compute_diff(pil_img, lvgl_img, channel_tol=channel_tol)
        metrics["screen"] = idx
        metrics["name"] = SCREEN_NAMES.get(idx, "screen_%02d" % idx)
        results.append(metrics)

        tile = Image.new("RGB", (tile_w, tile_h), (28, 30, 34))
        draw = ImageDraw.Draw(tile)
        badge_col = (220, 60, 60) if metrics["diff_pct"] > DEFAULT_MAX_DIFF_PCT else (
            (230, 170, 50) if metrics["diff_pct"] > 2.5 else (60, 190, 100)
        )
        draw.rectangle((0, 0, tile_w, header_h - 1), fill=(20, 22, 26))
        draw.rectangle((0, 0, 6, header_h - 1), fill=badge_col)
        label = "#%02d %s | PIL vs LVGL | diff=%.2f%% big=%.2f%% mae=%.2f" % (
            idx, metrics["name"], metrics["diff_pct"], metrics["big_diff_pct"], metrics["mae"]
        )
        draw.text((12, 5), label, fill=(235, 238, 242))
        tile.paste(pil_img, (0, header_h))
        tile.paste(lvgl_img, (WIDTH + gap, header_h))
        heat_small = heatmap.resize((WIDTH, HEIGHT // 2), Image.LANCZOS)
        # Paste heatmap centered under PIL and LVGL (with legend on sides)
        tile.paste(heat_small, ((tile_w - WIDTH) // 2, header_h + HEIGHT + gap))
        draw.text((8, header_h + HEIGHT + gap + 8), "DIFF HEATMAP\n(x3 gain)\nPIL left\nLVGL right", fill=(160, 168, 178))
        tiles.append(tile)

    if tiles:
        cols = min(columns, len(tiles))
        rows = -(-len(tiles) // cols)
        pad = 10
        sheet = Image.new("RGB", (cols * (tile_w + pad) + pad, rows * (tile_h + pad) + pad), (48, 50, 56))
        for i, tile in enumerate(tiles):
            sheet.paste(tile, (pad + (i % cols) * (tile_w + pad), pad + (i // cols) * (tile_h + pad)))
        os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
        sheet.save(out_path)
    return results


def main():
    parser = argparse.ArgumentParser(description="Compare PIL preview vs real ARM LVGL 9 rendering")
    parser.add_argument("--themes", default=",".join(theme.theme_codes()),
                        help="Comma-separated themes (default: all 3)")
    parser.add_argument("--langs", default=",".join(i18n.language_codes()),
                        help="Comma-separated languages (default: all 3)")
    parser.add_argument("--screens", default="",
                        help="Optional comma-separated 1-based screen indices")
    parser.add_argument("--out-root", default=os.path.join(_KOBRA_SCREEN_DIR, "preview"))
    parser.add_argument("--skip-pil", action="store_true")
    parser.add_argument("--skip-lvgl", action="store_true")
    parser.add_argument("--channel-tol", type=int, default=DEFAULT_CHANNEL_TOL)
    parser.add_argument("--json-out", default="")
    args = parser.parse_args()

    themes = [t.strip() for t in args.themes.split(",") if t.strip()]
    langs = [l.strip() for l in args.langs.split(",") if l.strip()]
    screens = [int(s.strip()) for s in args.screens.split(",") if s.strip()] if args.screens else None

    if not args.skip_pil:
        run_pil_render(themes, langs, args.out_root)
    if not args.skip_lvgl:
        run_lvgl_render(themes, langs, args.out_root, screens=screens)

    all_metrics = {}
    for theme_name in themes:
        for lang in langs:
            key = "%s_%s" % (theme_name, lang)
            pil_dir = os.path.join(args.out_root, "pages_%s_%s" % (theme_name, lang))
            lvgl_dir = os.path.join(args.out_root, "lvgl_%s_%s" % (theme_name, lang))
            cmp_path = os.path.join(args.out_root, "compare_%s_%s.png" % (theme_name, lang))
            results = build_compare_sheet(pil_dir, lvgl_dir, cmp_path,
                                          channel_tol=args.channel_tol, screens=screens)
            all_metrics[key] = results
            if results:
                worst = sorted(results, key=lambda r: r["diff_pct"], reverse=True)
                avg_diff = sum(r["diff_pct"] for r in results) / len(results)
                avg_big = sum(r["big_diff_pct"] for r in results) / len(results)
                print(
                    "\n=== %s (%d screens) -> %s | avg diff=%.2f%% big=%.2f%% | max=%.2f%% (#%02d %s) ==="
                    % (key, len(results), cmp_path, avg_diff, avg_big,
                       worst[0]["diff_pct"], worst[0]["screen"], worst[0]["name"])
                )
                for r in worst[:15]:
                    print("  #%02d %-18s diff=%6.2f%%  big=%6.2f%%  mae=%5.2f  max_ch=%3d" % (
                        r["screen"], r["name"], r["diff_pct"], r["big_diff_pct"], r["mae"], r["max_ch"]
                    ))

    if args.json_out:
        os.makedirs(os.path.dirname(args.json_out) or ".", exist_ok=True)
        with open(args.json_out, "w", encoding="utf-8") as f:
            json.dump(all_metrics, f, indent=2)
        print("\nSaved metrics JSON -> %s" % args.json_out)


if __name__ == "__main__":
    main()
