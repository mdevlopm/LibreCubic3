#!/usr/bin/env python3
"""Render every screen against the fake Moonraker into preview/sheet*.png for both themes."""

import os
import sys
import tempfile

from fake_moonraker import FakePrinter, FakeWifiManager, serve
from kobra_screen import i18n, theme
from kobra_screen.app import App
from kobra_screen.moonraker import Moonraker
from kobra_screen.widgets import HEIGHT, WIDTH

COLUMNS = 5


def walk_preview_screens(lang, theme_name=None, on_shot=None):
    """Run all preview screen scenarios and call `on_shot(index, placed)` for each."""
    chosen_theme = theme.normalize_theme(theme_name) if theme_name else theme.DEFAULT_THEME
    printer = FakePrinter()
    httpd = serve(printer, simulate=False)
    tmp_home = tempfile.TemporaryDirectory()
    try:
        app = App(
            Moonraker("127.0.0.1", httpd.server_address[1]),
            wifi=FakeWifiManager(),
            lang=lang,
            rinkhals_home=tmp_home.name,
            theme_name=chosen_theme,
        )
        app.extrusion_lock = False
        count = [0]

        def t(text):
            return i18n.tr(text, lang)

        def shot():
            app.notify("", 0)
            app.refresh()
            count[0] += 1
            if on_shot is not None:
                on_shot(count[0], app.layout())

        def press(*texts):
            for text in texts:
                assert app.press(t(text)), "%s: %r" % (lang, text)
            app.refresh()

        def ticks(num):
            for _ in range(num):
                printer.tick()

        app.refresh()
        shot()                                                   # 1  home, idle
        press("Yazdır"); shot()                                  # 2  files
        press("kutu_08.gcode"); shot()                           # 3  file details
        app.open("tool_map", "kutu_08.gcode"); shot()            # 4  ACE slot mapping
        app.back()
        printer.status["extruder"]["target"] = 210.0
        printer.status["heater_bed"]["target"] = 60.0
        ticks(12)
        press("Yazdır"); ticks(17); shot()                       # 5  home, printing
        press("Baskı ayarı", "Sport"); shot()                    # 6  tune
        press("Nesneler"); shot()                                # 7  print objects (exclude_object)
        app.back()
        app.back()
        press("Kontrol"); shot()                                 # 8  control: heat
        press("Ayrıntı"); shot()                                 # 9  heat chart detail
        app.back()
        app.press("210°C"); press("2", "3"); shot()              # 10 keypad
        press("Vazgeç")
        printer.status["extruder"]["target"] = 0.0
        printer.status["heater_bed"]["target"] = 0.0
        printer.status["print_stats"]["state"] = "standby"       # while printing it asks something else
        app.refresh()
        press("PLA"); shot()                                     # 11 "start heating?" confirmation
        press("Vazgeç")
        printer.status["extruder"]["target"] = 210.0
        printer.status["heater_bed"]["target"] = 60.0
        app.refresh()
        press("Hareket"); app.press("", icon="home"); shot()     # 12 control: move (homed)
        press("Diğer"); shot()                                   # 13 control: lights, fan, extruder
        press("Filament"); shot()                                # 14 filament: slots
        press("Kurutma"); shot()                                 # 15 filament: dryer
        assert app.press(t("PLA"))
        app.refresh()
        shot()                                                   # 16 drying
        press("Yuvalar")
        press("PETG"); shot()                                    # 17 slot page
        app.open("spool", 1); press("1000 g"); shot()            # 18 spool remaining page
        app.back()
        press("Ayrıntı"); shot()                                 # 19 slot detail page (manual feed)
        app.back()
        app.back()
        press("ACE Pro ayarları"); shot()                        # 20 ace: status
        press("Özellik"); shot()                                 # 21 ace: features
        press("İşlem"); shot()                                   # 22 ace: ops
        app.back()
        app.log_event("Klipper hatası örnek kaydı", severity="error", source="klipper")
        app.log_event("Baskı tamamlandı", severity="ok", source="notify")
        press("Ayarlar"); shot()                                 # 23 settings (grouped list)
        press("Yazıcı"); shot()                                  # 24 settings > printer (Z-offset, locks)
        app.back()
        printer.config_files["printer_mutable.cfg"] = (
            '{"bed_mesh default": {"min_x": "15", "max_x": "240", "min_y": "15", "max_y": "235", '
            '"x_count": "5", "y_count": "5", "points": '
            '"-1.406000, -1.440500, -1.460000, -1.507000, -1.678000\\n'
            '-0.671500, -0.702500, -0.707500, -0.711000, -0.899500\\n'
            '-0.026500, -0.012000, -0.046500, -0.112000, -0.367000\\n'
            '0.539500, 0.467500, 0.429000, 0.339000, 0.160500\\n'
            '0.970000, 0.882000, 0.817000, 0.699000, 0.638500"}}'
        ).encode("utf-8")
        press("Kalibrasyon"); shot()                             # 25 settings > calibration
        press("Tabla haritası"); shot()                          # 26 bed mesh: badge + 3D surface
        app.bed_mesh_drag(35.0, 50.0, final=True); shot()        # 27 the same surface after a finger drag
        press("Yeniden ölç"); shot()                             # 28 re-measure: confirmation first
        press("Vazgeç")
        app.back()
        press("Yazıcı kalibrasyonu"); shot()                     # 29 automatic calibration: choose the steps
        press("Hepsini başlat"); shot()                          # 30 confirmation before anything heats
        press("Vazgeç")
        app.back()
        app.back()
        press("Ekran"); shot()                                   # 31 settings > screen
        press("Parlaklık ve uyku"); shot()                       # 32 brightness and sleep
        app.back()
        press("Tema"); shot()                                    # 33 theme picker
        app.back()
        press("Ses"); shot()                                     # 34 sound
        app.back()
        press("Dil / Language"); shot()                          # 35 language picker
        app.back()
        press("Ekranı kalibre et"); shot()                       # 36 touch calibration intro
        press("Kalibrasyonu başlat"); shot()                     # 37 touch calibration corner 1/4
        for rx, ry in ((401, 210), (401, 49), (83, 210), (83, 49)):
            app.record_calibration_tap(rx, ry)
        shot()                                                   # 38 touch calibration centre verify
        app.record_calibration_verify(136, 240); shot()          # 39 touch calibration confirm (15 s)
        press("Vazgeç")
        app.back()
        press("Wi-Fi"); shot()                                   # 40 wifi list
        press("Ev_5G", "a", "b", "c"); shot()                    # 41 qwerty keyboard
        press("Vazgeç")
        press("AtolyeWiFi"); shot()                              # 42 wifi network detail
        app.back()
        app.back()
        press("Bakım ve geçmiş"); shot()                         # 43 settings > maintenance and history
        press("Baskı geçmişi"); shot()                           # 44 history list + totals
        app.open("history_detail", printer.history_jobs[0]["job_id"]); shot()  # 45 history detail
        app.back()
        app.back()
        press("Olay geçmişi"); shot()                            # 46 event log
        app.back()
        press("Bakım"); shot()                                   # 47 maintenance reminders
        app.back()
        press("Cold pull", "PLA", "İleri"); ticks(9); shot()     # 48 cold pull wizard: heating
        app.end_wizard(cancelled=True)
        app.back()
        press("Gelişmiş"); shot()                                # 49 settings > advanced
        press("Sınırlar"); shot()                                # 50 limits: categories
        press("Sıcaklık"); shot()                                # 51 limits: one category
        app.back()
        app.back()
        app.refresh_sysinfo = lambda: None                       # the fake Moonraker has no proc_stats
        app.sysinfo = {"cpu": 41.0, "uptime": 9645, "cpu_temp": None, "mem_total_kb": 217876, "mem_used_kb": 111580,
                       "screen_cpu": 9.6, "screen_rss_kb": 36572, "klipper_cpu": 5.2, "moonraker_cpu": 14.8,
                       "moonraker_mem": "51000 kB",
                       "mcus": [{"label": "Ana kart", "load": 1.0, "rtt_ms": 1.0, "retransmit": 9, "invalid": 0},
                                {"label": "Nozul kartı", "load": 0.9, "rtt_ms": 1.2, "retransmit": 9, "invalid": 0}]}
        press("Sistem izleme"); shot()                           # 52 system monitor
        app.back()
        app.back()
        press("Sistem"); shot()                                  # 53 system: versions, restart, E-stop
        press("Güncelleme"); shot()                              # 54 updates
        app.back()
        assert app.press("", icon="stop"); shot()                # 55 E-stop confirmation
        press("Vazgeç")
        app.back()
        # Plotter mode screens (56..79)
        app.select_tab("home")
        app.plot_open(); shot()                                  # 56 plotter: prep
        app.open("plot_settings"); shot()                        # 57 plotter: settings
        app.back()
        app.plot_active = True
        app.plot_pen_fitted = True
        app._plot_synced = True  # staged screens: no Klipper sync that would jump back to step 1
        app.plot_step = "home"
        app.plot_homing = True; shot()                           # 58 plotter: homing
        app.plot_homing = False
        app.plot_step = "pen"; shot()                            # 59 plotter: paper & pen
        app.plot_step = "zero"; shot()                           # 60 plotter: pen zero
        app.plot_step = "file"; shot()                           # 61 plotter: file list
        app.plot_src_path = "logo.gcode"
        app.plot_dst_rel = "plotter-hazir/logo_demo.gcode"
        app.plot_result = {
            "corners": [[20.0, 30.0], [120.0, 30.0], [120.0, 110.0], [20.0, 110.0]], "width": 100.0, "height": 80.0,
            "seconds": 95.0, "strokes": 12, "pen_changes": 1, "draw_mm": 450.0, "travel_mm": 120.0,
        }
        printer.status["gcode_macro _OK_PLOT"]["zero_valid"] = 1
        app.plot_step = "frame"; shot()                          # 62 plotter: frame
        app.plot_step = "run"
        printer.status["print_stats"].update(state="paused", filename="plotter-hazir/logo_demo.gcode", print_duration=35.0)
        printer.status["virtual_sdcard"]["progress"] = 0.42
        shot()                                                   # 63 plotter: paused drawing
        printer.status["print_stats"]["state"] = "complete"
        app.plot_step = "done"; shot()                           # 64 plotter: done
        printer.status["print_stats"]["state"] = "standby"
        # Measuring where the pen is (65..70)
        printer.status["toolhead"]["homed_axes"] = "xyz"
        app.plot_step = "mark"; shot()                           # 65 pen position: draw a +
        app.plot_step = "unpen"; shot()                          # 66 pen position: remove the pen
        press("Kalemi çıkardım"); shot()                         # 67 pen position: are you sure
        press("Vazgeç")
        app.plot_pen_fitted = False
        app.plot_step = "lower"; shot()                          # 68 pen position: nozzle comes down
        app.plot_step = "align"; shot()                          # 69 pen position: arrows
        app.plot_pen_fitted = True
        app.plot_offset_note = (23.4, -17.8)
        app.plot_step = "pen"; shot()                            # 70 pen position: put the pen back
        app.plot_offset_note = None
        app.plot_step = "area"; shot()                           # 71 A4 sheet: right front corner
        app.plot_paper_page = 2; shot()                          # 72 A4 sheet: rear end of the right edge
        app.plot_paper_page = 3
        app._plot_paper_new = (-8.0, 60.0, -1.5), False; shot()  # 73 A4 sheet: found, a little beside the table
        app._plot_paper_new = None
        printer.status["gcode_macro _OK_PLOT"]["zero_valid"] = 0
        app.plot_result.update(width=277.0, height=190.0, turned=True, shift=46.5, scale=0.79)
        app.plot_step = "frame"; shot()                          # 74 plotter: frame with every line it can have
        printer.status["gcode_macro _OK_PLOT"]["zero_valid"] = 1
        # Shelf in front of the table (75..79)
        app.plot_front = True
        app.plot_step, app.plot_paper_page = "area", 1; shot()   # 75 front shelf: right front corner or only the edge
        app.plot_step = "pen"; shot()                            # 76 front shelf: where shelf, board and paper go
        app.plot_paper_mode, app.plot_paper = "shown", (-8.0, -20.5, 0.0); shot()  # 77 the same with a shown sheet
        app.plot_request_exit(); shot()                          # 78 front shelf: leave only without it
        app.modal = None
        app.plot_pen_fitted = False
        app.plot_step = "prep"; shot()                           # 79 front shelf: homing needs a clear table
        app.plot_front = False
        app.plot_paper_mode, app.plot_paper = "", None
        app.plot_active = False
        app.plot_pen_fitted = False
        return count[0]
    finally:
        theme.apply_theme(theme.DEFAULT_THEME)
        httpd.shutdown()
        httpd.server_close()
        tmp_home.cleanup()


def render_sheet(lang, out_path, pages_dir=None, theme_name=None, extra_out_paths=()):
    from PIL import Image
    from kobra_screen.render_pil import render

    chosen_theme = theme.normalize_theme(theme_name) if theme_name else theme.DEFAULT_THEME
    shots = []
    walk_preview_screens(lang, theme_name=chosen_theme, on_shot=lambda _idx, placed: shots.append(render(placed)))
    rows = -(-len(shots) // COLUMNS)
    sheet = Image.new("RGB", (COLUMNS * (WIDTH + 10) + 10, rows * (HEIGHT + 10) + 10), (70, 70, 74))
    for i, image in enumerate(shots):
        sheet.paste(image, (10 + (i % COLUMNS) * (WIDTH + 10), 10 + (i // COLUMNS) * (HEIGHT + 10)))
    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    sheet.save(out_path)
    for extra_path in extra_out_paths:
        os.makedirs(os.path.dirname(extra_path) or ".", exist_ok=True)
        sheet.save(extra_path)
    if pages_dir:
        os.makedirs(pages_dir, exist_ok=True)
        for i, image in enumerate(shots):
            image.save(os.path.join(pages_dir, "%02d.png" % (i + 1)), optimize=True)
    print("%s [%s]: %d ekran -> %s" % (lang, chosen_theme, len(shots), out_path))


def contact_sheet(directory, out_path, columns=5):
    """All PNGs of `directory` side by side in one picture (stale sheets cannot outlive their screens)."""
    from PIL import Image

    names = sorted(name for name in os.listdir(directory) if name.endswith(".png"))
    images = [Image.open(os.path.join(directory, name)) for name in names]
    rows = -(-len(images) // columns)
    sheet = Image.new("RGB", (columns * (WIDTH + 8) + 8, rows * (HEIGHT + 8) + 8), (70, 70, 74))
    for i, image in enumerate(images):
        sheet.paste(image, (8 + (i % columns) * (WIDTH + 8), 8 + (i // columns) * (HEIGHT + 8)))
    sheet.save(out_path)


def render_calibration(lang, out_dir, theme_name=None):
    """Home, Settings and every state of Settings > Yazıcı kalibrasyonu as separate PNGs in `out_dir`."""
    from kobra_screen.render_pil import render

    chosen_theme = theme.normalize_theme(theme_name) if theme_name else theme.DEFAULT_THEME
    printer = FakePrinter()
    httpd = serve(printer, simulate=False)
    tmp_home = tempfile.TemporaryDirectory()
    held = []  # the long macro runs on its own thread on the printer; here it ends when this script says so
    clock = [1000.0]
    try:
        app = App(
            Moonraker("127.0.0.1", httpd.server_address[1]),
            wifi=FakeWifiManager(),
            lang=lang,
            rinkhals_home=tmp_home.name,
            theme_name=chosen_theme,
            run_urgent=held.append,
            clock_fn=lambda: clock[0],
        )
        app.extrusion_lock = False
        os.makedirs(out_dir, exist_ok=True)
        saved = []

        def shot(name):
            app.notify("", 0)
            app.refresh()
            path = os.path.join(out_dir, name + ".png")
            render(app.layout()).save(path)
            saved.append(path)

        def press(*texts):
            for text in texts:
                assert app.press(i18n.tr(text, lang)), "%s: %r" % (lang, text)
            app.refresh()

        app.refresh()
        shot("01-home")
        press("Ayarlar"); shot("02-settings")
        press("Kalibrasyon"); shot("02b-calibration-group")
        press("Yazıcı kalibrasyonu"); shot("03-calibration-select")
        press("Hepsini başlat"); shot("04-calibration-confirm")
        press("Başlat")
        printer.status["extruder"].update(target=230.0, temperature=150.0)
        clock[0] += 95
        shot("05-calibration-running-pid")
        printer.status["extruder"].update(target=0.0, temperature=24.0)
        printer.status["heater_bed"].update(target=60.0, temperature=60.0)
        printer.respond("// OK_CAL_MESH: probing")
        clock[0] += 1500
        app.refresh()
        clock[0] += 3
        app.refresh()
        shot("06-calibration-running-mesh")
        press("Durdur"); shot("07-calibration-stop-confirm")
        press("Devam")
        held.pop(0)()
        shot("08-calibration-done")
        press("Bitir")
        app.select_tab("settings")
        press("Kalibrasyon", "Yazıcı kalibrasyonu")
        printer.save_on_finish = False  # a macro that leaves SAVE_CONFIG to the caller: the "Kaydet" screen
        app.cal_start(("pid_nozzle",))
        held.pop(0)()
        shot("09-calibration-done-unsaved")
        press("Sonra")
        printer.cal_macros = []
        app.state.settings = {}
        app.select_tab("settings")
        press("Kalibrasyon")
        shot("10-settings-no-macros")
        print("%s [%s]: %d Kalibrasyon ekranı -> %s" % (lang, chosen_theme, len(saved), out_dir))
    finally:
        theme.apply_theme(theme.DEFAULT_THEME)
        httpd.shutdown()
        httpd.server_close()
        tmp_home.cleanup()


def main():
    if "--calibration" in sys.argv[1:]:
        for lang in i18n.language_codes():
            render_calibration(lang, "preview/calibration_" + lang)
            contact_sheet("preview/calibration_" + lang, "preview/calibration_%s_sheet.png" % lang)
        return
    # One contact sheet per theme and language: preview/sheet_<theme>_<lang>.png.
    # --pages also writes every screen as its own PNG (preview/pages_<theme>_<lang>/NN.png).
    pages = "--pages" in sys.argv[1:]
    for theme_name in theme.theme_codes():
        for lang in i18n.language_codes():
            render_sheet(
                lang, "preview/sheet_%s_%s.png" % (theme_name, lang),
                "preview/pages_%s_%s" % (theme_name, lang) if pages else None,
                theme_name=theme_name,
            )


if __name__ == "__main__":
    main()
