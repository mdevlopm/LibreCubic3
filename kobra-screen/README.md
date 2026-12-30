# kobra-screen

A Moonraker-based touchscreen UI for the Anycubic Kobra 3 (272×480 portrait touchscreen) and the ACE Pro. On the printer it runs as a Rinkhals app (`app.sh` + `app.json`); on a development computer the same screen tree is rendered to pixel-exact PNG previews with Pillow and exercised by unit tests.

Normally it is installed by the LibreCubic3 USB package (see the [main README](../README.md)) and enabled under **Settings → Rinkhals → Manage apps**.

## Runtime architecture (Kobra 3 / Rinkhals)

- **Interpreter and LVGL binding:** Rinkhals' built-in CPython 3.11 (`/useremain/rinkhals/.current/usr/bin/python3`) and the CFFI-based LVGL 9 binding used by the Rinkhals UI (`/useremain/rinkhals/.current/opt/rinkhals/ui/lvgl/__init__.py` + `lvgl-arm-linux-uclibc.so`), in one process (`python3 -m kobra_screen`).
- **Display and touch:** `/dev/fb0` (`lv.DISPLAY_ROTATION._270`, 130 DPI) and `/dev/input/event0` (`lv.evdev_grab_device`, calibration `(25, 235, 460, 25)`). The backlight (`/sys/class/backlight/backlight/brightness`) wakes on touch.
- **Open mode and screen ownership:**
  - kobra-screen runs in **open mode** (vanilla-klipper + kobra-screen). On start the stock `K3SysUi` process is stopped completely with `SIGTERM`/`SIGKILL` (not `SIGSTOP`).
  - If `rinkhals-ui.py` is opened, the touch grab and draw loop are released; when it closes, `K3SysUi` is stopped again and the screen is taken back.
  - After `K3SysUi` stops, the `app.sh` supervisor and `kobra_screen/network.py` keep `wlan0`, `wpa_supplicant` and `udhcpc` up and reconnect when the link drops.
  - If kobra-screen fails to start or crashes repeatedly, the supervisor disables both kobra-screen and vanilla-klipper and restarts `K3SysUi`, so the next boot is guaranteed to be **stock mode**. While a print is running or paused it does not do this: the print goes on and the screen is started again.
  - **Settings → Return to stock** (also on the "no connection" screen) asks for confirmation, disables kobra-screen and vanilla-klipper and reboots into stock mode (`gklib` + `K3SysUi`).

## Package layout

| File | Role |
|---|---|
| `kobra_screen/moonraker.py` | Moonraker HTTP client based on `urllib.request` |
| `kobra_screen/network.py` | Wi-Fi management via `wpa_supplicant` / `wpa_cli` / `udhcpc`, `.bak` backup and link watchdog |
| `kobra_screen/touch_cal.py` | Touch calibration math, raw `/dev/input/event0` reader, `.config` storage |
| `kobra_screen/i18n.py`, `lang_en.py`, `lang_tr.py`, `lang_de.py` | Translation layer (English, Turkish, German), persistent `language` setting, language file discovery |
| `kobra_screen/app.py` | Main application facade (`App`, navigation, frame) |
| `kobra_screen/app_models.py` | Shared constants, data classes (`Keypad`, `Confirm`, `Keyboard`, `TouchCalibration`, `State`) and `disable_rinkhals_app` |
| `kobra_screen/app_settings.py`, `app_spools.py`, `app_polling.py`, `app_ace.py`, `app_system.py`, `gcode_safety.py`, `app_touch_cal.py` | `App` mixins: settings/power/events/beeper, maintenance/updates/spools, Moonraker polling/cache, ACE Pro state, limits/system/Wi-Fi, G-code safety locks, touch calibration |
| `kobra_screen/screens.py` and `screens_*.py` | The 4 main sections (`TABS`: Home, Control, Filament, Settings) and sub-pages (`PAGES`); `screens_menus.py` holds the grouped Settings lists |
| `kobra_screen/calibration.py`, `app_calibration.py`, `screens_calibration.py` | Settings → Calibration → Printer calibration: step selection, run state machine driven by the `OK_CAL_*` macros' console lines, result summary |
| `kobra_screen/theme.py` | Dark (default), light and classic themes: colours and styles only, the layout is the same |
| `kobra_screen/usb_files.py` | USB stick file browser: copy to the printer, print, delete |
| `kobra_screen/sysinfo.py` | Settings → Advanced → System monitor: host CPU/memory (Moonraker `proc_stats`), CPU share of the screen, Klipper and Moonraker, MCU load |
| `kobra_screen/limits.py` | `open_kobra_limits.cfg` parser/writer and safety validation |
| `kobra_screen/wizards.py` | Step-by-step wizards (cold pull, load/unload, nozzle cleaning, LeviQ, Z-offset, PID, input shaper) |
| `kobra_screen/widgets.py` | 272×480 layout engine and widgets (`Row`, `Col`, `Card`, `Button`, `Label`, `Bar`, `Ring`, `Picture`) |
| `kobra_screen/render_lvgl.py`, `lvgl_sys.py`, `lvgl_widgets.py` | On-printer LVGL 9 renderer, freeze watchdog, touch/backlight/evdev helpers |
| `kobra_screen/touch_diag.py` | `touch-diag` / `touch-raw` diagnostics (`python3 -m kobra_screen.render_lvgl touch-diag`) |
| `kobra_screen/render_pil.py` | Pillow PNG preview renderer for computers (not loaded on the printer) |
| `app.sh`, `app.json` | Rinkhals app lifecycle (`status`, `start`, `stop`, `trial`, `disable`, `version`), crash supervisor and settings schema |
| `fake_moonraker.py` | Fake Klipper + ACE Pro + LeviQ3 Moonraker server and fake Wi-Fi manager |
| `tests/test_*.py` | Unit tests: HTTP, layout (text fit in all languages and themes), i18n, Wi-Fi/mode switching and a strict LVGL 9 contract (`StrictFakeLvgl`) |

## Running and testing on a computer

```sh
# Unit tests (fake Moonraker + strict LVGL 9 binding checks; needs Pillow)
python3 -m unittest

# Summary sheets of every screen for each theme and language: preview/sheet_<theme>_<lang>.png
# (--pages also writes each screen as preview/pages_<theme>_<lang>/NN.png)
python3 make_preview.py

# Printer calibration screens: preview/calibration_<lang>_sheet.png
python3 make_preview.py --calibration

# Save one screen as PNG against the fake Moonraker
python3 fake_moonraker.py &
python3 -m kobra_screen --port 7125 --preview out.png --tab filament --lang en
```

To see the real on-printer LVGL rendering on a computer (ARM LVGL under `qemu-arm-static`, compared pixel by pixel with the Pillow previews) see [tools/lvgl_sim](tools/lvgl_sim/README.md).

Text-fit tests need the printer's UI font `AlibabaSans-Regular.ttf` (not included; see the main README). Without it they are skipped.

## Screen layout

Four sections, one main action per screen, touch targets of at least 44 px and a single accent colour:

| Section | Contents |
|---|---|
| **Home** | Idle: status, nozzle/bed temperatures, the four ACE slots, a large **Print** button. Printing: preview, progress, time left, layer, temperatures, Pause / Stop / Print tune (speed, flow, Z fine-tune, fan, objects). |
| **Control** | *Heat* (nozzle, bed, preheat presets, chart) · *Move* (axes, home, motors off) · *Other* (lights, part fan, extruder). |
| **Filament** | *Slots* (ACE slots, external spool, manual load/unload, ACE settings) · *Drying* (5 presets, custom, stop). |
| **Settings** | Printer · Calibration · Wi-Fi · Screen (brightness, theme, language, sound, touch calibration) · Maintenance and history · Advanced (limits, system monitor) · System (updates, restarts, back to stock, emergency stop). |

The emergency stop is a small button in every page's title bar; it turns red while printing, heating, drying or calibrating.

## Printer calibration

Settings → Calibration → Printer calibration calls the open-kobra macros on the printer: `OK_FULL_CALIBRATION` (several steps, saved once at the end), or one of `OK_CAL_PID_NOZZLE`, `OK_CAL_PID_BED`, `OK_CAL_ZOFFSET`, `OK_CAL_MESH`, `OK_CAL_SHAPER`. `OK_CAL_FLOW` prints a pressure-advance test tower; it does not measure anything, you read the best height yourself. A calibration cannot start while printing, while another wizard or calibration runs, or while the heating lock is on. **Cancel** sends an emergency stop after a confirmation, because Klipper cannot stop a running macro. If a run fails the screen offers **Turn heaters off**.

## Plotter mode

`plot_convert.py` (runs as its own process with `nice -n 19`; turns Inkscape/LightBurn G-code into files in `plotter-hazir/`, the last 5 are kept), `app_plotter.py` (state machine, settings) and `screens_plotter.py` (pages).

- Steps of the `plotter` page: `prep`, `home`, `pen`, `zero`, `area` (place of the A4 sheet from two points of its right edge), `mark`/`unpen`/`lower`/`align` (optional: measure the pen position), `file`, `frame`, `run`, `done`. `plot_settings` holds lift, speeds, pen X/Y, front shelf, paper place and placement.
- While the mode is on, 3D printing, heating, filament, calibration and plain `G28` buttons are disabled.
- Keys in `kobra-screen.config`: `plot_active`, `plot_pen_fitted`, `plot_offset_x` (`48.0`), `plot_offset_y` (`-56.0`), `plot_offset_measured`, `plot_lift` (`3.0`), `plot_draw_speed` (`50.0`), `plot_travel_speed` (`150.0`), `plot_placement` (`"page"` / `"center"`), `plot_front` (`false`), `plot_paper_mode` (`""` not asked yet / `"shown"` / `"corner"` skipped), `plot_paper` (front left corner and angle of the sheet, `[x, y, degrees]`, nozzle coordinates), `plot_paper_edge` (`true`: only the edge was shown). Without `plot_paper_mode` the file is from 0.3.13 or older.

## Settings

The Moonraker host and port and the UI language (`language`: `"en"` / `"tr"` / `"de"`) and theme (`theme`: `clean_dark` / `light` / `classic`) can be changed in the Rinkhals app settings, on the screen under **Settings → Screen**, or in `/useremain/home/rinkhals/apps/kobra-screen.config`.

## Adding a language

Create `kobra_screen/lang_<code>.py` (e.g. `lang_de.py`) defining `CODE`, `NAME`, `STRINGS` (source string → translation) and optionally `ERROR_PATTERNS`. The UI source strings are Turkish; use `lang_en.py` as the reference for the keys. `kobra_screen/i18n.py` discovers `lang_*.py` modules at start-up; the new language appears in the language list and is packaged automatically by `open-kobra/build.sh`.
