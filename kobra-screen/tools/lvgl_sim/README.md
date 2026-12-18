# Virtual LVGL 9 Simulator (`lvgl_sim`)

Renders all 55 `kobra-screen` preview screens through the **real** Rinkhals ARM uclibc Python 3.11 and **real** `lvgl-arm-linux-uclibc.so` (LVGL 9) on a desktop Linux machine via `qemu-arm-static`, and compares every screen pixel-for-pixel against the Pillow reference (`render_pil.py`).

## Requirements

- `qemu-arm-static` (or `qemu-arm`)
- `unzip`, `tar` (and `curl` only when using `--download`)
- Host Python 3 with Pillow (`PIL`)

## One-time setup

Extracts the pinned Rinkhals `20261203_01` SWU into the gitignored `.cache/` directory:
- URL: `https://github.com/rinkhals-community/Rinkhals/releases/download/20261203_01/update-k2p-k3.swu`
- SHA-256: `674aa77ab651b5848783f82132430aa054c1135266d5bb4eb9419eb92686b270`

```sh
# Point at a local SWU (CLI flag or RINKHALS_SWU / OPEN_KOBRA_RINKHALS_SWU env var):
kobra-screen/tools/lvgl_sim/setup_cache.sh --swu /path/to/update-k2p-k3.swu
# Or download automatically and verify SHA-256:
kobra-screen/tools/lvgl_sim/setup_cache.sh --download
```

## Usage

Render and compare a single theme/language (fast iteration):

```sh
cd kobra-screen
python3 tools/lvgl_sim/compare.py --themes clean_dark --langs tr
```

Render and compare all 3 themes x 3 languages (55 screens each):

```sh
cd kobra-screen
python3 tools/lvgl_sim/compare.py
```

Outputs are written under `kobra-screen/preview/` (gitignored):
- `preview/pages_<theme>_<lang>/NN.png` — Pillow reference (272x480)
- `preview/lvgl_<theme>_<lang>/NN.png` — Real LVGL 9 output (272x480)
- `preview/compare_<theme>_<lang>.png` — Side-by-side contact sheet (left: PIL, right: LVGL, bottom: 3x diff heatmap)

## How it works

1. `render_arm.py` runs inside `qemu-arm-static -L .cache/rinkhals/rinkhals` using the printer's own ARM uclibc Python 3.11 and `lvgl-arm-linux-uclibc.so`.
2. It patches `lv.linux_fbdev_create` / `lv.linux_fbdev_set_file` to return an in-memory `480x272` `XRGB8888` `DISPLAY_RENDER_MODE.PARTIAL` display with a direct CFFI `flush_cb` that captures the rotated `272x480` portrait framebuffer (identical to the Kobra 3 panel + `tools/screenshot.sh`).
3. The unmodified `LvglScreen` (`render_lvgl.py` + `lvgl_widgets.py`) renders every screen from `make_preview.walk_preview_screens`.
4. `compare.py` computes per-screen MAE, RMSE, differing pixel percentage (`channel_tol=24` to ignore TinyTTF vs FreeType subpixel AA fringes, plus `big_diff_pct` at `>60` for structural/color mismatches) and builds the visual comparison sheets.
