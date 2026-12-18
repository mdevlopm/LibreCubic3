#!/usr/bin/env python3
"""Render all 55 preview screens through the REAL ARM uclibc LVGL 9 renderer.

Intended to be executed inside the Rinkhals 20261203_01 ARM uclibc rootfs via
`qemu-arm-static -L <root>` (see `compare.py` and `README.md`).

Uses an in-memory LVGL display (480x272 XRGB8888, DISPLAY_RENDER_MODE.PARTIAL,
rotated 270 deg -> 272x480 portrait, identical to the Kobra 3 framebuffer +
`tools/screenshot.sh`) while exercising the unmodified `LvglScreen` code path.
"""

import argparse
import os
import struct
import sys
import zlib

# Ensure kobra-screen is importable
_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
_KOBRA_SCREEN_DIR = os.path.dirname(os.path.dirname(_THIS_DIR))
if _KOBRA_SCREEN_DIR not in sys.path:
    sys.path.insert(0, _KOBRA_SCREEN_DIR)

import lvgl as lv  # noqa: E402

import make_preview  # noqa: E402
from kobra_screen import i18n, render_lvgl, theme  # noqa: E402
from kobra_screen.widgets import HEIGHT, WIDTH  # noqa: E402


def _png_chunk(tag, data):
    return (
        struct.pack(">I", len(data))
        + tag
        + data
        + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    )


def save_bgra_png(path, bgra_buf, width, height):
    """Write a 24-bit RGB PNG from a BGRA/BGRX byte buffer using stdlib only."""
    row_bytes = width * 4
    rows = []
    for y in range(height):
        start = y * row_bytes
        row = bgra_buf[start:start + row_bytes]
        rgb = bytearray(width * 3 + 1)
        rgb[0] = 0  # filter type 0 (None)
        rgb[1::3] = row[2::4]  # R
        rgb[2::3] = row[1::4]  # G
        rgb[3::3] = row[0::4]  # B
        rows.append(bytes(rgb))
    raw = b"".join(rows)
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    png = (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", zlib.compress(raw, 6))
        + _png_chunk(b"IEND", b"")
    )
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "wb") as f:
        f.write(png)


class VirtualFramebuffer:
    """In-memory LVGL display capturing 272x480 BGRA frames via CFFI flush_cb."""

    def __init__(self, phys_w=480, phys_h=272):
        self.phys_w = phys_w
        self.phys_h = phys_h
        self.logical_w = WIDTH
        self.logical_h = HEIGHT
        self.fb = bytearray(self.logical_w * self.logical_h * 4)
        self._draw_buf = None
        self._flush_cb = None
        self.disp = None
        self.flush_count = 0

    def install(self):
        """Patch lv.linux_fbdev_create/set_file so LvglScreen attaches to us."""
        vfb = self

        def _create():
            disp = lv.display_create(vfb.phys_w, vfb.phys_h)
            disp.set_color_format(lv.COLOR_FORMAT.XRGB8888)
            buf_size = vfb.phys_w * vfb.phys_h * 4
            vfb._draw_buf = lv.ffi.new("uint8_t[]", buf_size)
            disp.set_buffers(vfb._draw_buf, None, buf_size, lv.DISPLAY_RENDER_MODE.PARTIAL)

            @lv.ffi.callback("void (*)(lv_display_t*, const lv_area_t*, uint8_t*)")
            def _flush(_disp, _area, _px_map):
                x1, y1, x2, y2 = _area.x1, _area.y1, _area.x2, _area.y2
                w = x2 - x1 + 1
                h = y2 - y1 + 1
                raw = lv.ffi.buffer(_px_map, w * h * 4)
                stride = vfb.logical_w * 4
                for row in range(h):
                    dst = (y1 + row) * stride + x1 * 4
                    src = row * w * 4
                    vfb.fb[dst:dst + w * 4] = raw[src:src + w * 4]
                vfb.flush_count += 1
                lv._lvgl.lv_display_flush_ready(_disp)

            vfb._flush_cb = _flush
            lv._lvgl.lv_display_set_flush_cb(disp._pointer, _flush)
            vfb.disp = disp
            return disp

        def _set_file(_disp, _path):
            return None

        lv.linux_fbdev_create = _create
        lv.linux_fbdev_set_file = _set_file

    def capture_frame(self, screen):
        """Force a complete LVGL render pass and return a copy of the 272x480 BGRA buffer."""
        screen.root.invalidate()
        lv.tick_inc(20)
        lv.timer_handler()
        lv.refr_now(screen.display)
        return bytes(self.fb)


def main():
    parser = argparse.ArgumentParser(description="Render preview screens with real ARM LVGL 9")
    parser.add_argument("--themes", default=",".join(theme.theme_codes()),
                        help="Comma-separated themes (default: all 3)")
    parser.add_argument("--langs", default=",".join(i18n.language_codes()),
                        help="Comma-separated languages (default: all 3)")
    parser.add_argument("--out-root", default=os.path.join(_KOBRA_SCREEN_DIR, "preview"),
                        help="Root directory for lvgl_<theme>_<lang>/NN.png")
    parser.add_argument("--screens", default="",
                        help="Optional comma-separated 1-based screen indices to save (e.g. 1,14,15)")
    args = parser.parse_args()

    themes = [t.strip() for t in args.themes.split(",") if t.strip()]
    langs = [l.strip() for l in args.langs.split(",") if l.strip()]
    only_screens = {int(s.strip()) for s in args.screens.split(",") if s.strip()} if args.screens else None

    vfb = VirtualFramebuffer()
    vfb.install()
    # Prevent LvglScreen from touching hardware backlight/pid/watchdog/evdev
    screen = render_lvgl.LvglScreen(
        manage_system=False,
        grab_touch=False,
        backlight_path="",
        pid_file="",
        heartbeat_file="",
        hang_timeout=0,
    )

    try:
        for theme_name in themes:
            for lang in langs:
                out_dir = os.path.join(args.out_root, "lvgl_%s_%s" % (theme_name, lang))
                os.makedirs(out_dir, exist_ok=True)
                saved = [0]

                def _on_shot(idx, placed):
                    if only_screens is not None and idx not in only_screens:
                        return
                    screen.sync(placed)
                    raw = vfb.capture_frame(screen)
                    save_bgra_png(os.path.join(out_dir, "%02d.png" % idx), raw, WIDTH, HEIGHT)
                    saved[0] += 1

                total = make_preview.walk_preview_screens(lang, theme_name=theme_name, on_shot=_on_shot)
                print("LVGL %s [%s]: %d/%d screens -> %s" % (lang, theme_name, saved[0], total, out_dir),
                      flush=True)
    finally:
        screen.close()


if __name__ == "__main__":
    main()
