"""Behavior, safety, subprocess, i18n and 272x480 layout tests for Plotter mode (Task C)."""

import json
import math
import os
import sys
import tempfile
import unittest
from unittest import mock

from fake_moonraker import FakePrinter, FakeWifiManager, serve
from kobra_screen import i18n, render_pil, screens, usb_files
from kobra_screen.app import App
from kobra_screen.moonraker import Moonraker, MoonrakerError
from kobra_screen.widgets import Button, Label
from test_t1_features import _assert_layout_fits


FAKE_CONVERTER_SCRIPT = """
import json, os, sys, time

src, dst, payload_raw = sys.argv[1], sys.argv[2], sys.argv[3]
payload = json.loads(payload_raw)
mode = os.environ.get("FAKE_PLOT_MODE", "ok")
log_path = os.environ.get("FAKE_PLOT_LOG", "")
if log_path:
    with open(log_path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"src": src, "dst": dst, "payload": payload}) + "\\n")

if mode == "sleep":
    time.sleep(5.0)
    sys.exit(0)
if mode == "crash":
    sys.stderr.write("boom\\n")
    sys.exit(1)
if mode == "bad_json":
    print("not-json")
    sys.exit(0)
if mode.startswith("error:"):
    code = mode.split(":", 1)[1]
    info = {"width": 265.0, "height": 180.0, "max_width": 240.0, "max_height": 240.0} if code == "too_big" else {}
    print(json.dumps({"error": code, "info": info}))
    sys.exit(2)

os.makedirs(os.path.dirname(dst), exist_ok=True)
with open(dst, "w", encoding="utf-8") as fh:
    fh.write("_OK_PLOT_START LIFT=%s\\nG0 Z3\\nG1 X10 Y10 F3000\\n_OK_PLOT_END\\n" % payload["settings"]["lift"])
print(json.dumps({
    "min": [20.0, 30.0],
    "max": [120.0, 110.0],
    "width": 100.0,
    "height": 80.0,
    "seconds": 95.0,
    "strokes": 12,
    "pen_changes": 1,
    "draw_mm": 450.0,
    "travel_mm": 120.0,
}))
sys.exit(0)
"""


class PlotterTestCase(unittest.TestCase):
    def setUp(self):
        self.printer = FakePrinter()
        self.httpd = serve(self.printer, simulate=False)
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.gcodes_dir = os.path.join(self.tmp.name, "gcodes")
        os.makedirs(self.gcodes_dir, exist_ok=True)
        self.printer.base_settings["virtual_sdcard"] = {"path": self.gcodes_dir}
        self.printer.settings["virtual_sdcard"] = {"path": self.gcodes_dir}
        self.printer.files = [
            {"path": "logo.gcode", "modified": 1763210000, "size": 512},
            {"path": "yildiz.nc", "modified": 1763209000, "size": 420},
            {"path": "plotter-hazir/logo_abc123.gcode", "modified": 1763211000, "size": 800},
            {"path": "kutu_08.gcode", "modified": 1763208000, "size": 9000},
        ]
        for name in ("logo.gcode", "yildiz.nc", "kutu_08.gcode"):
            with open(os.path.join(self.gcodes_dir, name), "w", encoding="utf-8") as fh:
                fh.write("G21\nG0 Z5\nG1 Z-0.1\nG1 X10 Y10\nG0 Z5\n")
        self.fake_script = os.path.join(self.tmp.name, "fake_plot_convert.py")
        with open(self.fake_script, "w", encoding="utf-8") as fh:
            fh.write(FAKE_CONVERTER_SCRIPT)
        self.conv_log = os.path.join(self.tmp.name, "conv.log")
        self.app = self.make_app()

    def make_app(self, measured=True, area="corner", **kwargs):
        """measured=False: a pen whose X/Y position was never measured (the screen then offers to)."""
        kwargs.setdefault("lang", "tr")
        kwargs.setdefault("rinkhals_home", os.path.join(self.tmp.name, "rh"))
        kwargs.setdefault("cache_dir", os.path.join(self.tmp.name, "cache"))
        app = App(
            Moonraker("127.0.0.1", self.httpd.server_address[1]),
            wifi=FakeWifiManager(),
            **kwargs,
        )
        app._plot_convert_cmd = lambda src, dst, payload: [
            "nice", "-n", "19", sys.executable, self.fake_script, src, dst, payload
        ]
        if area is not None:  # None: whatever was saved ("" on a new screen, which then asks for the corners)
            app.plot_area_mode = area
        if measured:
            app.plot_offset_measured = True
            if app.plot_offset_x == 48.0:  # these tests count from 0/0
                app.plot_offset_x = app.plot_offset_y = 0.0
        app.refresh()
        return app

    def buttons(self, app=None):
        return {
            i.widget.text: i.widget
            for i in (app or self.app).layout()
            if isinstance(i.widget, Button) and i.widget.text
        }

    def texts(self, app=None):
        return [i.widget.text for i in (app or self.app).layout() if hasattr(i.widget, "text")]

    def config_path(self, app=None):
        a = app or self.app
        return i18n.resolve_persistent_config_path(
            rinkhals_home=a.rinkhals_home, app_name=a.app_name, config_path=a.config_path
        )


class PlotterFlowTests(PlotterTestCase):
    def test_full_step_sequence_and_commands(self):
        app = self.app
        self.assertIn("Plotter modu", self.buttons())
        self.assertTrue(app.press("Plotter modu"))
        self.assertEqual(app.pages[-1][0], "plotter")
        self.assertEqual(app.plot_step, "prep")

        # Step 1 -> 2 -> 3: prep -> home -> pen
        self.assertTrue(app.press("İleri"))
        self.assertEqual(app.plot_step, "pen")
        self.assertTrue(app.plot_active)
        self.assertTrue(app.plot_pen_fitted)
        joined = "\n".join(self.printer.gcodes)
        self.assertIn("OK_PLOT_MODE ENABLE=1", joined)
        self.assertIn("OK_PLOT_HOME", joined)
        self.assertIn("OK_PLOT_PEN FITTED=1", joined)

        # Step 3 -> 4: pen -> zero
        self.printer.gcodes.clear()
        self.assertTrue(app.press("İleri"))
        self.assertEqual(app.plot_step, "zero")
        self.assertTrue(any("OK_PLOT_GOTO_ZERO" in g for g in self.printer.gcodes))

        # Step 4: jog with 10 / 1 / 0.1 / 0.05 mm steps, then zero
        self.printer.gcodes.clear()
        self.assertTrue(app.press("0.05"))
        self.assertTrue(app.press("-0.05 mm"))
        self.assertTrue(any("OK_PLOT_JOG Z=-0.05" in g for g in self.printer.gcodes))
        self.printer.gcodes.clear()
        self.assertTrue(app.press("10"))
        self.assertTrue(app.press("+10 mm"))
        self.assertTrue(any("OK_PLOT_JOG Z=10" in g for g in self.printer.gcodes))
        self.printer.gcodes.clear()
        self.assertTrue(app.press("Kâğıda değdi"))
        self.assertTrue(any("OK_PLOT_ZERO" in g for g in self.printer.gcodes))
        self.assertEqual(app.plot_step, "file")

        # Step 5 -> 6: file -> frame (convert runs via subprocess)
        with mock.patch.dict(os.environ, {"FAKE_PLOT_MODE": "ok", "FAKE_PLOT_LOG": self.conv_log}):
            self.assertTrue(app.press("logo.gcode"))
        self.assertEqual(app.plot_step, "frame")
        self.assertIsNotNone(app.plot_result)
        self.assertEqual(app.plot_result["width"], 100.0)

        # Step 6: frame check
        self.printer.gcodes.clear()
        self.assertTrue(app.press("Çerçeveyi göster"))
        self.assertTrue(any(
            "OK_PLOT_FRAME XMIN=20.00 YMIN=30.00 XMAX=120.00 YMAX=110.00" in g
            for g in self.printer.gcodes
        ))

        # Step 6 -> 7: start drawing
        self.assertTrue(app.press("Çizimi başlat"))
        self.assertEqual(app.plot_step, "run")
        self.assertEqual(self.printer.status["print_stats"]["state"], "printing")
        self.assertTrue(self.printer.status["print_stats"]["filename"].startswith("plotter-hazir/"))

        # Step 7 -> 8: complete -> done
        self.printer.status["print_stats"]["state"] = "complete"
        app.refresh()
        self.assertEqual(app.plot_step, "done")

        # Done -> Yeni kâğıt -> Step 5 (file) without re-homing
        self.printer.gcodes.clear()
        self.assertTrue(app.press("Yeni kâğıt"))
        self.assertEqual(app.plot_step, "file")
        self.assertFalse(any("G28" in g or "OK_PLOT_HOME" in g for g in self.printer.gcodes))

        # Done -> Kalem değiştir -> Step 3 (pen) without re-homing
        app.plot_step = "done"
        self.printer.gcodes.clear()
        self.assertTrue(app.press("Kalem değiştir"))
        self.assertEqual(app.plot_step, "pen")
        self.assertTrue(any("OK_PLOT_PRESENT" in g for g in self.printer.gcodes))
        self.assertTrue(any("OK_PLOT_PEN FITTED=1" in g for g in self.printer.gcodes))
        self.assertFalse(any("G28" in g or "OK_PLOT_HOME" in g for g in self.printer.gcodes))

        # Exit asks to remove pen first, then clears mode
        self.printer.gcodes.clear()
        self.assertTrue(app.press("Plotterdan çık"))
        self.assertIsNotNone(app.modal)
        self.assertTrue(app.plot_active)
        self.assertTrue(app.press("Kalem çıkarıldı"))
        self.assertFalse(app.plot_active)
        self.assertFalse(app.plot_pen_fitted)
        joined = "\n".join(self.printer.gcodes)
        self.assertIn("OK_PLOT_PEN FITTED=0", joined)
        self.assertIn("OK_PLOT_MODE ENABLE=0", joined)

    def test_pen_fitted_persisted_to_disk_before_klipper_command(self):
        app = self.app
        seen_on_disk = []
        orig_gcode = app.client.gcode

        def spy_gcode(script, timeout=300):
            if "OK_PLOT_PEN FITTED=1" in script:
                with open(self.config_path(app), "r", encoding="utf-8") as fh:
                    saved = json.load(fh)
                seen_on_disk.append(bool(saved.get("plot_pen_fitted")))
            return orig_gcode(script, timeout=timeout)

        app.client.gcode = spy_gcode
        app.plot_open()
        self.assertTrue(app.press("İleri"))
        self.assertEqual(seen_on_disk, [True])

    def test_restart_app_sends_pen_fitted_and_returns_to_prep(self):
        app = self.app
        app.plot_open()
        self.assertTrue(app.press("İleri"))
        self.assertTrue(app.plot_pen_fitted)

        # Simulate power loss / Klipper restart + fresh App start
        self.printer.gcodes.clear()
        self.printer.status["toolhead"]["homed_axes"] = ""
        self.printer.status["gcode_macro _OK_PLOT"] = {
            "active": 0, "pen_fitted": 0, "zero_valid": 0, "mesh_ready": 0,
            "pen_z": 0.0, "offset_x": 0.0, "offset_y": 0.0, "lift": 3.0,
        }
        app2 = self.make_app()
        self.assertTrue(app2.plot_active)
        self.assertTrue(app2.plot_pen_fitted)
        self.assertEqual(app2.plot_step, "prep")
        self.assertTrue(
            any("OK_PLOT_MODE ENABLE=1" in g and "PEN=1" in g for g in self.printer.gcodes),
            self.printer.gcodes,
        )
        # Cannot home while pen is fitted
        app2.plot_open()
        self.printer.gcodes.clear()
        self.assertFalse(app2.plot_begin_home())
        self.assertEqual(self.printer.gcodes, [])
        # Must confirm pen removal first
        self.assertTrue(app2.press("Kalemi çıkardım"))
        self.assertFalse(app2.plot_pen_fitted)
        self.assertTrue(app2.press("İleri"))
        self.assertTrue(any("OK_PLOT_HOME" in g for g in self.printer.gcodes))

    def test_motors_off_returns_to_prep_and_keeps_pen_fitted(self):
        app = self.app
        app.plot_open()
        self.assertTrue(app.press("İleri"))  # -> pen, homed_axes == "xyz"
        self.assertTrue(app.press("İleri"))  # -> zero
        self.assertTrue(app.press("Kâğıda değdi"))  # -> file
        self.assertEqual(app.plot_step, "file")

        # Motors turn off (M84 / idle timeout)
        self.printer.status["toolhead"]["homed_axes"] = ""
        app.refresh()
        self.assertEqual(app.plot_step, "prep")
        self.assertTrue(app.plot_pen_fitted)
        self.assertTrue(app.plot_zero_lost)

    def test_klipper_restart_mid_draw_resyncs_pen_and_returns_to_prep(self):
        app = self.app
        app.plot_open()
        self.assertTrue(app.press("İleri"))
        self.assertTrue(app.press("İleri"))
        self.assertTrue(app.press("Kâğıda değdi"))
        with mock.patch.dict(os.environ, {"FAKE_PLOT_MODE": "ok"}):
            self.assertTrue(app.press("logo.gcode"))
        self.assertTrue(app.press("Çizimi başlat"))
        self.assertEqual(app.plot_step, "run")

        # Klipper restarts mid-draw
        self.printer.klippy = "startup"
        app.refresh()
        self.printer.gcodes.clear()
        self.printer.klippy = "ready"
        self.printer.status["print_stats"]["state"] = "standby"
        self.printer.status["toolhead"]["homed_axes"] = ""
        self.printer.status["gcode_macro _OK_PLOT"] = {
            "active": 0, "pen_fitted": 0, "zero_valid": 0, "mesh_ready": 0,
            "pen_z": 0.0, "offset_x": 0.0, "offset_y": 0.0, "lift": 3.0,
        }
        app.refresh()
        self.assertEqual(app.plot_step, "prep")
        self.assertTrue(app.plot_pen_fitted)
        self.assertTrue(any("OK_PLOT_MODE ENABLE=1" in g and "PEN=1" in g for g in self.printer.gcodes))
        self.assertFalse(app.gcode("G28"))

    def test_plot_settings_persist_and_sync_to_klipper(self):
        app = self.app
        app.plot_active = True
        self.printer.gcodes.clear()
        self.assertTrue(app.set_plot_setting("plot_lift", 4.5))
        self.assertTrue(app.set_plot_setting("plot_offset_x", 20.0))
        self.assertTrue(app.set_plot_setting("plot_offset_y", -15.0))
        self.assertTrue(app.set_plot_setting("plot_draw_speed", 40.0))
        self.assertTrue(app.set_plot_setting("plot_travel_speed", 120.0))
        self.assertTrue(app.set_plot_setting("plot_placement", "keep"))
        self.assertTrue(any("OFFSET_X=20.00" in g and "OFFSET_Y=-15.00" in g and "LIFT=4.50" in g for g in self.printer.gcodes))

        app2 = self.make_app()
        self.assertEqual(app2.plot_lift, 4.5)
        self.assertEqual(app2.plot_offset_x, 20.0)
        self.assertEqual(app2.plot_offset_y, -15.0)
        self.assertEqual(app2.plot_draw_speed, 40.0)
        self.assertEqual(app2.plot_travel_speed, 120.0)
        self.assertEqual(app2.plot_placement, "keep")

    def test_usb_ngc_converts_into_plotter_hazir(self):
        usb_dir = os.path.join(self.tmp.name, "usb2")
        os.makedirs(usb_dir, exist_ok=True)
        with open(os.path.join(usb_dir, "sekil.ngc"), "w", encoding="utf-8") as fh:
            fh.write("G21\nG0 Z5\nG1 Z0\nG1 X10 Y10\n")
        app = self.make_app(usb_root=usb_dir)
        app.refresh_plot_usb_files()
        with mock.patch.dict(os.environ, {"FAKE_PLOT_MODE": "ok"}):
            self.assertTrue(app.plot_convert_file("sekil.ngc", is_usb=True))
        self.assertEqual(app.plot_step, "frame")
        self.assertTrue(app.plot_dst_rel.startswith("plotter-hazir/sekil_"))
        self.assertTrue(os.path.isfile(os.path.join(self.gcodes_dir, app.plot_dst_rel)))


class PlotterSafetyLockTests(PlotterTestCase):
    def test_heating_and_extrusion_locks_do_not_block_plotting(self):
        app = self.app
        app.heating_lock = True
        app.extrusion_lock = True
        app.plot_open()
        self.assertTrue(app.press("İleri"))  # home -> pen
        self.assertEqual(app.plot_step, "pen")
        self.assertTrue(app.press("İleri"))  # -> zero
        self.assertTrue(app.press("-1 mm"))
        self.assertTrue(app.press("Kâğıda değdi"))
        with mock.patch.dict(os.environ, {"FAKE_PLOT_MODE": "ok"}):
            self.assertTrue(app.press("logo.gcode"))
        self.assertTrue(app.press("Çerçeveyi göster"))
        self.assertTrue(app.press("Çizimi başlat"))
        self.assertEqual(self.printer.status["print_stats"]["state"], "printing")
        # Pause & resume while both locks are ON
        app.pause_print()
        self.assertEqual(self.printer.status["print_stats"]["state"], "paused")
        self.assertTrue(app.press("Devam"))
        self.assertEqual(self.printer.status["print_stats"]["state"], "printing")

    def test_plotter_mode_disables_print_filament_calibration_heating_and_g28(self):
        app = self.app
        app.plot_open()
        self.assertTrue(app.press("İleri"))  # active=True, pen_fitted=True

        # Home: PLOTTER badge visible, Yazdır disabled
        app.select_tab("home")
        self.assertIn("PLOTTER", self.texts())
        self.assertIsNone(self.buttons()["Yazdır"].action)

        # Control > Heat: heating controls disabled, Kapat / Hepsini kapat stay enabled
        app.select_tab("control")
        app.control_seg = "heat"
        btns = self.buttons()
        self.assertIsNone(btns["PLA"].action)
        self.assertIsNone(btns["+5°C"].action)
        self.assertIsNone(btns["Hedef"].action)
        self.assertIsNotNone(btns["Hepsini kapat"].action)

        # Control > Move: G28 and XY sıfırla disabled
        app.control_seg = "move"
        move_items = [i.widget for i in app.layout() if isinstance(i.widget, Button) and i.widget.kind not in ("tab", "tab_active")]
        home_btns = [b for b in move_items if b.icon == "home"]
        self.assertEqual(len(home_btns), 2)
        for b in home_btns:
            self.assertIsNone(b.action)

        # Control > Extra: Ekstrüde & Geri çek disabled
        app.control_seg = "extra"
        self.printer.status["extruder"]["temperature"] = 210.0
        app.refresh()
        extra_btns = self.buttons()
        self.assertIsNone(extra_btns["Ekstrüde"].action)
        self.assertIsNone(extra_btns["Geri çek"].action)

        # Filament tab: manual load/unload & dryer presets disabled
        app.select_tab("filament")
        fil_btns = self.buttons()
        self.assertIsNone(fil_btns["Elle yükle"].action)
        self.assertIsNone(fil_btns["Elle çıkar"].action)
        app.filament_seg = "dry"
        self.assertIsNone(self.buttons()["PLA"].action)

        # Settings > Calibration: all calibration actions disabled
        app.select_tab("settings")
        app.open("grp_calibration")
        cal_btns = self.buttons()
        for name in ("Yazıcı kalibrasyonu", "Tabla seviyele", "Z-offset ölç", "PID ayarı", "Titreşim ayarı"):
            self.assertIsNone(cal_btns[name].action, name)
        app.open("bed_mesh")
        self.assertIsNone(self.buttons()["Yeniden ölç"].action)

        # Direct gcode / print / wizard safety guards
        self.printer.gcodes.clear()
        self.assertFalse(app.gcode("G28"))
        self.assertFalse(app.gcode("M104 S200"))
        self.assertFalse(app.start_print("kutu_08.gcode"))
        self.assertFalse(app.start_wizard("level"))
        self.assertEqual(self.printer.gcodes, [])

    def test_plotter_hazir_hidden_in_file_lists(self):
        app = self.app
        app.open("files")
        self.assertNotIn("plotter-hazir/logo_abc123.gcode", self.buttons())
        self.assertIn("logo.gcode", self.buttons())

        app.plot_active = True
        app.plot_step = "file"
        app.open("plotter")
        self.assertNotIn("plotter-hazir/logo_abc123.gcode", self.buttons())
        self.assertIn("logo.gcode", self.buttons())
        self.assertIn("yildiz.nc", self.buttons())

    def test_usb_ngc_supported_in_plotter(self):
        usb_dir = os.path.join(self.tmp.name, "usb")
        os.makedirs(usb_dir, exist_ok=True)
        with open(os.path.join(usb_dir, "cizim.ngc"), "w", encoding="utf-8") as fh:
            fh.write("G21\nG0 Z5\nG1 Z0\nG1 X10 Y10\n")
        # Regular 3D USB scan ignores .ngc; plotter USB scan includes .ngc
        self.assertEqual(usb_files.list_usb_files(usb_dir), [])
        plot_items = usb_files.list_usb_files(usb_dir, extensions=usb_files.PLOT_EXTENSIONS)
        self.assertEqual([i["name"] for i in plot_items], ["cizim.ngc"])


class PlotterConverterAndRunTests(PlotterTestCase):
    def test_all_plot_error_codes_in_three_languages(self):
        codes = ("print_file", "no_pen", "too_big", "empty", "servo", "bad_file", "relative_arc")
        for lang in ("tr", "en", "de"):
            app = self.make_app(lang=lang)
            seen = set()
            for code in codes:
                with mock.patch.dict(os.environ, {"FAKE_PLOT_MODE": "error:" + code}):
                    ok = app.plot_convert_file("logo.gcode")
                self.assertFalse(ok)
                self.assertTrue(app.plot_error, "%s/%s empty" % (lang, code))
                self.assertNotIn(app.plot_error, seen, "%s/%s duplicate" % (lang, code))
                seen.add(app.plot_error)
                if code == "too_big":
                    self.assertIn("265", app.plot_error)
                    self.assertIn("240", app.plot_error)

    def test_converter_crash_and_timeout_show_errors(self):
        app = self.app
        with mock.patch.dict(os.environ, {"FAKE_PLOT_MODE": "crash"}):
            self.assertFalse(app.plot_convert_file("logo.gcode"))
        self.assertTrue(app.plot_error)
        self.assertTrue(app.message)

        with mock.patch.dict(os.environ, {"FAKE_PLOT_MODE": "bad_json"}):
            self.assertFalse(app.plot_convert_file("logo.gcode"))
        self.assertTrue(app.plot_error)

        app.plot_convert_timeout = 0.2
        with mock.patch.dict(os.environ, {"FAKE_PLOT_MODE": "sleep"}):
            self.assertFalse(app.plot_convert_file("logo.gcode"))
        self.assertIn("zaman aşımı", app.plot_error.lower())

    def test_converter_cache_and_keep_last_five(self):
        app = self.app
        for i in range(7):
            name = "art_%d.gcode" % i
            with open(os.path.join(self.gcodes_dir, name), "w", encoding="utf-8") as fh:
                fh.write("G21\nG0 Z5\nG1 Z0\nG1 X%d Y10\n" % (10 + i))
            with mock.patch.dict(os.environ, {"FAKE_PLOT_MODE": "ok", "FAKE_PLOT_LOG": self.conv_log}):
                self.assertTrue(app.plot_convert_file(name))
        out_dir = os.path.join(self.gcodes_dir, "plotter-hazir")
        kept = [f for f in os.listdir(out_dir) if f.endswith(".gcode")]
        self.assertLessEqual(len(kept), 5)

        # Converting the same file with same settings hits cache (no new subprocess call)
        with open(self.conv_log, "r", encoding="utf-8") as fh:
            before = len(fh.readlines())
        with mock.patch.dict(os.environ, {"FAKE_PLOT_MODE": "ok", "FAKE_PLOT_LOG": self.conv_log}):
            self.assertTrue(app.plot_convert_file("art_6.gcode"))
        with open(self.conv_log, "r", encoding="utf-8") as fh:
            after = len(fh.readlines())
        self.assertEqual(before, after)

    def test_run_screen_has_no_temps_or_ace_and_paused_has_pen_change(self):
        app = self.app
        app.plot_open()
        self.assertTrue(app.press("İleri"))
        self.assertTrue(app.press("İleri"))
        self.assertTrue(app.press("Kâğıda değdi"))
        with mock.patch.dict(os.environ, {"FAKE_PLOT_MODE": "ok"}):
            self.assertTrue(app.press("logo.gcode"))
        self.assertTrue(app.press("Çizimi başlat"))

        # Check both plotter run page and home tab while plotting
        for view in ("plotter", "home"):
            if view == "home":
                app.select_tab("home")
            else:
                app.open("plotter")
            txts = " ".join(self.texts())
            self.assertNotIn("Nozul", txts)
            self.assertNotIn("Tabla", txts)
            self.assertNotIn("ACE", txts)
            self.assertNotIn("°C", txts)
            self.assertIn("Duraklat", self.buttons())
            self.assertIn("Durdur", self.buttons())

        # Pause -> "Kalem değiştir" visible -> re-zero -> back to paused run
        self.assertTrue(app.press("Duraklat"))
        self.assertIn("Kalem değiştir", self.buttons())
        self.printer.gcodes.clear()
        self.assertTrue(app.press("Kalem değiştir"))
        self.assertEqual(app.plot_step, "pen")
        self.assertTrue(app.press("İleri"))
        self.assertEqual(app.plot_step, "zero")
        self.assertTrue(app.press("Kâğıda değdi"))
        self.assertEqual(app.plot_step, "run")
        self.assertIn("Devam", self.buttons())
        self.assertFalse(any("G28" in g or "OK_PLOT_HOME" in g for g in self.printer.gcodes))


class PlotterLayoutTests(PlotterTestCase):
    @unittest.skipUnless(render_pil.ui_font_available(), "needs AlibabaSans-Regular.ttf")
    def test_all_plotter_views_fit_in_all_three_languages(self):
        for lang in i18n.language_codes():
            app = self.make_app(lang=lang, rinkhals_home=os.path.join(self.tmp.name, "lay_" + lang))
            # 1. Home idle with Plotter button
            _assert_layout_fits(self, app, "%s:home_with_plotter" % lang)

            # 2. Prep (clean)
            app.plot_open()
            _assert_layout_fits(self, app, "%s:plot_prep" % lang)

            # 3. Prep (pen fitted warning)
            app.plot_active = True
            app.plot_pen_fitted = True
            app.plot_zero_lost = True
            _assert_layout_fits(self, app, "%s:plot_prep_pen_fitted" % lang)

            # 4. Home with PLOTTER badge
            app.select_tab("home")
            _assert_layout_fits(self, app, "%s:home_plotter_active" % lang)

            # 5. Plotter settings page
            app.open("plot_settings")
            _assert_layout_fits(self, app, "%s:plot_settings" % lang)
            app.back()

            # 6. Home step (homing running)
            app.open("plotter")
            app.plot_step = "home"
            app.plot_homing = True
            app.plot_error = ""
            _assert_layout_fits(self, app, "%s:plot_home_running" % lang)

            # 7. Home step (error)
            app.plot_homing = False
            app.plot_error = app.tr("Klipper hazır değil")
            _assert_layout_fits(self, app, "%s:plot_home_error" % lang)

            # 8. Pen step
            app.plot_error = ""
            app.plot_step = "pen"
            _assert_layout_fits(self, app, "%s:plot_pen" % lang)

            # 9. Zero step
            app.plot_step = "zero"
            _assert_layout_fits(self, app, "%s:plot_zero" % lang)

            # 10. File list step
            app.plot_step = "file"
            app.plot_converting = False
            _assert_layout_fits(self, app, "%s:plot_file" % lang)

            # 11. File step converting
            app.plot_converting = True
            app.plot_src_path = "logo.gcode"
            _assert_layout_fits(self, app, "%s:plot_file_converting" % lang)

            # 12. File step error
            app.plot_converting = False
            app.plot_error = app.plot_error_message(
                "too_big", {"width": 265, "height": 180, "max_width": 240, "max_height": 240}
            )
            _assert_layout_fits(self, app, "%s:plot_file_error" % lang)

            # 13. Frame step
            app.plot_error = ""
            app.plot_src_path = "logo.gcode"
            app.plot_dst_rel = "plotter-hazir/logo_1234.gcode"
            app.plot_result = {
                "min": [20.0, 30.0], "max": [120.0, 110.0], "width": 100.0, "height": 80.0,
                "seconds": 95.0, "strokes": 12, "pen_changes": 1, "draw_mm": 450.0, "travel_mm": 120.0,
            }
            app.plot_step = "frame"
            _assert_layout_fits(self, app, "%s:plot_frame" % lang)

            # 14. Run step (drawing)
            app.plot_step = "run"
            self.printer.status["print_stats"].update(
                state="printing", filename="plotter-hazir/logo_1234.gcode", print_duration=35.0
            )
            self.printer.status["virtual_sdcard"]["progress"] = 0.42
            app.refresh()
            _assert_layout_fits(self, app, "%s:plot_run_drawing" % lang)

            # 15. Run step (paused)
            self.printer.status["print_stats"]["state"] = "paused"
            app.refresh()
            _assert_layout_fits(self, app, "%s:plot_run_paused" % lang)

            # 16. Done step
            app.plot_last_state = "complete"
            self.printer.status["print_stats"]["state"] = "complete"
            app.refresh()
            app.plot_step = "done"
            _assert_layout_fits(self, app, "%s:plot_done" % lang)

            # 17. Done step (error with message)
            app.plot_last_state = "error"
            self.printer.status["print_stats"].update(state="error", message="Move out of range: 280.0")
            app.refresh()
            app.plot_step = "done"
            _assert_layout_fits(self, app, "%s:plot_done_error" % lang)

            # 18. Paused run with invalid zero
            self.printer.status["print_stats"].update(state="paused", message="")
            self.printer.status["gcode_macro _OK_PLOT"]["zero_valid"] = 0
            app.plot_step = "run"
            app.refresh()
            _assert_layout_fits(self, app, "%s:plot_run_paused_unzeroed" % lang)

            # 19. Pen & zero during paused pen change (with Vazgeç)
            app.plot_paused_change = True
            app.plot_step = "pen"
            _assert_layout_fits(self, app, "%s:plot_pen_paused_change" % lang)
            app.plot_step = "zero"
            _assert_layout_fits(self, app, "%s:plot_zero_paused_change" % lang)
            app.plot_paused_change = False
            self.printer.status["print_stats"]["state"] = "standby"


class PlotterReviewFixesTests(PlotterTestCase):
    def test_1_begin_home_config_oserror_does_not_lock_screen(self):
        app = self.app
        app.plot_open()
        with mock.patch.object(app, "_save_plotter_settings", side_effect=OSError("read-only fs")):
            self.assertFalse(app.plot_begin_home())
        self.assertFalse(app.plot_homing)
        self.assertFalse(app.plot_focus())
        self.assertEqual(app.plot_step, "prep")
        self.assertFalse(app.plot_active)
        self.assertTrue(app.idle)

    def test_2_home_timeout_is_1800s_and_shows_cooling_then_measuring(self):
        app = self.app
        timeouts = {}
        orig_gcode = app.client.gcode

        def spy_gcode(script, timeout=300):
            timeouts[script] = timeout
            return orig_gcode(script, timeout=timeout)

        app.client.gcode = spy_gcode
        app.plot_open()
        self.assertTrue(app.plot_begin_home())
        self.assertGreaterEqual(timeouts.get("OK_PLOT_HOME", 0), 1800)

        # Cooling view (>50C) vs probing view (<=50C)
        app.plot_step = "home"
        app.plot_homing = True
        app.plot_error = ""
        self.printer.status["extruder"]["temperature"] = 185.0
        app.refresh()
        self.assertTrue(any("Nozül soğuyor: 185°C / 50°C" in t for t in self.texts()), self.texts())
        self.printer.status["extruder"]["temperature"] = 42.0
        app.refresh()
        self.assertIn("Tabla ölçülüyor", self.texts())

    def test_3_home_failure_shows_retry_and_exit_without_pen_fitted(self):
        app = self.app
        orig_gcode = app.client.gcode

        def fail_home(script, timeout=300):
            if script == "OK_PLOT_HOME":
                from kobra_screen.moonraker import MoonrakerError
                raise MoonrakerError("timed out")
            return orig_gcode(script, timeout=timeout)

        app.client.gcode = fail_home
        app.plot_open()
        self.assertTrue(app.plot_begin_home())
        self.assertEqual(app.plot_step, "home")
        self.assertFalse(app.plot_homing)
        self.assertFalse(app.plot_pen_fitted)
        with open(self.config_path(app), "r", encoding="utf-8") as fh:
            self.assertFalse(json.load(fh).get("plot_pen_fitted"))
        btns = self.buttons()
        self.assertIn("Yeniden dene", btns)
        self.assertIsNotNone(btns["Yeniden dene"].action)
        self.assertIn("Çık", btns)
        self.assertIsNotNone(btns["Çık"].action)
        # Pressing Çık exits cleanly without pen-removal prompt since pen was never fitted
        self.assertTrue(app.press("Çık"))
        self.assertIsNone(app.modal)
        self.assertFalse(app.plot_active)

    def test_4_zero_page_displays_gcode_move_position_z_not_gcode_position(self):
        app = self.app
        app.plot_open()
        self.assertTrue(app.press("İleri"))
        self.assertTrue(app.press("İleri"))
        self.assertEqual(app.plot_step, "zero")
        self.printer.status["gcode_move"]["position"] = [125.0, 125.0, 31.45, 0.0]
        self.printer.status["gcode_move"]["gcode_position"] = [125.0, 125.0, 3.00, 0.0]
        self.printer.status["toolhead"]["position"] = [125.0, 125.0, 29.00, 0.0]
        app.refresh()
        self.assertIn("Z 31.45 mm", self.texts())
        self.assertNotIn("Z 3.00 mm", self.texts())

    def test_5_pen_fitted_command_failure_stays_off_pen_step_and_keeps_pen_fitted(self):
        app = self.app
        orig_gcode = app.client.gcode

        def fail_pen(script, timeout=300):
            if "OK_PLOT_PEN FITTED=1" in script:
                from kobra_screen.moonraker import MoonrakerError
                raise MoonrakerError("klipper busy")
            return orig_gcode(script, timeout=timeout)

        app.client.gcode = fail_pen
        app.plot_open()
        self.assertTrue(app.plot_begin_home())
        self.assertNotEqual(app.plot_step, "pen")
        self.assertEqual(app.plot_step, "home")
        self.assertFalse(app.plot_homing)
        self.assertTrue(app.plot_pen_fitted)
        with open(self.config_path(app), "r", encoding="utf-8") as fh:
            self.assertTrue(json.load(fh).get("plot_pen_fitted"))

    def test_6_double_tap_dedup_and_jog_queue_max_one_pending(self):
        held = []
        self.printer.status["gcode_macro _OK_PLOT"]["zero_valid"] = 1
        app = self.make_app(run_async=held.append)
        app.plot_active = True
        app.plot_pen_fitted = True
        app.plot_dst_rel = "plotter-hazir/logo_1.gcode"
        app.plot_result = {"min": [10, 10], "max": [50, 50], "width": 40, "height": 40, "seconds": 10}

        # Double-tap plot_set_zero sends only once
        app.plot_step = "zero"
        self.assertTrue(app.plot_set_zero())
        self.assertFalse(app.plot_set_zero())
        self.assertEqual(len(held), 1)
        held.pop(0)()
        self.assertEqual(sum("OK_PLOT_ZERO" in g for g in self.printer.gcodes), 1)
        held.clear()

        # Double-tap plot_show_frame sends only once
        self.printer.gcodes.clear()
        self.assertTrue(app.plot_show_frame())
        self.assertFalse(app.plot_show_frame())
        self.assertEqual(len(held), 1)
        held.pop(0)()
        self.assertEqual(sum("OK_PLOT_FRAME" in g for g in self.printer.gcodes), 1)

        # Double-tap plot_start sends only once
        self.printer.gcodes.clear()
        starts = []
        orig_start = app.client.print_start
        app.client.print_start = lambda p: (starts.append(p), orig_start(p))[1]
        self.assertTrue(app.plot_start())
        self.assertFalse(app.plot_start())
        self.assertEqual(len(held), 1)
        held.pop(0)()
        self.assertEqual(len(starts), 1)

        # Rapid 5x jog taps: at most 1 inflight + 1 pending = 2 total OK_PLOT_JOG
        self.printer.gcodes.clear()
        app.plot_step = "zero"
        self.printer.status["print_stats"]["state"] = "standby"
        app.refresh()
        for _ in range(5):
            app.plot_jog(-1.0)
        self.assertEqual(len(held), 1)
        held.pop(0)()
        self.assertEqual(sum("OK_PLOT_JOG" in g for g in self.printer.gcodes), 2)

    def test_7_paused_pen_change_can_cancel_and_blocks_resume_when_zero_invalid(self):
        app = self.app
        app.plot_open()
        self.assertTrue(app.press("İleri"))
        self.assertTrue(app.press("İleri"))
        self.assertTrue(app.press("Kâğıda değdi"))
        with mock.patch.dict(os.environ, {"FAKE_PLOT_MODE": "ok"}):
            self.assertTrue(app.press("logo.gcode"))
        self.assertTrue(app.press("Çizimi başlat"))
        self.assertTrue(app.press("Duraklat"))
        self.assertTrue(app.press("Kalem değiştir"))
        self.assertEqual(app.plot_step, "pen")
        self.assertIn("Vazgeç", self.buttons())
        self.assertTrue(app.press("Vazgeç"))
        self.assertEqual(app.plot_step, "run")
        # zero_valid was cleared to 0 by OK_PLOT_PEN FITTED=1 -> Devam MUST be disabled with reason
        self.assertIsNone(self.buttons()["Devam"].action)
        self.assertIn("Devam için kalem sıfırı alın", self.texts())
        self.assertFalse(app.plot_resume())
        self.assertEqual(self.printer.status["print_stats"]["state"], "paused")

    def test_8_done_screen_titles_for_complete_cancel_error_and_error_message(self):
        app = self.app
        app.plot_active = True
        app.plot_step = "run"
        app.open("plotter")
        self.printer.status["toolhead"]["homed_axes"] = "xyz"

        # Complete
        self.printer.status["print_stats"].update(state="printing", message="")
        app.refresh()
        self.printer.status["print_stats"].update(state="complete", message="")
        app.refresh()
        self.assertEqual(app.plot_step, "done")
        self.assertIn("Çizim tamamlandı", self.texts())

        # Cancelled
        app.plot_step = "run"
        self.printer.status["print_stats"].update(state="printing", message="")
        app.refresh()
        self.printer.status["print_stats"].update(state="cancelled", message="")
        app.refresh()
        self.assertEqual(app.plot_step, "done")
        self.assertIn("Çizim iptal edildi", self.texts())

        # Error with print_stats.message
        app.plot_step = "run"
        self.printer.status["print_stats"].update(state="printing", message="")
        app.refresh()
        self.printer.status["print_stats"].update(state="error", message="Move out of range: 280")
        app.refresh()
        self.assertEqual(app.plot_step, "done")
        self.assertIn("Çizim hatası", self.texts())
        self.assertTrue(any("Move out of range: 280" in t for t in self.texts()), self.texts())

    def test_9_copy_mentions_screw_and_nozzle_clearance_in_tr_en_de(self):
        for lang, screw_kw, noz_kw in (
            ("tr", "vida", "nozül"),
            ("en", "screw", "nozzle"),
            ("de", "schraube", "düse"),
        ):
            app = self.make_app(lang=lang, rinkhals_home=os.path.join(self.tmp.name, "cp_" + lang))
            app.plot_active = True
            app.plot_pen_fitted = True
            app.plot_step = "pen"
            app.open("plotter")
            joined = " ".join(self.texts(app)).lower()
            self.assertIn(screw_kw, joined, lang)
            self.assertIn(noz_kw, joined, lang)
            app.plot_step = "zero"
            joined_z = " ".join(self.texts(app)).lower()
            self.assertIn(noz_kw, joined_z, lang)

    def test_10_frame_pen_changes_separate_row_only_when_nonzero(self):
        for lang, change_lbl in (
            ("tr", "Kalem değişimi"),
            ("en", "Pen changes"),
            ("de", "Stiftwechsel"),
        ):
            app = self.make_app(lang=lang, rinkhals_home=os.path.join(self.tmp.name, "fc_" + lang))
            app.plot_active = True
            app.plot_pen_fitted = True
            app._plot_synced = True
            app.plot_src_path = "logo.gcode"
            app.plot_dst_rel = "plotter-hazir/logo_1.gcode"
            app.plot_step = "frame"
            app.open("plotter")

            # pen_changes == 0: show strokes only, no pen-changes row
            app.plot_result = {
                "min": [10.0, 10.0], "max": [90.0, 70.0], "width": 80.0, "height": 60.0,
                "seconds": 90.0, "strokes": 64, "pen_changes": 0,
            }
            texts0 = self.texts(app)
            self.assertIn("64", texts0, lang)
            self.assertNotIn("64 · 0", texts0, lang)
            self.assertNotIn(change_lbl, texts0, lang)

            # pen_changes > 0: show strokes as plain count and pen changes on a separate row
            app.plot_result = {
                "min": [10.0, 10.0], "max": [90.0, 70.0], "width": 80.0, "height": 60.0,
                "seconds": 90.0, "strokes": 64, "pen_changes": 2,
            }
            placed = app.layout()
            texts2 = [getattr(item.widget, "text", "") for item in placed]
            self.assertIn("64", texts2, lang)
            self.assertNotIn("64 · 2", texts2, lang)
            self.assertIn(change_lbl, texts2, lang)
            stroke_lbl_item = next(i for i in placed if getattr(i.widget, "text", "") == app.tr("Çizgi sayısı"))
            change_lbl_item = next(i for i in placed if getattr(i.widget, "text", "") == change_lbl)
            change_val_item = next(
                i for i in placed
                if getattr(i.widget, "text", "") == "2" and abs(i.y - change_lbl_item.y) <= 2
            )
            self.assertGreater(change_lbl_item.y, stroke_lbl_item.y, lang)
            self.assertIsNotNone(change_val_item, lang)


class PlotterAuditFixTests(PlotterTestCase):
    OLD_REL = "plotter-hazir/logo_old.gcode"
    RESULT = {
        "min": [20.0, 30.0], "max": [120.0, 110.0], "width": 100.0, "height": 80.0,
        "seconds": 95.0, "strokes": 12, "pen_changes": 0,
    }

    def setUp(self):
        super().setUp()
        self.held = []
        self.now = [1000.0]
        self.printer.status["toolhead"]["homed_axes"] = "xyz"
        self.printer.status["gcode_macro _OK_PLOT"].update(active=1, pen_fitted=1, zero_valid=1)

    def make_plot_app(self, step="frame", **kwargs):
        app = self.make_app(**kwargs)
        app.plot_active = True
        app.plot_pen_fitted = True
        app._plot_synced = True
        app.plot_step = step
        app.plot_src_path = "logo.gcode"
        if step == "frame":
            app.plot_dst_rel = self.OLD_REL
            app.plot_result = dict(self.RESULT)
        app.refresh()
        app.open("plotter")
        self.held.clear()
        return app

    def run_held(self, mode="ok"):
        with mock.patch.dict(os.environ, {"FAKE_PLOT_MODE": mode}):
            while self.held:
                self.held.pop(0)()

    def sent(self, needle):
        return [g for g in self.printer.gcodes if needle in g]

    def test_pen_position_defaults_to_the_holder_model_until_measured(self):
        def start(cfg):
            path = self.config_path()
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(cfg, fh)
            return self.make_app(measured=False)

        old = start({"plot_offset_x": 0.0, "plot_offset_y": 0.0, "plot_offset_measured": False})
        self.assertEqual((old.plot_offset_x, old.plot_offset_y), (48.0, -56.0))
        self.assertEqual(tuple(old.plot_area()), (41.0, 8.0, 242.0, 196.0))
        own = start({"plot_offset_x": 51.5, "plot_offset_y": -58.0, "plot_offset_measured": True})
        self.assertEqual((own.plot_offset_x, own.plot_offset_y), (51.5, -58.0))
        self.assertEqual(tuple(own.plot_area()), (36.5, 0.0, 250.0, 202.0))
        own.plot_placement = "keep"
        self.assertEqual(tuple(own.plot_area()), (36.5, 0.0, 250.0, 202.0))
        zero = start({"plot_offset_x": 0.0, "plot_offset_y": 0.0, "plot_offset_measured": True})
        self.assertEqual((zero.plot_offset_x, zero.plot_offset_y), (0.0, 0.0))

    # ---- 1: nothing of the old file survives a new conversion ----

    def test_reconvert_drops_old_file_and_locks_buttons_and_settings(self):
        app = self.make_plot_app(run_async=self.held.append)
        starts = []
        app.client.print_start = starts.append
        app.plot_toggle_placement()
        self.assertTrue(app.plot_converting)
        self.assertEqual(app.plot_dst_rel, "")
        self.assertIsNone(app.plot_result)
        btns = self.buttons(app)
        for name in ("Çizimi başlat", "Çerçeveyi göster", "Dosya seç", "Dosyadaki yer"):
            self.assertIsNone(btns[name].action, name)
        self.assertFalse(app.plot_start())
        app.plot_dst_rel, app.plot_result = self.OLD_REL, dict(self.RESULT)
        self.assertFalse(app.plot_start(), "start while converting")
        self.assertFalse(app.plot_show_frame(), "frame while converting")
        app.plot_dst_rel, app.plot_result = "", None
        lift = app.plot_lift
        self.assertFalse(app.set_plot_setting("plot_lift", lift + 1.0))
        self.assertEqual(app.plot_lift, lift)
        app.open("plot_settings")
        settings_buttons = [b for t, b in self.buttons(app).items() if t not in ("",)
                            and b.kind not in ("tab", "tab_active", "estop", "back")]
        self.assertTrue(settings_buttons)
        for b in settings_buttons:
            self.assertIsNone(b.action, b.text)
        app.back()
        self.run_held()
        self.assertEqual(starts, [])
        self.assertEqual(app.plot_step, "frame")
        self.assertTrue(app.plot_dst_rel.startswith("plotter-hazir/logo_"))
        self.assertNotEqual(app.plot_dst_rel, self.OLD_REL)
        self.assertIsNotNone(self.buttons(app)["Çizimi başlat"].action)

    def test_failed_reconvert_returns_to_file_list_with_the_reason(self):
        app = self.make_plot_app(run_async=self.held.append)
        app.plot_toggle_placement()
        self.run_held("error:too_big")
        self.assertEqual(app.plot_step, "file")
        self.assertEqual(app.plot_dst_rel, "")
        self.assertIn("265", app.plot_error)

    def test_reconvert_that_cannot_start_drops_the_old_file_too(self):
        app = self.make_plot_app(run_async=self.held.append)
        os.remove(os.path.join(self.gcodes_dir, "logo.gcode"))
        app.plot_toggle_placement()
        self.run_held()
        self.assertEqual(app.plot_step, "file")
        self.assertEqual(app.plot_dst_rel, "")
        self.assertIsNone(app.plot_result)
        self.assertFalse(app.plot_start())

    # ---- 2: a finished conversion only counts if its step still does ----

    def test_conversion_result_is_dropped_after_zero_is_lost(self):
        app = self.make_plot_app(step="file", run_async=self.held.append)
        app.plot_convert_file("logo.gcode")
        convert = self.held.pop(0)
        self.printer.status["toolhead"]["homed_axes"] = ""
        app.refresh()
        self.assertEqual(app.plot_step, "prep")
        self.held[:] = [convert]
        self.run_held()
        self.assertEqual(app.plot_step, "prep")
        self.assertEqual(app.plot_dst_rel, "")
        self.assertIsNone(app.plot_result)
        self.assertFalse(app.plot_converting)

    def test_conversion_result_is_dropped_while_a_print_runs(self):
        app = self.make_plot_app(step="file", run_async=self.held.append)
        app.plot_convert_file("logo.gcode")
        self.printer.status["print_stats"].update(state="printing", filename="kutu_08.gcode")
        app.refresh()
        self.run_held()
        self.assertEqual(app.plot_step, "file")
        self.assertEqual(app.plot_dst_rel, "")

    def test_conversion_result_is_dropped_after_leaving_plotter_mode(self):
        app = self.make_plot_app(step="file", run_async=self.held.append)
        app.plot_convert_file("logo.gcode")
        convert = self.held.pop(0)
        self.assertTrue(app.plot_exit())
        self.run_held()
        app.plot_active, app.plot_step = True, "file"
        self.held[:] = [convert]
        self.run_held("error:too_big")
        self.assertEqual(app.plot_step, "file")
        self.assertEqual(app.plot_dst_rel, "")
        self.assertEqual(app.plot_error, "")

    # ---- 3: the run step never gets stuck ----

    def start_with(self, before, after):
        app = self.make_plot_app(clock_fn=lambda: self.now[0])
        self.printer.status["print_stats"].update(before)
        app.refresh()
        app.client.print_start = lambda name: self.printer.status["print_stats"].update(after)
        self.assertTrue(app.plot_start())
        return app

    def assert_way_out(self, app):
        btns = self.buttons(app)
        for name in ("Yeni kâğıt", "Kalem değiştir", "Plotterdan çık"):
            self.assertIsNotNone(btns[name].action, name)

    def test_job_that_ends_before_the_first_poll_reaches_done(self):
        app = self.start_with(
            {"state": "complete", "filename": self.OLD_REL, "total_duration": 40.0},
            {"state": "complete", "filename": self.OLD_REL, "total_duration": 1.25},
        )
        self.assertEqual(app.plot_step, "done")
        self.assertIn("Çizim tamamlandı", self.texts(app))
        self.assert_way_out(app)

    def test_start_macro_error_shows_the_error_page(self):
        app = self.start_with(
            {"state": "standby", "filename": "", "total_duration": 0.0},
            {"state": "error", "filename": self.OLD_REL, "total_duration": 0.21,
             "message": "_OK_PLOT_START: kalem sifiri ayarlanmamis."},
        )
        self.assertEqual(app.plot_step, "done")
        self.assertIn("Çizim hatası", self.texts(app))
        self.assertTrue(any("_OK_PLOT_START" in t for t in self.texts(app)), self.texts(app))
        self.assert_way_out(app)

    def test_job_that_never_starts_is_reported_after_10_seconds(self):
        same = {"state": "complete", "filename": self.OLD_REL, "total_duration": 40.0, "message": ""}
        app = self.start_with(same, {})
        self.assertEqual(app.plot_step, "run")
        self.now[0] += 9.0
        app.refresh()
        self.assertEqual(app.plot_step, "run")
        self.now[0] += 1.5
        app.refresh()
        self.assertEqual(app.plot_step, "done")
        texts = self.texts(app)
        self.assertIn("Çizim hatası", texts)
        self.assertNotIn("Çizim tamamlandı", texts)
        self.assertTrue(any("Çizim başlamadı" in t for t in texts), texts)
        self.assert_way_out(app)

    def test_running_job_is_not_reported_as_never_started(self):
        app = self.start_with(
            {"state": "standby", "filename": "", "total_duration": 0.0},
            {"state": "printing", "filename": self.OLD_REL, "total_duration": 0.5},
        )
        self.now[0] += 60.0
        app.refresh()
        self.assertEqual(app.plot_step, "run")
        self.printer.status["print_stats"].update(state="complete", total_duration=60.0)
        app.refresh()
        self.assertEqual(app.plot_step, "done")

    def test_idle_run_step_always_offers_a_way_out(self):
        app = self.make_plot_app(step="run")
        for state in ("standby", "complete", "cancelled", "error"):
            self.printer.status["print_stats"]["state"] = state
            app.plot_step = "run"
            app.refresh()
            app.plot_step = "run"
            self.assert_way_out(app)
            self.assertNotIn("Duraklat", self.buttons(app))

    def test_way_out_when_klipper_stops_right_after_start(self):
        app = self.start_with(
            {"state": "standby", "filename": "", "total_duration": 0.0}, {})
        self.assertNotIn("Plotterdan çık", self.buttons(app))
        self.printer.klippy = "shutdown"
        app.refresh()
        self.assertIn("Yeni kâğıt", self.buttons(app))

    # ---- 4: sync is postponed, not dropped; Klipper's pen flag wins ----

    def test_sync_is_sent_once_the_running_drawing_ends(self):
        self.make_plot_app()._save_plotter_settings()
        self.printer.status["print_stats"].update(state="printing", filename=self.OLD_REL)
        self.printer.gcodes.clear()
        app = self.make_app()
        app.refresh()
        self.assertEqual(self.sent("OK_PLOT_MODE"), [])
        self.printer.status["print_stats"]["state"] = "complete"
        app.refresh()
        app.refresh()
        self.assertEqual(len(self.sent("OK_PLOT_MODE ENABLE=1 PEN=1")), 1, self.printer.gcodes)

    def test_sync_is_resent_after_a_connection_drop_during_a_drawing(self):
        app = self.make_plot_app(step="run")
        self.printer.status["print_stats"].update(state="printing", filename=self.OLD_REL)
        app.refresh()
        with mock.patch.object(app.client, "info", side_effect=MoonrakerError("down")):
            app.refresh()
        self.printer.gcodes.clear()
        app.refresh()
        self.assertEqual(self.sent("OK_PLOT_MODE"), [])
        self.printer.status["print_stats"]["state"] = "complete"
        app.refresh()
        self.assertEqual(len(self.sent("OK_PLOT_MODE")), 1)
        self.assertEqual(app.plot_step, "done")

    def test_klipper_pen_flag_is_adopted_and_saved(self):
        app = self.make_app()
        self.assertTrue(app.plot_pen_fitted)
        self.assertTrue(app.plot_active)
        with open(self.config_path(app), "r", encoding="utf-8") as fh:
            saved = json.load(fh)
        self.assertTrue(saved["plot_pen_fitted"])
        self.assertTrue(saved["plot_active"])
        self.assertEqual(app.pages[-1][0], "plotter")
        self.assertEqual(app.plot_step, "prep")
        self.assertIsNotNone(self.buttons(app)["Kalemi çıkardım"].action)
        self.assertEqual(self.sent("PEN=0"), [])
        self.assertFalse(app.gcode("G28"))

    def test_sync_never_tells_klipper_that_the_pen_is_gone(self):
        first = self.make_plot_app()
        first.plot_pen_fitted = False
        first._save_plotter_settings()
        self.printer.status["gcode_macro _OK_PLOT"]["pen_fitted"] = 0
        self.printer.gcodes.clear()
        self.make_app()
        modes = self.sent("OK_PLOT_MODE")
        self.assertEqual(len(modes), 1, self.printer.gcodes)
        self.assertNotIn("PEN=", modes[0])

    def test_klipper_pen_flag_during_a_drawing_keeps_the_current_page(self):
        self.printer.status["print_stats"].update(state="printing", filename=self.OLD_REL)
        app = self.make_app()
        self.assertTrue(app.plot_pen_fitted)
        self.assertEqual(app.pages, [])

    def test_poll_older_than_pen_removal_does_not_bring_the_flag_back(self):
        app = self.make_plot_app(step="prep")
        orig_query = app.client.query

        def racing_query(objects):
            res = orig_query(objects)
            if "print_stats" in objects:
                app.plot_pen_fitted = False
                self.printer.status["gcode_macro _OK_PLOT"]["pen_fitted"] = 0
            return res

        app.client.query = racing_query
        app.refresh()
        self.assertFalse(app.plot_pen_fitted)

    # ---- 5: Control tab cannot drive the pen into the bed ----

    def move_buttons(self, app):
        app.select_tab("control")
        app.control_seg = "move"
        items = [i.widget for i in app.layout() if isinstance(i.widget, Button)]
        named = {b.text: b for b in items if b.text}
        homes = [b for b in items if b.icon == "home" and b.kind not in ("tab", "tab_active")]
        return named, homes

    def test_only_z_up_moves_while_plotter_or_pen(self):
        self.printer.status["gcode_macro _OK_PLOT"].update(active=0, pen_fitted=0)
        self.printer.status["toolhead"]["position"] = [100.0, 100.0, 50.0, 0.0]
        app = self.make_app()
        for active, pen in ((True, True), (True, False), (False, True)):
            app.plot_active, app.plot_pen_fitted = active, pen
            named, homes = self.move_buttons(app)
            for name in ("X+", "X-", "Y+", "Y-", "Z-", "XY sıfırla"):
                self.assertIsNone(named[name].action, "%s %s/%s" % (name, active, pen))
            self.assertIsNotNone(named["Z+"].action)
            self.assertEqual(len(homes), 2)
            for b in homes:
                self.assertIsNone(b.action)
        app.plot_active = app.plot_pen_fitted = False
        named, _homes = self.move_buttons(app)
        for name in ("X+", "X-", "Y+", "Y-", "Z+", "Z-", "XY sıfırla"):
            self.assertIsNotNone(named[name].action, name)

    def test_motors_off_asks_first_while_the_pen_is_fitted(self):
        app = self.make_plot_app(step="file")
        app.select_tab("control")
        app.control_seg = "move"
        self.printer.gcodes.clear()
        self.assertTrue(app.press("Motorları kapat"))
        self.assertIsNotNone(app.modal)
        self.assertEqual(self.sent("M84"), [])
        self.assertTrue(app.press("Vazgeç"))
        self.assertEqual(self.sent("M84"), [])
        self.assertTrue(app.press("Motorları kapat"))
        self.assertTrue(app.press("Evet"))
        self.assertEqual(self.sent("M84"), ["M84"])
        self.assertTrue(app.plot_zero_lost)
        self.assertEqual(app.plot_step, "prep")

        app.plot_pen_fitted = False
        self.printer.status["gcode_macro _OK_PLOT"]["pen_fitted"] = 0
        app.refresh()
        app.select_tab("control")
        self.printer.gcodes.clear()
        self.assertTrue(app.press("Motorları kapat"))
        self.assertIsNone(app.modal)
        self.assertEqual(self.sent("M84"), ["M84"])

    # ---- 6: no frame or drawing without a valid pen zero ----

    def test_offset_change_goes_back_to_pen_zero_with_the_pen_on(self):
        for step, value in (("file", 12.0), ("frame", 13.0), ("done", 14.0)):
            self.printer.status["gcode_macro _OK_PLOT"].update(zero_valid=1)
            app = self.make_plot_app(step=step, rinkhals_home=os.path.join(self.tmp.name, "off_" + step))
            app.plot_dst_rel, app.plot_result = self.OLD_REL, dict(self.RESULT)
            app.open("plot_settings")
            self.printer.gcodes.clear()
            self.assertTrue(app.set_plot_setting("plot_offset_x", value))
            self.assertEqual(app.plot_step, "zero", step)
            self.assertEqual(app.plot_dst_rel, "")
            self.assertIsNone(app.plot_result)
            self.assertTrue(app.plot_pen_fitted)
            script = "\n".join(self.printer.gcodes)
            self.assertLess(script.index("OFFSET_X=%.2f" % value), script.index("OK_PLOT_GOTO_ZERO"))
            for forbidden in ("FITTED=0", "OK_PLOT_HOME", "G28"):
                self.assertNotIn(forbidden, script)
            app.back()
            self.assertTrue(any("Kalem X/Y değişti" in t for t in self.texts(app)), self.texts(app))
            self.assertTrue(app.press("Kâğıda değdi"))
            self.assertEqual(app.plot_step, "file")

    def test_unchanged_offset_keeps_the_converted_file(self):
        app = self.make_plot_app()
        self.printer.gcodes.clear()
        self.assertTrue(app.set_plot_setting("plot_offset_x", app.plot_offset_x))
        self.assertEqual(app.plot_step, "frame")
        self.assertEqual(app.plot_dst_rel, self.OLD_REL)
        self.assertEqual(self.sent("OK_PLOT_GOTO_ZERO"), [])

    def test_offset_change_without_pen_or_homing_only_drops_the_file(self):
        for pen, homed in ((False, "xyz"), (True, "")):
            self.printer.status["toolhead"]["homed_axes"] = homed
            self.printer.status["gcode_macro _OK_PLOT"].update(pen_fitted=int(pen))
            app = self.make_plot_app(rinkhals_home=os.path.join(self.tmp.name, "nh_%d" % pen))
            app.plot_pen_fitted = pen
            self.printer.gcodes.clear()
            self.assertTrue(app.set_plot_setting("plot_offset_y", 7.0))
            self.assertEqual(app.plot_step, "file")
            self.assertEqual(app.plot_dst_rel, "")
            self.assertEqual(self.sent("OK_PLOT_GOTO_ZERO"), [])

    def test_invalid_zero_blocks_frame_and_start_and_offers_rezero(self):
        self.printer.status["gcode_macro _OK_PLOT"].update(zero_valid=0)
        app = self.make_plot_app()
        starts = []
        app.client.print_start = starts.append
        btns = self.buttons(app)
        self.assertIsNone(btns["Çerçeveyi göster"].action)
        self.assertIsNone(btns["Çizimi başlat"].action)
        self.assertIn("Önce kalem sıfırı alın", self.texts(app))
        self.printer.gcodes.clear()
        self.assertFalse(app.plot_start())
        self.assertFalse(app.plot_show_frame())
        self.assertEqual(starts, [])
        self.assertEqual(self.sent("OK_PLOT_FRAME"), [])
        self.assertTrue(app.press("Sıfır al"))
        self.assertEqual(app.plot_step, "zero")
        self.assertEqual(len(self.sent("OK_PLOT_GOTO_ZERO")), 1)
        self.assertTrue(app.press("Kâğıda değdi"))
        with mock.patch.dict(os.environ, {"FAKE_PLOT_MODE": "ok"}):
            self.assertTrue(app.plot_convert_file("logo.gcode"), (app.plot_step, app.plot_error, app.message,
                                                                app.plot_zero_lost, app.printing))
        btns = self.buttons(app)
        self.assertIsNotNone(btns["Çerçeveyi göster"].action)
        self.assertIsNotNone(btns["Çizimi başlat"].action)
        self.assertNotIn("Önce kalem sıfırı alın", self.texts(app))

    @unittest.skipUnless(render_pil.ui_font_available(), "needs AlibabaSans-Regular.ttf")
    def test_new_views_fit_in_all_three_languages(self):
        for lang in i18n.language_codes():
            app = self.make_plot_app(lang=lang, rinkhals_home=os.path.join(self.tmp.name, "nv_" + lang))
            app.plot_converting = True
            app.plot_result, app.plot_dst_rel = None, ""
            _assert_layout_fits(self, app, "%s:plot_frame_converting" % lang)
            app.plot_converting = False
            app.plot_step = "run"
            _assert_layout_fits(self, app, "%s:plot_run_idle" % lang)
            app._plot_watch = {"file": self.OLD_REL, "before": ("", "standby", 0.0), "since": app._clock()}
            _assert_layout_fits(self, app, "%s:plot_run_starting" % lang)
            app._plot_watch = None
            app.plot_step = "done"
            app.plot_last_state = "error"
            app.plot_last_error = app.tr("Çizim başlamadı")
            _assert_layout_fits(self, app, "%s:plot_done_never_started" % lang)
            app.select_tab("control")
            app.control_seg = "move"
            self.assertTrue(app.press(app.tr("Motorları kapat")))
            _assert_layout_fits(self, app, "%s:plot_motors_off_confirm" % lang)
            app.modal = None
            app.select_tab("home")
            app.open("plotter")
            self.printer.status["gcode_macro _OK_PLOT"].update(zero_valid=0)
            app.refresh()
            app.plot_step = "frame"
            app.plot_dst_rel = self.OLD_REL
            app.plot_result = dict(self.RESULT, pen_changes=2)
            self.assertIn(app.tr("Sıfır al"), self.buttons(app))
            _assert_layout_fits(self, app, "%s:plot_frame_no_zero" % lang)
            app.plot_step = "zero"
            app.plot_offset_changed = True
            _assert_layout_fits(self, app, "%s:plot_zero_offset_changed" % lang)
            self.printer.status["gcode_macro _OK_PLOT"].update(zero_valid=1)


class PlotterPenMeasureTests(PlotterTestCase):
    ASK = "Deneme kâğıdı koyun. Yazıcı küçük bir + çizip kalemin yerini öğrenir. Bir kez yapılır."

    def config(self, app):
        with open(self.config_path(app), "r", encoding="utf-8") as fh:
            return json.load(fh)

    def sent(self, *needles):
        """The OK_PLOT commands sent so far that contain one of the needles, in order."""
        lines = [ln for g in self.printer.gcodes for ln in g.split("\n")]
        return [ln.split()[0] if ln.split()[0] != "OK_PLOT_PEN" else ln
                for ln in lines if any(n in ln for n in needles)]

    def macro(self):
        return self.printer.status["gcode_macro _OK_PLOT"]

    def zeroed_app(self, **kwargs):
        """Homed, pen fitted and zeroed, through the screen itself; ends on whatever follows the zero."""
        kwargs.setdefault("measured", False)
        app = self.make_app(**kwargs)
        app.plot_open()
        for _ in range(2):
            self.assertTrue(app.press(app.tr("İleri")))
        self.assertTrue(app.press(app.tr("Kâğıda değdi")))
        return app

    def app_at(self, step, **kwargs):
        app = self.zeroed_app(**kwargs)
        presses = {"mark": [], "unpen": ["+ çiz"], "lower": ["+ çiz", "Kalemi çıkardım", "Çıkardım"],
                   "align": ["+ çiz", "Kalemi çıkardım", "Çıkardım", "Nozülü indir"]}[step]
        for text in presses:
            self.assertTrue(app.press(app.tr(text)), text)
        self.assertEqual(app.plot_step, step)
        self.printer.gcodes.clear()
        return app

    def failing(self, app, needle):
        """Every G-code containing needle fails until the returned switch is turned off."""
        orig, on = app.client.gcode, [True]

        def gcode(script, timeout=300):
            if on[0] and needle in script:
                raise MoonrakerError("klipper says no")
            return orig(script, timeout=timeout)

        app.client.gcode = gcode
        return on

    def test_whole_measurement(self):
        app = self.zeroed_app()
        self.assertEqual(app.plot_step, "mark")
        self.assertIn(self.ASK, self.texts(app))
        self.assertIsNotNone(self.buttons(app)["Atla"].action)

        self.printer.gcodes.clear()
        self.assertTrue(app.press("+ çiz"))
        self.assertEqual(self.sent("OK_PLOT"), ["OK_PLOT_MARK"])
        self.assertEqual(app.plot_step, "unpen")

        self.printer.gcodes.clear()
        self.assertTrue(app.press("Kalemi çıkardım"))
        self.assertIsNotNone(app.modal)
        self.assertEqual(self.sent("OK_PLOT"), [])
        self.assertTrue(app.press("Vazgeç"))
        self.assertEqual(app.plot_step, "unpen")
        self.assertTrue(app.plot_pen_fitted)

        on_disk = []
        orig = app.client.gcode

        def spy(script, timeout=300):
            if "OK_PLOT_MEASURE_GOTO" in script or "FITTED=1" in script:
                on_disk.append(self.config(app)["plot_pen_fitted"])
            return orig(script, timeout=timeout)

        app.client.gcode = spy
        self.assertTrue(app.press("Kalemi çıkardım"))
        self.assertTrue(app.press("Çıkardım"))
        self.assertEqual(self.sent("OK_PLOT"), ["OK_PLOT_PEN FITTED=0", "OK_PLOT_MEASURE_GOTO"])
        self.assertEqual(on_disk, [False])
        self.assertEqual(app.plot_step, "lower")

        self.printer.gcodes.clear()
        self.assertTrue(app.press("Nozülü indir"))
        self.assertEqual(self.sent("OK_PLOT"), ["OK_PLOT_MEASURE_DOWN"])
        self.assertEqual(app.plot_step, "align")

        self.printer.gcodes.clear()
        self.assertTrue(app.press("5"))
        self.assertTrue(app.press("X+"))
        self.assertTrue(app.press("0.1"))
        self.assertTrue(app.press("Y-"))
        self.assertTrue(app.press("1"))
        self.assertTrue(app.press("X-"))
        self.assertTrue(app.press("Y+"))
        self.assertEqual(self.printer.gcodes, [
            "OK_PLOT_NUDGE X=5 Y=0", "OK_PLOT_NUDGE X=0 Y=-0.1",
            "OK_PLOT_NUDGE X=-1 Y=0", "OK_PLOT_NUDGE X=0 Y=1"])

        app.plot_dst_rel = "plotter-hazir/old.gcode"
        self.printer.gcodes.clear()
        on_disk.clear()
        self.assertTrue(app.press("Tamam"))
        self.assertEqual(self.sent("OK_PLOT"), [
            "OK_PLOT_MEASURE_SAVE", "OK_PLOT_PRESENT", "OK_PLOT_PEN FITTED=1"])
        self.assertEqual(on_disk, [True])
        self.assertEqual((app.plot_offset_x, app.plot_offset_y), (52.0, -55.1))
        saved = self.config(app)
        self.assertEqual((saved["plot_offset_x"], saved["plot_offset_y"]), (52.0, -55.1))
        self.assertTrue(saved["plot_offset_measured"])
        self.assertEqual(app.plot_dst_rel, "", "a file converted for the old pen position is stale")
        self.assertEqual(app.plot_step, "pen")
        texts = self.texts(app)
        self.assertIn("Kalem yeri: X 52.0, Y -55.1 mm", texts)
        self.assertIn("Kalemi geri takın", texts)

        self.assertTrue(app.press("İleri"))
        self.assertTrue(app.press("Kâğıda değdi"))
        self.assertEqual(app.plot_step, "file")
        self.assertNotIn("OFFSET_X=0.00", " ".join(self.printer.gcodes))

    def test_skip_lasts_for_this_session_only(self):
        app = self.zeroed_app()
        self.assertTrue(app.press("Atla"))
        self.assertEqual(app.plot_step, "file")
        app.plot_step = "done"
        self.assertTrue(app.press("Kalem değiştir"))
        self.assertTrue(app.press("İleri"))
        self.assertTrue(app.press("Kâğıda değdi"))
        self.assertEqual(app.plot_step, "file")
        app2 = self.make_app(measured=False)
        self.assertFalse(app2.plot_offset_measured)
        app2.plot_step = "zero"
        self.assertTrue(app2.plot_set_zero())
        self.assertEqual(app2.plot_step, "mark")

    def test_offset_typed_by_hand_counts_as_measured(self):
        app = self.make_app(measured=False)
        self.assertTrue(app.set_plot_setting("plot_offset_x", 0.0))
        self.assertTrue(app.plot_offset_measured)
        self.assertTrue(self.config(app)["plot_offset_measured"])
        self.assertTrue(self.make_app(measured=False).plot_offset_measured)

    def test_settings_row_measures_again(self):
        app = self.zeroed_app(measured=True)
        self.assertEqual(app.plot_step, "file")
        app.open("plot_settings")
        self.assertTrue(app.press("Kalem yerini ölç"))
        self.assertEqual(app.plot_step, "mark")
        self.assertEqual(app.pages[-1][0], "plotter")

    def test_settings_row_takes_the_pen_zero_first(self):
        app = self.zeroed_app(measured=True)
        self.macro()["zero_valid"] = 0
        app.refresh()
        app.open("plot_settings")
        self.printer.gcodes.clear()
        self.assertTrue(app.press("Kalem yerini ölç"))
        self.assertEqual(app.plot_step, "zero")
        self.assertEqual(self.sent("OK_PLOT"), ["OK_PLOT_GOTO_ZERO"])
        self.assertTrue(app.press("Kâğıda değdi"))
        self.assertEqual(app.plot_step, "mark")

    def test_settings_row_before_homing_leads_there_through_the_normal_steps(self):
        app = self.make_app()
        app.plot_open()
        app.open("plot_settings")
        self.assertTrue(app.press("Kalem yerini ölç"))
        self.assertEqual(app.plot_step, "prep")
        self.assertEqual(app.pages[-1][0], "plotter")
        for _ in range(2):
            self.assertTrue(app.press("İleri"))
        self.assertTrue(app.press("Kâğıda değdi"))
        self.assertEqual(app.plot_step, "mark")

    def test_no_measuring_while_a_drawing_is_paused(self):
        app = self.zeroed_app(measured=True)
        self.printer.status["print_stats"].update(state="paused", filename="plotter-hazir/a.gcode")
        app.refresh()
        app.open("plot_settings")
        self.assertIsNone(self.buttons(app)["Kalem yerini ölç"].action)
        self.printer.gcodes.clear()
        self.assertFalse(app.plot_start_measure())
        self.assertEqual(self.printer.gcodes, [])
        app.back()
        app.plot_offset_measured = False
        app.plot_step, app.plot_paused_change = "zero", True
        self.assertTrue(app.plot_set_zero())
        self.assertEqual(app.plot_step, "run")

    def test_mark_needs_a_pen_zero(self):
        app = self.app_at("mark")
        self.macro()["zero_valid"] = 0
        app.refresh()
        self.assertIsNone(self.buttons(app)["+ çiz"].action)
        self.assertIn("Önce kalem sıfırı alın", self.texts(app))
        self.assertFalse(app.plot_measure_mark())
        self.assertEqual(self.sent("OK_PLOT_MARK"), [])
        self.assertTrue(app.press("Sıfır al"))
        self.assertTrue(app.press("Kâğıda değdi"))
        self.assertEqual(app.plot_step, "mark")

    def test_cancel_lifts_the_head_before_asking_for_the_pen(self):
        for step in ("unpen", "lower", "align"):
            self.macro().update(pen_fitted=0, zero_valid=0)
            self.printer.status["toolhead"]["homed_axes"] = ""
            app = self.app_at(step, rinkhals_home=os.path.join(self.tmp.name, "cx_" + step))
            self.assertTrue(app.press("Vazgeç"), step)
            self.assertEqual(self.sent("OK_PLOT"), ["OK_PLOT_PRESENT", "OK_PLOT_PEN FITTED=1"], step)
            self.assertTrue(app.plot_pen_fitted)
            self.assertTrue(self.config(app)["plot_pen_fitted"])
            self.assertEqual(app.plot_step, "pen")
            self.assertNotIn("Kalemi geri takın", self.texts(app))

    def test_cancel_that_cannot_lift_does_not_ask_for_the_pen(self):
        app = self.app_at("align")
        self.failing(app, "OK_PLOT_PRESENT")
        self.assertTrue(app.press("Vazgeç"))
        self.assertEqual(app.plot_step, "align")
        self.assertEqual(self.sent("FITTED=1"), [])

    def test_failed_mark_stays_put(self):
        app = self.app_at("mark")
        self.failing(app, "OK_PLOT_MARK")
        self.assertTrue(app.press("+ çiz"))
        self.assertEqual(app.plot_step, "mark")
        self.assertTrue(app.plot_pen_fitted)

    def test_refused_pen_removal_keeps_the_pen_fitted(self):
        app = self.app_at("unpen")
        self.failing(app, "FITTED=0")
        app.press("Kalemi çıkardım")
        app.press("Çıkardım")
        self.assertTrue(app.plot_pen_fitted)
        self.assertTrue(self.config(app)["plot_pen_fitted"])
        self.assertEqual(app.plot_step, "unpen")
        self.assertEqual(self.sent("OK_PLOT_MEASURE"), [])

    def test_failed_goto_can_be_retried(self):
        app = self.app_at("unpen")
        on = self.failing(app, "OK_PLOT_MEASURE_GOTO")
        app.press("Kalemi çıkardım")
        app.press("Çıkardım")
        self.assertEqual(app.plot_step, "unpen")
        on[0] = False
        app.press("Kalemi çıkardım")
        app.press("Çıkardım")
        self.assertEqual(app.plot_step, "lower")

    def test_failed_save_keeps_the_old_position(self):
        app = self.app_at("align")
        self.failing(app, "OK_PLOT_MEASURE_SAVE")
        self.assertTrue(app.press("X+"))
        self.assertTrue(app.press("Tamam"))
        self.assertEqual(app.plot_step, "align")
        self.assertEqual(app.plot_offset_x, 48.0)
        self.assertFalse(app.plot_offset_measured)
        self.assertFalse(app.plot_pen_fitted)

    def test_unreadable_result_is_read_again_without_saving_twice(self):
        app = self.app_at("align")
        self.assertTrue(app.press("X+"))
        orig, broken = app.client.query, [True]

        def query(objects):
            if broken[0] and list(objects) == ["gcode_macro _OK_PLOT"]:
                raise MoonrakerError("gone")
            return orig(objects)

        app.client.query = query
        self.assertTrue(app.press("Tamam"))
        self.assertEqual(app.plot_step, "align")
        broken[0] = False
        self.assertTrue(app.press("Tamam"))
        self.assertEqual(app.plot_step, "pen")
        self.assertEqual(app.plot_offset_x, 49.0)
        self.assertEqual(len(self.sent("OK_PLOT_MEASURE_SAVE")), 1)

    def test_reconnect_does_not_push_the_old_position_over_an_unread_one(self):
        app = self.app_at("align")
        self.assertTrue(app.press("X+"))
        orig, broken = app.client.query, [True]

        def query(objects):
            if broken[0] and list(objects) == ["gcode_macro _OK_PLOT"]:
                raise MoonrakerError("gone")
            return orig(objects)

        app.client.query = query
        self.assertTrue(app.press("Tamam"))
        with mock.patch.object(app.client, "info", side_effect=MoonrakerError("down")):
            app.refresh()
        self.printer.gcodes.clear()
        app.refresh()
        self.assertEqual(self.sent("OK_PLOT_MODE"), [])
        broken[0] = False
        self.assertTrue(app.press("Tamam"))
        self.assertEqual(app.plot_offset_x, 49.0)
        app.refresh()
        self.assertIn("OFFSET_X=49.00", " ".join(self.printer.gcodes))

    def test_pen_refit_survives_a_failed_fitted_command(self):
        app = self.app_at("align")
        on = self.failing(app, "FITTED=1")
        self.assertTrue(app.press("Tamam"))
        self.assertTrue(app.plot_pen_fitted)
        self.assertTrue(self.config(app)["plot_pen_fitted"])
        self.assertEqual(app.plot_step, "pen")
        on[0] = False
        self.printer.gcodes.clear()
        self.assertTrue(app.press("İleri"))
        self.assertEqual(self.sent("OK_PLOT"), ["OK_PLOT_PEN FITTED=1", "OK_PLOT_GOTO_ZERO"])
        self.assertEqual(self.macro()["pen_fitted"], 1)

    def test_motors_off_or_klipper_restart_ends_the_measurement(self):
        for step, pen in (("mark", True), ("unpen", True), ("lower", False), ("align", False)):
            self.macro().update(pen_fitted=0, zero_valid=0)
            self.printer.status["toolhead"]["homed_axes"] = ""
            app = self.app_at(step, rinkhals_home=os.path.join(self.tmp.name, "mo_" + step))
            self.printer.status["toolhead"]["homed_axes"] = ""
            app.refresh()
            self.assertEqual(app.plot_step, "prep", step)
            self.assertEqual(app.plot_pen_fitted, pen, step)
            self.assertEqual(app.plot_zero_lost, pen, step)
            self.assertEqual(self.sent("FITTED=", "OK_PLOT_MEASURE", "NUDGE"), [], step)

    def test_fast_arrow_taps_queue_one_move(self):
        held = []
        app = self.make_app(measured=False, run_async=held.append)
        app.plot_active, app.plot_step = True, "align"
        app._plot_synced = True
        self.printer.status["toolhead"]["homed_axes"] = "xyz"
        self.macro().update(mark_valid=1)
        self.printer.plot_nudged = [0.0, 0.0]
        app.refresh()
        for sign in (1, 1, 1, 1, -1):
            app.plot_nudge("X", sign)
        self.assertFalse(app.plot_measure_save(), "Tamam must wait for the moves")
        self.assertEqual(len(held), 1)
        held.pop(0)()
        self.assertEqual(self.printer.gcodes, ["OK_PLOT_NUDGE X=1 Y=0", "OK_PLOT_NUDGE X=-1 Y=0"])

    @unittest.skipUnless(render_pil.ui_font_available(), "needs AlibabaSans-Regular.ttf")
    def test_measure_pages_fit_in_all_three_languages(self):
        for lang in i18n.language_codes():
            app = self.make_app(lang=lang, measured=False, rinkhals_home=os.path.join(self.tmp.name, "pm_" + lang))
            app.plot_active, app.plot_pen_fitted, app._plot_synced = True, True, True
            self.printer.status["toolhead"]["homed_axes"] = "xyz"
            self.macro().update(active=1, pen_fitted=1, zero_valid=1)
            app.refresh()
            app.open("plotter")
            for step in ("mark", "unpen", "lower", "align"):
                app.plot_step = step
                _assert_layout_fits(self, app, "%s:plot_%s" % (lang, step))
            app.plot_step = "pen"
            app.plot_offset_note = (-23.4, -17.8)
            _assert_layout_fits(self, app, "%s:plot_pen_measured" % lang)
            app.plot_step = "unpen"
            self.assertTrue(app.press(app.tr("Kalemi çıkardım")))
            _assert_layout_fits(self, app, "%s:plot_unpen_confirm" % lang)
            app.modal = None
            app.open("plot_settings")
            _assert_layout_fits(self, app, "%s:plot_settings_measure" % lang)
            app.back()
            self.macro().update(zero_valid=0)
            app.refresh()
            app.plot_step = "mark"
            _assert_layout_fits(self, app, "%s:plot_mark_no_zero" % lang)



class PlotterAreaTests(PlotterTestCase):
    """The writable area is shown once with the pen; drawings are fitted into it."""

    def config(self, app):
        with open(self.config_path(app), "r", encoding="utf-8") as fh:
            return json.load(fh)

    def at_area(self, **kwargs):
        kwargs.setdefault("measured", False)
        kwargs.setdefault("area", None)
        app = self.make_app(**kwargs)
        app.plot_open()
        for text in ("İleri", "İleri", "Kâğıda değdi"):
            self.assertTrue(app.press(app.tr(text)), text)
        self.assertEqual(app.plot_step, "area")
        return app

    def pen(self):
        pos, pm = self.printer.status["gcode_move"]["position"], self.printer.status["gcode_macro _OK_PLOT"]
        return round(pos[0] + pm["offset_x"], 2), round(pos[1] + pm["offset_y"], 2)

    def show(self, app, corners):
        for x, y in corners:
            px, py = self.pen()
            self.printer.run_gcode("OK_PLOT_HOVER DX=%.3f DY=%.3f" % (x - px, y - py))
            self.assertTrue(app.press(app.tr("Bu köşe")))

    def test_four_corners_once_then_never_again(self):
        app = self.at_area()
        self.assertEqual(self.pen(), (48.0, 5.0), "starts inside an A4 sheet at the front right corner, off the cutter")
        self.assertIn("1 / 4", self.texts(app))
        self.assertIsNone(self.buttons(app)["Geri"].action)

        self.printer.gcodes.clear()
        self.assertTrue(app.press("50")); self.assertTrue(app.press("X+"))
        self.assertTrue(app.press("1")); self.assertTrue(app.press("Y+")); self.assertTrue(app.press("X-"))
        self.assertEqual(self.printer.gcodes, ["OK_PLOT_HOVER DX=50", "OK_PLOT_HOVER DY=1", "OK_PLOT_HOVER DX=-1"])
        self.assertEqual(self.pen(), (97.0, 6.0))

        self.assertTrue(app.press("Bu köşe"))
        self.assertEqual(self.pen(), (250.0, 6.0), "the guess stops where the pen cannot go")
        self.show(app, [(197.0, 6.0)])
        self.assertIn("3 / 4", self.texts(app))
        self.assertEqual(self.pen()[0], 197.0)
        self.show(app, [(197.0, 106.0)])
        self.assertEqual(self.pen(), (97.0, 106.0), "the last corner follows from the other three")
        self.assertTrue(app.press("Bu köşe"))
        self.assertEqual(app.plot_step, "file", "no pen measurement when the corners were shown")
        self.assertEqual([round(v, 3) for v in app.plot_area_rect()], [147.0, 56.0, 100.0, 100.0, 0.0])
        saved = self.config(app)
        self.assertEqual(saved["plot_area_mode"], "points")
        self.assertEqual(saved["plot_area_points"][0], [49.0, 62.0])

        again = self.make_app(measured=False, area=None)
        self.assertEqual(again.plot_area_rect(), app.plot_area_rect())
        again.plot_open()
        self.assertTrue(again.press("Kalemi çıkardım"))
        for text in ("İleri", "İleri"):
            self.assertTrue(again.press(text))
        self.assertIn("OK_PLOT_GOTO_ZERO X=147.0 Y=56.0", self.printer.gcodes)
        self.assertTrue(again.press("Kâğıda değdi"))
        self.assertEqual(again.plot_step, "file")

    def test_skip_means_front_right_corner_and_stays(self):
        app = self.at_area()
        self.assertTrue(app.press("Atla"))
        self.assertEqual(app.plot_step, "mark", "only this way needs the measured pen position")
        self.assertIsNone(app.plot_area_rect())
        self.assertEqual(self.config(app)["plot_area_mode"], "corner")
        self.assertEqual(self.make_app(measured=False, area=None).plot_area_mode, "corner")
        self.assertTrue(app.press("Atla"))
        app.plot_step = "pen"
        self.assertTrue(any("sağ ön köşesine" in t for t in self.texts(app)))

    def test_back_undoes_a_corner_and_leaves_a_saved_area_alone(self):
        app = self.at_area()
        self.show(app, [(60.0, 20.0)])
        self.assertTrue(app.press("Geri"))
        self.assertEqual((app.plot_corner_index, self.pen()), (0, (60.0, 20.0)))
        self.show(app, [(60, 20), (200, 20), (200, 150), (60, 150)])
        rect = app.plot_area_rect()
        app.open("plot_settings")
        self.assertIn("140 x 130 mm", [i.widget.sub for i in app.layout() if getattr(i.widget, "sub", None)])
        self.assertTrue(app.press("Yazı alanı"))
        self.assertEqual((app.plot_step, self.pen()), ("area", (60.0, 20.0)), "starts from the last area")
        self.show(app, [(70, 20)])
        self.assertTrue(app.press("Geri")); self.assertTrue(app.press("Geri"))
        self.assertEqual((app.plot_step, app.plot_area_rect()), ("file", rect))

    def test_corners_in_the_wrong_order_start_over(self):
        app = self.at_area()
        self.show(app, [(200, 20), (60, 20), (60, 150), (200, 150)])
        self.assertEqual((app.plot_step, app.plot_corner_index, app.plot_area_mode), ("area", 0, ""))
        self.assertIn("baştan gösterin", app.message)

    def test_arrow_at_the_end_of_the_reach_says_so(self):
        app = self.at_area()
        self.assertTrue(app.press("50"))
        self.assertTrue(app.press("Y-"))
        self.assertEqual(self.pen()[1], 0.0)
        self.assertIn("ileri gidemez", app.message)

    def test_real_converter_fits_into_a_tilted_area_and_frame_is_tilted(self):
        app = self.at_area()
        app._plot_convert_cmd = None
        with open(os.path.join(self.gcodes_dir, "logo.gcode"), "w", encoding="utf-8") as fh:
            fh.write("G21\nG90\nG0 Z5\nG0 X0 Y0\nG1 Z-1\nG1 X200 Y0\nG1 X200 Y100\nG1 X0 Y100\nG1 X0 Y0\nG0 Z5\n")
        c, s = math.cos(math.radians(8)), math.sin(math.radians(8))
        self.show(app, [(90 + c * x - s * y, 30 + s * x + c * y) for x, y in ((0, 0), (100, 0), (100, 80), (0, 80))])
        app.refresh_files()
        self.assertTrue(app.press("logo.gcode"))
        self.assertEqual(app.plot_step, "frame", app.plot_error)
        res = app.plot_result
        self.assertAlmostEqual(res["scale"], 0.5, places=2)
        self.assertAlmostEqual(res["width"], 100.0, places=1)
        self.assertAlmostEqual(res["angle"], 8.0, places=1)
        self.assertTrue(any(t.startswith("%5") or t == "%50" for t in self.texts(app)))
        self.printer.gcodes.clear()
        self.assertTrue(app.press("Çerçeveyi göster"))
        self.assertRegex(self.printer.gcodes[0], r"^OK_PLOT_FRAME X1=\S+ Y1=\S+ X2=\S+ Y2=\S+ X3=\S+ Y3=\S+ X4=\S+ Y4=\S+$")

    def test_shown_area_is_used_whatever_the_placement_was(self):
        """23 Dec: the placement was "in the file", so every file was refused after the area had been shown."""
        app = self.at_area()
        app.plot_placement = "keep"
        self.show(app, [(57.0, 0.0), (250.0, 0.0), (250.0, 198.0), (57.0, 198.0)])
        self.assertEqual(app.plot_placement, "center")
        self.assertEqual(self.config(app)["plot_placement"], "center")

        app.plot_placement = "keep"  # as saved on that printer
        app._plot_convert_cmd = None
        for w, h, x, y in ((100, 120, 0, 0), (150, 165, 0, 0), (900, 700, -400, -300), (50, 50, 80, 60)):
            with open(os.path.join(self.gcodes_dir, "logo.gcode"), "w", encoding="utf-8") as fh:
                fh.write("G21\nG90\nG0 Z5\nG0 X%d Y%d\nG1 Z-1\nG1 X%d Y%d\nG0 Z5\n" % (x, y, x + w, y + h))
            app.plot_step = "file"
            app.refresh_files()
            self.assertTrue(app.press("logo.gcode"))
            self.assertEqual((app.plot_step, app.plot_error), ("frame", ""))
            lo, hi = app.plot_result["min"], app.plot_result["max"]
            self.assertTrue(57 <= lo[0] and 0 <= lo[1] and hi[0] <= 250 and hi[1] <= 198, (lo, hi))
            self.assertEqual(app.plot_result["placed"], "keep" if x == 80 else "center")
        self.assertEqual(lo, [80.0, 60.0])

    def test_offset_typed_after_the_area_never_refuses_files(self):
        app = self.at_area()
        self.show(app, [(57, 0), (250, 0), (250, 200), (57, 200)])
        for x, y in ((90.0, -90.0), (-90.0, 90.0), (60.0, 0.0)):
            app.plot_offset_x, app.plot_offset_y = x, y
            rect, area = app.plot_area_rect(), app.plot_area()
            self.assertIsNotNone(rect)
            self.assertGreaterEqual(rect[0] - rect[2] / 2, area[0] - 1e-6)
            self.assertLessEqual(rect[0] + rect[2] / 2, area[2] + 1e-6)
            self.assertGreaterEqual(rect[1] - rect[3] / 2, area[1] - 1e-6)
            self.assertLessEqual(rect[1] + rect[3] / 2, area[3] + 1e-6)

    def test_new_offset_keeps_the_nozzle_corners(self):
        app = self.at_area()
        self.show(app, [(60, 20), (200, 20), (200, 150), (60, 150)])
        app.set_plot_setting("plot_offset_x", 50.0)
        self.assertEqual([round(v, 2) for v in app.plot_area_rect()], [132.0, 85.0, 140.0, 130.0, 0.0])

    def test_motors_off_and_failed_move(self):
        app = self.at_area()
        self.printer.fail_next_gcode = "klipper says no"
        self.assertTrue(app.press("X+"))
        self.assertEqual(app.plot_step, "area")
        self.printer.status["toolhead"]["homed_axes"] = ""
        app.refresh()
        self.assertEqual(app.plot_step, "prep")

    def test_broken_saved_area_is_asked_again(self):
        path = self.config_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        for bad in ([[1, 2]], "x", [[0, 0], [1, 0], [1, 1], [0, 1]], [["a", 1]] * 4, None):
            with open(path, "w", encoding="utf-8") as fh:
                json.dump({"plot_area_mode": "points", "plot_area_points": bad}, fh)
            self.assertEqual(self.make_app(measured=False, area=None).plot_area_mode, "", bad)

    @unittest.skipUnless(render_pil.ui_font_available(), "needs AlibabaSans-Regular.ttf")
    def test_area_pages_fit_in_all_three_languages(self):
        for lang in i18n.language_codes():
            app = self.at_area(lang=lang, rinkhals_home=os.path.join(self.tmp.name, "area_" + lang))
            for i in range(4):
                app._plot_corners = [(0.0, 60.0)] * i
                _assert_layout_fits(self, app, "%s:area_%d" % (lang, i))
            app._plot_corners = []
            for mode in ("", "corner", "points"):
                app.plot_area_mode = mode
                app.plot_area_points = [(0.0, 60.0), (190.0, 60.0), (190.0, 250.0), (0.0, 250.0)]
                app.plot_step = "pen"
                _assert_layout_fits(self, app, "%s:pen_%s" % (lang, mode))
                app.open("plot_settings")
                _assert_layout_fits(self, app, "%s:settings_%s" % (lang, mode))
                app.back()
            app.plot_src_path, app.plot_dst_rel, app.plot_step = "logo.gcode", "plotter-hazir/a.gcode", "frame"
            app.plot_result = {"min": [20, 30], "max": [120, 110], "width": 100.0, "height": 80.0, "seconds": 9500.0,
                               "strokes": 1200, "pen_changes": 2, "scale": 0.52}
            for zero in (1, 0):
                self.printer.status["gcode_macro _OK_PLOT"]["zero_valid"] = zero
                app.refresh()
                app.plot_step = "frame"
                _assert_layout_fits(self, app, "%s:frame_scaled_%d" % (lang, zero))
            self.printer.status["gcode_macro _OK_PLOT"].update(pen_fitted=0, active=0)
            self.printer.status["toolhead"]["homed_axes"] = ""


if __name__ == "__main__":
    unittest.main()
