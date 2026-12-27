"""Behavior, safety, subprocess, i18n and 272x480 layout tests for Plotter mode (Task C)."""

import json
import math
import os
import re
import sys
import tempfile
import unittest
from unittest import mock

from fake_moonraker import FakePrinter, FakeWifiManager, serve
from kobra_screen import i18n, render_pil, screens, usb_files
from kobra_screen.app import App
from kobra_screen.moonraker import Moonraker, MoonrakerError
from kobra_screen.widgets import Button, Label, button_label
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
    "corners": [[20.0, 30.0], [120.0, 30.0], [120.0, 110.0], [20.0, 110.0]],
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

    def make_app(self, measured=True, paper="corner", **kwargs):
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
        if paper is not None:  # None: whatever was saved ("" on a new screen, which then asks for the A4 sheet)
            app.plot_paper_mode = paper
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
            "OK_PLOT_FRAME X1=20.00 Y1=30.00 X2=120.00 Y2=30.00 X3=120.00 Y3=110.00 X4=20.00 Y4=110.00" in g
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
            "pen_z": 0.0, "zero_z": 0.0, "offset_x": 0.0, "offset_y": 0.0, "lift": 3.0,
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
            "pen_z": 0.0, "zero_z": 0.0, "offset_x": 0.0, "offset_y": 0.0, "lift": 3.0,
        }
        app.refresh()
        self.assertEqual(app.plot_step, "prep")
        self.assertTrue(app.plot_pen_fitted)
        self.assertTrue(any("OK_PLOT_MODE ENABLE=1" in g and "PEN=1" in g for g in self.printer.gcodes))
        self.assertFalse(app.gcode("G28"))

    def test_klipper_restart_during_a_paused_pen_change_starts_over_with_the_paper(self):
        app = self.app
        app.plot_open()
        for text in ("İleri", "İleri", "Kâğıda değdi"):
            self.assertTrue(app.press(text), text)
        with mock.patch.dict(os.environ, {"FAKE_PLOT_MODE": "ok"}):
            self.assertTrue(app.press("logo.gcode"))
        for text in ("Çizimi başlat", "Duraklat", "Kalem değiştir", "İleri"):
            self.assertTrue(app.press(text), text)
        self.assertEqual((app.plot_step, app.plot_paused_change), ("zero", True))

        self.printer.klippy = "startup"
        app.refresh()
        self.printer.status["print_stats"].update(state="standby", filename="")
        self.printer.status["toolhead"]["homed_axes"] = ""
        self.printer.status["gcode_macro _OK_PLOT"].update(active=0, zero_valid=0, mesh_ready=0, in_plot=0)
        self.printer.klippy = "ready"
        app.refresh()
        self.assertEqual(app.plot_step, "prep")
        for text in ("Kalemi çıkardım", "İleri"):
            self.assertTrue(app.press(text), text)
        self.assertEqual(app.plot_step, "pen")
        self.assertFalse(any("Kâğıda dokunmayın" in t for t in self.texts()), self.texts())
        self.assertTrue(any("A4'ü dik koyun" in t for t in self.texts()), self.texts())
        for text in ("İleri", "Kâğıda değdi"):
            self.assertTrue(app.press(text), text)
        self.assertEqual(app.plot_step, "file")

    def test_plot_settings_persist_and_sync_to_klipper(self):
        app = self.app
        app.plot_active = True
        self.printer.gcodes.clear()
        self.assertTrue(app.set_plot_setting("plot_lift", 4.5))
        self.assertTrue(app.set_plot_setting("plot_offset_x", 20.0))
        self.assertTrue(app.set_plot_setting("plot_offset_y", -15.0))
        self.assertTrue(app.set_plot_setting("plot_draw_speed", 40.0))
        self.assertTrue(app.set_plot_setting("plot_travel_speed", 120.0))
        self.assertTrue(app.set_plot_setting("plot_placement", "center"))
        self.assertTrue(any("OFFSET_X=20.00" in g and "OFFSET_Y=-15.00" in g and "LIFT=4.50" in g for g in self.printer.gcodes))

        app2 = self.make_app()
        self.assertEqual(app2.plot_lift, 4.5)
        self.assertEqual(app2.plot_offset_x, 20.0)
        self.assertEqual(app2.plot_offset_y, -15.0)
        self.assertEqual(app2.plot_draw_speed, 40.0)
        self.assertEqual(app2.plot_travel_speed, 120.0)
        self.assertEqual(app2.plot_placement, "center")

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


    def test_run_page_shows_only_the_fine_adjustment_of_z(self):
        """While drawing, the Z offset of Klipper is the pen zero plus the adjustment."""
        app = self.app
        app.plot_open()
        for text in ("İleri", "İleri", "Kâğıda değdi"):
            self.assertTrue(app.press(text), text)
        with mock.patch.dict(os.environ, {"FAKE_PLOT_MODE": "ok"}):
            self.assertTrue(app.press("logo.gcode"))
        self.assertTrue(app.press("Çizimi başlat"))
        app.refresh()
        origin = self.printer.status["gcode_move"]["homing_origin"]
        self.assertEqual(origin[2], 80.0)
        self.assertIn("+0.00 mm", self.texts())
        for text in ("-0.05", "-0.05", "+0.01"):
            self.assertTrue(app.press(text))
        app.refresh()
        self.assertAlmostEqual(origin[2], 79.91)
        self.assertIn("-0.09 mm", self.texts())
        for text in ("+0.05", "+0.05", "-0.01"):
            self.assertTrue(app.press(text))
        app.refresh()
        self.assertIn("+0.00 mm", self.texts())
        origin[2] = 80.0 - 1e-14  # what is left of adding and taking away in Klipper
        app.refresh()
        self.assertIn("+0.00 mm", self.texts())
        # a pause and Devam take the adjustment over into pen_z, but the pen still runs that much lower
        for text in ("-0.05", "-0.05", "Duraklat", "Devam", "Duraklat"):
            self.assertTrue(app.press(text), text)
            app.refresh()
        self.assertAlmostEqual(self.printer.status["gcode_macro _OK_PLOT"]["pen_z"], 79.9)
        self.assertIn("-0.10 mm", self.texts())
        # another pen has its own zero
        for text in ("Kalem değiştir", "İleri", "-1 mm", "Kâğıda değdi"):
            self.assertTrue(app.press(text), text)
        self.assertEqual(app.plot_step, "run")
        self.assertIn("+0.00 mm", self.texts())
        self.assertTrue(app.press("Durdur"))
        self.assertTrue(app.press("Evet"))
        app.refresh()
        self.assertEqual(origin[2], 0.0)

    def test_fine_adjustment_tapped_after_the_drawing_ended_changes_nothing(self):
        """The last poll still says "printing": the Z offset is the one of normal prints again."""
        app = self.app
        app.plot_open()
        for text in ("İleri", "İleri", "Kâğıda değdi"):
            self.assertTrue(app.press(text), text)
        with mock.patch.dict(os.environ, {"FAKE_PLOT_MODE": "ok"}):
            self.assertTrue(app.press("logo.gcode"))
        self.assertTrue(app.press("Çizimi başlat"))
        app.refresh()
        self.printer.status["print_stats"]["state"] = "complete"
        self.printer._plot_end()
        self.assertTrue(app.press("-0.05"))
        self.assertEqual(self.printer.status["gcode_move"]["homing_origin"][2], 0.0)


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
                "corners": [[20.0, 30.0], [120.0, 30.0], [120.0, 110.0], [20.0, 110.0]], "width": 100.0, "height": 80.0,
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
        app.plot_result = {"corners": [[10, 10], [50, 10], [50, 50], [10, 50]], "width": 40, "height": 40, "seconds": 10}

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
                "corners": [[10.0, 10.0], [90.0, 10.0], [90.0, 70.0], [10.0, 70.0]], "width": 80.0, "height": 60.0,
                "seconds": 90.0, "strokes": 64, "pen_changes": 0,
            }
            texts0 = self.texts(app)
            self.assertIn("64", texts0, lang)
            self.assertNotIn("64 · 0", texts0, lang)
            self.assertNotIn(change_lbl, texts0, lang)

            # pen_changes > 0: show strokes as plain count and pen changes on a separate row
            app.plot_result = {
                "corners": [[10.0, 10.0], [90.0, 10.0], [90.0, 70.0], [10.0, 70.0]], "width": 80.0, "height": 60.0,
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
        "corners": [[20.0, 30.0], [120.0, 30.0], [120.0, 110.0], [20.0, 110.0]], "width": 100.0, "height": 80.0,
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

    def assert_reach(self, app, want):
        for got, value in zip(app.plot_reach(), want):
            self.assertAlmostEqual(got, value, places=6)

    def test_pen_position_defaults_to_the_holder_model_until_measured(self):
        def start(cfg):
            path = self.config_path()
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(cfg, fh)
            return self.make_app(measured=False)

        old = start({"plot_offset_x": 0.0, "plot_offset_y": 0.0, "plot_offset_measured": False})
        self.assertEqual((old.plot_offset_x, old.plot_offset_y), (48.0, -56.0))
        self.assert_reach(old, (28.55, -61.95, 326.45, 203.95))
        own = start({"plot_offset_x": 51.5, "plot_offset_y": -58.0, "plot_offset_measured": True})
        self.assertEqual((own.plot_offset_x, own.plot_offset_y), (51.5, -58.0))
        self.assert_reach(own, (32.05, -63.95, 329.95, 201.95))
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
        for name in ("Çizimi başlat", "Çerçeveyi göster", "Dosya seç", "Ortala"):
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

    def test_settings_rows_right_after_a_typed_pen_position(self):
        """The last poll still knows the old pen zero: both rows take a new one instead of a refused move."""
        for row, step in (("Kâğıt yeri", "area"), ("Kalem yerini ölç", "mark")):
            app = self.zeroed_app(measured=True, rinkhals_home=os.path.join(self.tmp.name, step))
            app.open("plot_settings")
            jobs = []
            with mock.patch.object(app, "run_async", jobs.append):
                self.assertTrue(app.set_plot_setting("plot_offset_x", app.plot_offset_x + 0.5))
                self.assertFalse(app._plot_zero_invalid())
                self.assertTrue(app.press(row))
                while jobs:
                    jobs.pop(0)()
            self.assertEqual((app.plot_step, app._plot_zero_invalid()), ("zero", True), row)
            self.assertTrue(app.press("Kâğıda değdi"))
            self.assertEqual((app.plot_step, app._plot_zero_invalid()), (step, False))
            app.plot_exit()

    def test_settings_rows_right_after_a_typed_pen_position_after_a_screen_restart(self):
        """The restarted screen is in "prep" while the pen zero in Klipper is still good."""
        for row, step in (("Kâğıt yeri", "area"), ("Kalem yerini ölç", "mark")):
            home = os.path.join(self.tmp.name, step)
            self.zeroed_app(measured=True, rinkhals_home=home)
            app = self.make_app(rinkhals_home=home)
            app.plot_open()
            app.open("plot_settings")
            self.assertEqual((app.plot_step, app._plot_zero_invalid()), ("prep", False))
            jobs = []
            with mock.patch.object(app, "run_async", jobs.append):
                self.assertTrue(app.set_plot_setting("plot_offset_x", app.plot_offset_x + 0.5))
                self.assertTrue(app.press(row))
                while jobs:
                    jobs.pop(0)()
            self.assertEqual(app.plot_step, "zero", row)
            self.assertTrue(app.press("Kâğıda değdi"))
            self.assertEqual((app.plot_step, app._plot_zero_invalid()), (step, False))
            app.plot_exit()

    def press_and_tap(self, app, first, then):
        """Press `first` and tap `then` before every poll, also while the last status still is the one before `first`."""
        poll = app.refresh

        def refresh():
            app.press(then)
            poll()

        with mock.patch.object(app, "refresh", refresh):
            self.assertTrue(app.press(first))

    def test_paper_row_right_after_the_shelf_row(self):
        app = self.zeroed_app(measured=True)
        app.open("plot_settings")
        self.printer.gcodes.clear()
        self.press_and_tap(app, "Ön raf", "Kâğıt yeri")
        self.assertEqual(self.sent("OK_PLOT_HOVER"), [], "Klipper refuses it without a pen zero")
        self.assertEqual((app.plot_step, app.plot_paper_wanted), ("zero", True))
        self.assertTrue(app.press("Kâğıda değdi"))
        self.assertEqual((app.plot_step, app.plot_paper_page), ("area", 1))
        self.assertIsNotNone(self.buttons(app)["Bu köşe"].action)

    def test_skip_right_after_the_pen_zero(self):
        app = self.zeroed_app(measured=True)
        app.plot_step = "done"
        self.assertTrue(app.press("Kalem değiştir"))
        self.assertTrue(app.press("İleri"))
        app.plot_measure_wanted = True
        self.printer.gcodes.clear()
        self.press_and_tap(app, "Kâğıda değdi", "Atla")
        self.assertEqual((app.plot_step, self.sent("OK_PLOT")), ("file", ["OK_PLOT_ZERO"]))

    def test_old_macros_in_klipper_stop_the_plotter_mode(self):
        """After an update Klipper runs the macros of before until it restarts."""
        message = "Makrolar eski, yazıcıyı yeniden başlatın"
        self.macro().pop("zero_z")
        app = self.make_app()
        app.plot_open()
        self.printer.gcodes.clear()
        self.assertTrue(app.press("İleri"))
        self.assertEqual((app.plot_step, app.plot_active, app.message), ("prep", False, message))
        self.assertEqual(self.printer.gcodes, [])
        self.macro()["zero_z"] = 0.0
        app.refresh()
        self.assertTrue(app.press("İleri"))
        self.assertEqual(app.plot_step, "pen")
        app.plot_exit()

        # updated with the pen in: the settings rows lead past the homing
        for row in ("Kâğıt yeri", "Kalem yerini ölç"):
            home = os.path.join(self.tmp.name, row)
            self.zeroed_app(measured=True, rinkhals_home=home)
            self.macro().pop("zero_z")
            app = self.make_app(rinkhals_home=home)
            app.plot_open()
            app.open("plot_settings")
            self.printer.gcodes.clear()
            self.assertTrue(app.press(row))
            self.assertEqual((app.plot_step, app.message, self.printer.gcodes), ("prep", message, []), row)
            app.plot_exit()
            self.macro()["zero_z"] = 0.0

    def test_old_macros_start_no_drawing_after_an_update_past_the_homing(self):
        app = self.zeroed_app(measured=True)
        self.macro().pop("zero_z")
        app.refresh()
        app.plot_step, app.plot_dst_rel = "frame", "plotter-hazir/logo.gcode"
        self.assertFalse(app.plot_start())
        self.assertEqual((app.plot_step, app.message), ("frame", "Makrolar eski, yazıcıyı yeniden başlatın"))
        self.assertNotEqual(self.printer.status["print_stats"].get("state"), "printing")
        self.macro()["zero_z"] = 0.0
        app.refresh()
        self.assertTrue(app.plot_start())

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


class PlotterPaperTests(PlotterTestCase):
    """The pen shows two points of the right long edge of an A4 sheet; drawings go to their place on that sheet."""

    A4_FILE = "G21\nG90\nG0 Z5\nG0 X%g Y%g\nG1 Z-1\nG1 X%g Y%g\nG0 Z5\n"

    def config(self, app=None):
        with open(self.config_path(app), "r", encoding="utf-8") as fh:
            return json.load(fh)

    def write_config(self, cfg):
        path = self.config_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(cfg, fh)

    def zeroed(self, app):
        """From the first page of the plotter through the pen zero."""
        app.plot_open()
        if app.plot_pen_fitted:
            self.assertTrue(app.press(app.tr("Kalemi çıkardım")))
        for text in ("İleri", "İleri", "Kâğıda değdi"):
            self.assertTrue(app.press(app.tr(text)), text)
        return app

    def at_paper(self, front=False, **kwargs):
        kwargs.setdefault("measured", False)
        kwargs.setdefault("paper", None)
        app = self.make_app(**kwargs)
        app.plot_front = front
        self.zeroed(app)
        self.assertEqual((app.plot_step, app.plot_paper_page), ("area", 1))
        return app

    def pen(self):
        pos, pm = self.printer.status["gcode_move"]["position"], self.printer.status["gcode_macro _OK_PLOT"]
        return round(pos[0] + pm["offset_x"], 2), round(pos[1] + pm["offset_y"], 2)

    def put(self, x, y):
        px, py = self.pen()
        self.printer.run_gcode("OK_PLOT_HOVER DX=%.3f DY=%.3f" % (x - px, y - py))
        self.assertEqual(self.pen(), (x, y), "the pen reaches this place")

    def show(self, app, front, rear, button="Bu köşe"):
        self.assertEqual(app.plot_paper_page, 1)
        self.put(*front)
        self.assertTrue(app.press(app.tr(button)))
        self.assertEqual(app.plot_paper_page, 2)
        self.put(*rear)
        self.assertTrue(app.press(app.tr("Tamam")))

    def shown(self, first=(250.0, 0.0), rear=(250.0, 200.0), button="Bu köşe", **kwargs):
        app = self.at_paper(**kwargs)
        self.show(app, first, rear, button)
        self.assertEqual(app.plot_paper_page, 3)
        self.assertTrue(app.press(app.tr("Tamam")))
        self.assertEqual((app.plot_step, app.plot_paper_mode), ("file", "shown"))
        return app

    def assert_pose(self, app, want, places=6):
        for got, value in zip(app.plot_paper_pose(), want):
            self.assertAlmostEqual(got, value, places=places)

    def assert_pose_of_page_3(self, app, want):
        for got, value in zip(app._plot_paper_result()[0], want):
            self.assertAlmostEqual(got, value)

    @staticmethod
    def on_bed(pose, u, v):
        c, s = math.cos(math.radians(pose[2])), math.sin(math.radians(pose[2]))
        return pose[0] + c * u - s * v, pose[1] + s * u + c * v

    def convert(self, app, x0, y0, x1, y1):
        """Real converter; the app ends on the frame page."""
        app._plot_convert_cmd = None
        with open(os.path.join(self.gcodes_dir, "logo.gcode"), "w", encoding="utf-8") as fh:
            fh.write(self.A4_FILE % (x0, y0, x1, y1))
        app.plot_step = "file"
        app.refresh_files()
        self.assertTrue(app.press("logo.gcode"))
        self.assertEqual((app.plot_step, app.plot_error), ("frame", ""))
        return app.plot_result

    # ---- the whole way ----

    def test_first_use_then_a_restart_asks_whether_the_paper_is_still_there(self):
        app = self.make_app(measured=False, paper=None)
        self.assertEqual(app.plot_paper_label(), "Ayarlanmadı")
        app.plot_open()
        self.assertTrue(app.press("İleri"))
        self.assertTrue(any("A4'ü dik koyun" in t and "öne" in t for t in self.texts(app)))
        self.assertTrue(app.press("İleri"))
        self.assertIn("OK_PLOT_GOTO_ZERO", self.printer.gcodes, "nothing shown yet: middle of the table")
        self.assertTrue(app.press("Kâğıda değdi"))
        self.assertEqual((app.plot_step, self.pen()), ("area", (250.0, 0.0)), "where the right front corner should be")
        self.assertIn("1 / 3", self.texts(app))
        self.assertIn("Kalemi kâğıdın SAĞ ÖN köşesine getirin.", self.texts(app))
        self.assertIsNone(self.buttons(app)["Geri"].action)
        self.assertNotIn("Yalnız kenar", self.buttons(app))

        self.printer.gcodes.clear()
        for text in ("1", "X-", "Y+", "50", "Y+", "Y-"):
            self.assertTrue(app.press(text), text)
        self.assertEqual(self.printer.gcodes, [
            "OK_PLOT_HOVER DX=-1", "OK_PLOT_HOVER DY=1", "OK_PLOT_HOVER DY=50", "OK_PLOT_HOVER DY=-50"])
        self.assertTrue(app.press("Bu köşe"))
        self.assertIn("2 / 3", self.texts(app))
        self.assertIn("Kalem arkaya gitti. X- ve X+ ile kâğıdın SAĞ KENARINA hizalayın.", self.texts(app))
        self.assertEqual(self.pen(), (249.0, 203.95), "same edge, as far to the rear as the pen gets")
        self.assertNotIn("Atla", self.buttons(app))
        self.assertTrue(app.press("1"))
        for _ in range(3):
            self.assertTrue(app.press("X-"))
        self.assertTrue(app.press("Tamam"))

        tilt = math.degrees(math.atan2(3.0, 202.95))
        want = (249.0 - 210 * math.cos(math.radians(tilt)), 1.0 - 210 * math.sin(math.radians(tilt)), tilt)
        texts = self.texts(app)
        for text in ("3 / 3", "A4 bulundu", "0.8°", "210 x 203 mm"):
            self.assertIn(text, texts)
        self.assertNotIn("Ön kenar: raf", texts)
        self.assertFalse(any("tablanın dışında" in t for t in texts))
        self.assertEqual(app.plot_paper_mode, "", "not before Tamam")
        self.assertNotIn("shown", self.config(app).values())

        self.printer.gcodes.clear()
        self.assertTrue(app.press("Köşeleri göster"))
        nums = [float(v) for v in re.findall(r"[XY]\d=(\S+)", self.printer.gcodes[0])]
        self.assertTrue(self.printer.gcodes[0].startswith("OK_PLOT_FRAME X1="))
        front, rear = nums[:2], nums[2:4]
        self.assertAlmostEqual(math.dist(front, (249.0, 1.0)), 0.0, places=2)
        self.assertAlmostEqual(rear[1], 203.95, places=2)
        self.assertEqual(app.plot_paper_page, 3)

        self.assertTrue(app.press("Tamam"))
        self.assertEqual(app.plot_step, "file", "a shown sheet needs no pen measurement")
        self.assert_pose(app, want)
        saved = self.config(app)
        self.assertEqual((saved["plot_paper_mode"], saved["plot_paper_edge"]), ("shown", False))
        for got, value in zip(saved["plot_paper"], (want[0] - 48.0, want[1] + 56.0, tilt)):
            self.assertAlmostEqual(got, value, places=6)
        self.assertEqual(app.plot_paper_label(), "A4, gösterildi")

        again = self.make_app(measured=False, paper=None)
        self.assert_pose(again, want)
        again.plot_open()
        self.assertTrue(again.press("Kalemi çıkardım"))
        self.assertTrue(again.press("İleri"))
        self.assertTrue(any("gösterdiğiniz yere" in t for t in self.texts(again)))
        self.printer.gcodes.clear()
        self.assertTrue(again.press("İleri"))
        x, y = (float(v) for v in re.search(r"OK_PLOT_GOTO_ZERO X=(\S+) Y=(\S+)", "\n".join(self.printer.gcodes)).groups())
        mid = [sum(c) / 4.0 for c in zip(*again._plot_paper_corners(again.plot_paper_pose()))]
        self.assertAlmostEqual(math.dist((x, y), mid), 0.0, delta=0.1)
        self.assertTrue(140 < x < 150 and 98 < y < 104, (x, y))
        self.printer.gcodes.clear()
        self.assertTrue(again.press("Kâğıda değdi"))
        self.assertEqual((again.plot_step, again.plot_paper_page), ("area", 3))
        self.assertIn("Kâğıt aynı yerde mi?", self.texts(again))
        self.assertEqual(self.printer.gcodes, ["OK_PLOT_ZERO"], "the pen does not move for the question")
        for text in ("Köşeleri göster", "Tamam"):
            self.assertTrue(again.press(text), text)
        self.assertEqual(again.plot_step, "file")
        self.assert_pose(again, want)

    def test_new_sheet_takes_a_lost_pen_zero_first(self):
        """Typed during a drawing, another pen position voids the zero once the drawing is over."""
        for mode in ("shown", "corner"):
            app = self.shown(rinkhals_home=os.path.join(self.tmp.name, mode))
            app.plot_paper_mode, app.plot_mark_skipped = mode, True
            with mock.patch.dict(os.environ, {"FAKE_PLOT_MODE": "ok"}):
                self.assertTrue(app.press("logo.gcode"))
            self.assertTrue(app.press("Çizimi başlat"))
            app.refresh()
            self.assertTrue(app.set_plot_setting("plot_offset_x", 46.0))
            self.printer.status["print_stats"]["state"] = "complete"
            app.refresh()
            self.assertEqual((app.plot_step, app.plot_paper_mode, app._plot_zero_invalid()), ("done", mode, True))
            self.assertTrue(app.press("Yeni kâğıt"))
            self.assertEqual(app.plot_step, "zero", mode)
            self.assertTrue(app.press("Kâğıda değdi"))
            if mode == "shown":
                self.assertEqual((app.plot_step, app.plot_paper_page), ("area", 3))
                for text in ("Köşeleri göster", "Tamam", "Baştan"):
                    self.assertIsNotNone(self.buttons(app)[text].action, text)
                self.assertTrue(app.press("Tamam"))
            with mock.patch.dict(os.environ, {"FAKE_PLOT_MODE": "ok"}):
                self.assertTrue(app.press("logo.gcode"))
            self.assertIsNotNone(self.buttons(app)["Çizimi başlat"].action, "the file is chosen only once")
            app.plot_exit()

    def test_new_sheet_asks_for_a_shown_paper_only(self):
        app = self.shown()
        pose = app.plot_paper_pose()
        app.plot_step = "done"
        self.printer.gcodes.clear()
        self.assertTrue(app.press("Yeni kâğıt"))
        self.assertEqual((app.plot_step, app.plot_paper_page), ("area", 3))
        self.assertIn("Kâğıt aynı yerde mi?", self.texts(app))
        self.assertEqual(self.printer.gcodes, [])
        self.assertTrue(app.press("Tamam"))
        self.assertEqual((app.plot_step, app.plot_paper_pose()), ("file", pose))

        app.plot_step = "done"
        self.assertTrue(app.press("Yeni kâğıt"))
        self.assertTrue(app.press("Baştan"))
        self.show(app, (248.0, 5.0), (248.0, 200.0))
        self.assertTrue(app.press("Tamam"))
        self.assert_pose(app, (38.0, 5.0, 0.0))

        app.plot_paper_skip()  # nothing to skip on the file page
        self.assertEqual(app.plot_paper_mode, "shown")
        app.plot_paper_mode, app.plot_step = "corner", "done"
        self.assertTrue(app.press("Yeni kâğıt"))
        self.assertEqual(app.plot_step, "file")

    def test_skip_takes_the_corner_of_the_table_or_of_the_shelf(self):
        app = self.at_paper()
        app.plot_placement = "center"
        self.assertTrue(app.press("Atla"))
        self.assertIn("sağ ön köşeye", app.message)
        self.assertEqual(app.plot_step, "mark", "only this way needs the measured pen position")
        self.assertEqual((app.plot_paper_mode, app.plot_placement), ("corner", "center"))
        self.assertEqual(self.config(app)["plot_paper_mode"], "corner")
        self.assertEqual(app.plot_paper_pose(), (40.0, 0.0, 0.0))
        self.assertEqual(app.plot_paper_label(), "A4, sağ ön köşe")
        self.assertTrue(app.press("Atla"))
        app.plot_step = "pen"
        self.assertTrue(any("A4'ü dik koyun" in t for t in self.texts(app)))
        self.assertTrue(app.press("İleri"))
        self.assertTrue(app.press("Kâğıda değdi"))
        self.assertEqual(app.plot_step, "file", "not asked again")
        again = self.make_app(measured=False, paper=None)
        self.assertEqual((again.plot_paper_mode, again.plot_placement), ("corner", "center"))

        shelf = self.at_paper(front=True, rinkhals_home=os.path.join(self.tmp.name, "shelf"))
        self.assertTrue(shelf.press("Atla"))
        self.assertIn("rafın ön kenarına", shelf.message)
        self.assertEqual(shelf.plot_step, "file", "the nozzle must not come down onto the board")
        self.assertEqual(shelf.plot_paper_pose(), (40.0, -76.5, 0.0))
        self.assertEqual(shelf.plot_paper_label(), "A4, raf kenarı")

    def test_back_on_page_2_and_page_1(self):
        app = self.at_paper()
        self.assertFalse(app.plot_paper_back(), "never set: there is nothing to go back to")
        self.put(245.0, 10.0)
        self.assertTrue(app.press("Bu köşe"))
        self.assertTrue(app.press("Geri"))
        self.assertEqual((app.plot_paper_page, self.pen()), (1, (245.0, 10.0)), "back at the first point")
        self.assertIsNone(self.buttons(app)["Geri"].action)
        self.show(app, (245.0, 10.0), (240.0, 200.0))
        self.assertTrue(app.press("Tamam"))
        pose, saved = app.plot_paper_pose(), self.config(app)

        app.open("plot_settings")
        self.assertIn("A4, gösterildi", [i.widget.sub for i in app.layout() if getattr(i.widget, "sub", None)])
        self.assertTrue(app.press("Kâğıt yeri"))
        self.assertEqual((app.plot_step, app.plot_paper_page, self.pen()), ("area", 1, (245.0, 10.0)),
                         "starts from the last sheet")
        self.assertTrue(app.press("Bu köşe"))
        x, y = self.pen()
        self.assertEqual(y, 203.95)
        self.assertAlmostEqual(x, 245.0 - 193.95 * 5.0 / 190.0, places=1, msg="along the edge of the last sheet")
        self.assertTrue(app.press("Geri"))
        self.assertTrue(app.press("Geri"))
        self.assertEqual((app.plot_step, app.plot_paper_mode, app.plot_paper_pose()), ("file", "shown", pose))
        self.assertEqual(self.config(app), saved)
        self.assertFalse(app.plot_paper_wanted)

    def test_result_page_keeps_the_old_sheet_until_ok(self):
        app = self.shown()
        pose, saved = app.plot_paper_pose(), self.config(app)
        app.plot_start_paper()
        self.show(app, (240.0, 20.0), (240.0, 200.0))
        self.assertEqual(app.plot_paper_page, 3)
        self.assertIn("A4 bulundu", self.texts(app))
        self.assertEqual((app.plot_paper_pose(), self.config(app)), (pose, saved))
        self.printer.gcodes.clear()
        self.assertTrue(app.press("Köşeleri göster"))
        self.assertIn("X1=240.00 Y1=20.00", self.printer.gcodes[0], "the corners of the new one")
        self.assertTrue(app.press("Baştan"))
        self.assertEqual((app.plot_paper_page, self.pen()), (1, (250.0, 0.0)))
        self.assertTrue(app.press("Geri"))
        self.assertEqual((app.plot_step, app.plot_paper_pose(), self.config(app)), ("file", pose, saved))

        app.plot_start_paper()
        self.show(app, (240.0, 20.0), (240.0, 200.0))
        self.printer.status["toolhead"]["homed_axes"] = ""
        app.refresh()
        self.assertEqual((app.plot_step, app.plot_paper_pose()), ("prep", pose), "motors off: not kept")
        again = self.make_app(measured=False, paper=None)
        self.assertEqual(again.plot_paper_pose(), pose)

    def test_points_that_are_no_right_edge_start_over(self):
        message = "Noktalar A4 kâğıda uymuyor. Kâğıdın SAĞ kenarını gösterin"
        app = self.at_paper()
        bad = {
            "left edge": ((40.0, 0.0), (40.0, 200.0)),
            "too close": ((250.0, 0.0), (250.0, 90.0)),
            "too skewed": ((250.0, 0.0), (190.0, 200.0)),
            "wrong way round": ((250.0, 200.0), (250.0, 0.0)),
        }
        for name, points in bad.items():
            self.show(app, *points)
            self.assertEqual((app.plot_step, app.plot_paper_page, app.plot_paper_mode), ("area", 1, ""), name)
            self.assertIn(message, self.texts(app), name)
            self.assertEqual(self.pen(), (250.0, 0.0), name)
        self.show(app, (250.0, 0.0), (250.0, 200.0))
        self.assertNotIn(message, self.texts(app))
        self.assertTrue(app.press("Tamam"))
        pose = app.plot_paper_pose()
        app.plot_start_paper()
        self.show(app, *bad["left edge"])
        self.assertEqual((app.plot_paper_page, app.plot_paper_pose()), (1, pose), "the old sheet stays")
        self.assertIsNotNone(self.buttons(app)["Geri"].action)

    def test_arrows_reach_every_axis_limit_on_both_pages(self):
        for front in (False, True):
            app = self.at_paper(front=front, rinkhals_home=os.path.join(self.tmp.name, "lim_%d" % front))
            for page in (1, 2):
                if page == 2:
                    self.put(250.0, 0.0)
                    self.assertTrue(app.press("Bu köşe"))
                self.assertEqual(app.plot_paper_page, page)
                self.assertTrue(app.press("50"))
                for arrow, axis, limit in (("X-", 0, 28.55), ("X+", 0, 326.45), ("Y-", 1, -61.95), ("Y+", 1, 203.95)):
                    app.message = ""
                    for _ in range(8):
                        self.assertTrue(app.press(arrow))
                    self.assertEqual(self.pen()[axis], limit, (front, page, arrow))
                    self.assertIn("ileri gidemez", app.message)

    # ---- front shelf ----

    def test_front_shelf_edge_and_corner_buttons(self):
        app = self.at_paper(front=True)
        self.assertEqual(self.pen(), (250.0, -61.95), "the corner at Y -76.5 is out of reach")
        self.assertTrue(any("Yetişmiyorsa yalnız sağ kenara hizalayın." in t for t in self.texts(app)))
        self.assertTrue(app.press("Yalnız kenar"))
        self.assertEqual(self.pen(), (250.0, 203.95))
        self.assertTrue(app.press("Tamam"))
        self.assertIn("Ön kenar: raf", self.texts(app))
        self.assertIn("210 x 266 mm", self.texts(app))
        self.assertFalse(any("tablanın dışında" in t for t in self.texts(app)), "the shelf carries the paper there")
        self.assertTrue(app.press("Tamam"))
        self.assertTrue(app.plot_paper_edge)
        self.assert_pose(app, (40.0, -76.5, 0.0))

        # a point that is a little off the limit does not become a corner by itself
        app.plot_start_paper()
        self.show(app, (250.0, -60.0), (250.0, 193.0), "Yalnız kenar")
        self.assertTrue(app.press("Tamam"))
        self.assert_pose(app, (40.0, -76.5, 0.0))

        app.plot_start_paper()
        self.show(app, (246.0, -50.0), (246.0, 190.0), "Bu köşe")
        self.assertNotIn("Ön kenar: raf", self.texts(app))
        self.assertTrue(app.press("Tamam"))
        self.assertFalse(app.plot_paper_edge)
        self.assert_pose(app, (36.0, -50.0, 0.0))

        # and at the limit it is one when the user says so
        app.plot_start_paper()
        self.show(app, (246.0, -61.95), (246.0, 203.95), "Bu köşe")
        self.assert_pose_of_page_3(app, (36.0, -61.95, 0.0))
        self.assertTrue(app.press("Baştan"))
        self.assertTrue(app.press("Geri"))
        again = self.make_app(measured=False, paper=None)
        self.assertTrue(again.plot_front)
        self.assert_pose(again, (36.0, -50.0, 0.0))

    def test_front_shelf_toggle_starts_over_and_draws_in_front_of_the_table(self):
        app = self.shown()
        app.open("plot_settings")
        self.printer.gcodes.clear()
        self.assertTrue(app.press("Ön raf"))
        self.assertTrue(app.plot_front and self.config(app)["plot_front"])
        self.assertTrue(any(re.search(r"^OK_PLOT_MODE ENABLE=1 PEN=1 .* FRONT=60$", g, re.M) for g in self.printer.gcodes),
                        self.printer.gcodes)
        self.assertEqual(self.printer.status["gcode_macro _OK_PLOT"]["front"], 60.0)
        # the paper lies higher and elsewhere now: neither the old pen zero nor the old sheet may be used
        self.assertEqual((app.plot_step, app.plot_paper_mode, app.plot_paper), ("pen", "", None))
        self.assertEqual((self.config(app)["plot_paper_mode"], self.config(app)["plot_paper"]), ("", None))
        self.assertTrue(any(g.endswith("OK_PLOT_PRESENT") for g in self.printer.gcodes), self.printer.gcodes)
        app.refresh()
        self.assertTrue(app._plot_zero_invalid())
        app.back()
        self.assertTrue(any("arkaya" in t and "rafın ön kenarına" in t for t in self.texts(app)),
                        "says where shelf, spacer, board and paper go")
        self.assertTrue(app.press("İleri")); app.refresh()
        self.assertTrue(app.press("Kâğıda değdi")); app.refresh()
        self.show(app, (250.0, -61.95), (250.0, 203.95), "Yalnız kenar")
        self.assertTrue(app.press("Tamam"))
        res = self.convert(app, 10, 20, 200, 270)
        self.assertEqual((res["placed"], res["scale"], res["min"], res["max"]),
                         ("page", 1.0, [50.0, -56.5], [240.0, 193.5]))

        # a screen restart keeps it, and leaving asks for the shelf too: a print would run into it
        self.assertTrue(self.make_app(measured=False, paper=None).plot_front)
        app.plot_step = "pen"
        self.assertTrue(any("yerine koyup" in t for t in self.texts(app)))
        app.plot_request_exit()
        for part in ("rafı", "takozu", "altlığı"):
            self.assertIn(part, app.modal.text)

        app.modal = None
        self.printer.gcodes.clear()
        self.assertTrue(app.plot_toggle_front())
        self.assertTrue(app.plot_front, "asks first whether shelf, spacer and board are off the table")
        self.assertIn("takozu", app.modal.text)
        self.assertEqual(self.printer.gcodes, [])
        self.assertTrue(app.press("Çıkardım"))
        self.assertFalse(app.plot_front)
        self.assertTrue(any("FRONT=0" in g for g in self.printer.gcodes), self.printer.gcodes)
        self.assertEqual((app.plot_step, app.plot_paper_mode), ("pen", ""))
        self.assertEqual(app.plot_paper_pose(), (40.0, 0.0, 0.0))

    def test_front_shelf_never_offers_the_nozzle_measurement(self):
        """The nozzle comes down to 2 mm above the table there, into the board."""
        app = self.at_paper()
        app.plot_toggle_front(); app.refresh()
        self.assertFalse(app.plot_start_measure())
        self.assertTrue(app.press("İleri")); app.refresh()
        self.assertTrue(app.press("Kâğıda değdi")); app.refresh()
        self.assertTrue(app.press("Atla"))
        self.assertEqual(app.plot_step, "file")

    # ---- the pen position changes after the sheet was shown ----

    def test_first_pen_position_keeps_the_sheet_a_later_one_asks_again(self):
        app = self.shown((245.0, 10.0), (240.0, 200.0))
        x, y, tilt = app.plot_paper_pose()
        self.assertFalse(app.plot_offset_measured)
        self.assertTrue(app.set_plot_setting("plot_offset_x", 50.0))
        self.assert_pose(app, (x + 2.0, y, tilt))
        self.assertEqual((app.plot_step, app.plot_paper_mode), ("zero", "shown"))
        self.assertTrue(app.press("Kâğıda değdi"))
        self.assertEqual(app.plot_paper_page, 3)
        self.assertTrue(app.press("Tamam"))

        self.assertTrue(app.set_plot_setting("plot_offset_x", 50.1))
        self.assertEqual(app.plot_paper_mode, "shown", "0.1 mm is the same pen")
        self.assertTrue(app.set_plot_setting("plot_lift", 4.0))
        self.assertTrue(app.set_plot_setting("plot_offset_y", -56.3))
        self.assertEqual((app.plot_paper_mode, app.plot_paper, app.plot_step), ("", None, "zero"))
        self.assertEqual(self.config(app)["plot_paper_mode"], "")
        self.assertTrue(app.press("Kâğıda değdi"))
        self.assertEqual((app.plot_step, app.plot_paper_page), ("area", 1))
        self.assertAlmostEqual(self.pen()[0], 250.0, places=1)
        self.assertAlmostEqual(self.pen()[1], 0.0, places=1)

        app.plot_paper_skip()
        self.assertTrue(app.set_plot_setting("plot_offset_y", -50.0))
        self.assertEqual(app.plot_paper_mode, "corner", "the corner of the table does not move")

    def test_first_pen_position_is_typed_as_two_numbers(self):
        for front in (False, True):
            app = self.shown((250.0, 0.0), (250.0, 200.0), "Yalnız kenar" if front else "Bu köşe", front=front,
                             rinkhals_home=os.path.join(self.tmp.name, "typed_%d" % front))
            x, y, _ = app.plot_paper_pose()
            for name, value in (("x", 50.0), ("y", -54.0), ("x", 51.0)):
                self.assertTrue(app.set_plot_setting("plot_offset_" + name, value))
                self.assertEqual((app.plot_step, app.plot_paper_mode), ("zero", "shown"), (front, name, value))
            self.assert_pose(app, (x + 3.0, y if front else y + 2.0, 0.0))
            self.assertTrue(app.press("Kâğıda değdi"))
            self.assertEqual((app.plot_step, app.plot_paper_page), ("area", 3))
            self.assertTrue(app.set_plot_setting("plot_offset_y", -56.0))
            self.assertEqual(app.plot_paper_mode, "", "entered and zeroed: from here on it is another pen")
            app.plot_exit()

    def test_measured_pen_position_follows_the_same_rule(self):
        app = self.shown()
        for first in (True, False):
            self.assertTrue(app.plot_start_measure())
            for text in ("+ çiz", "Kalemi çıkardım", "Çıkardım", "Nozülü indir", "5", "X+", "Tamam", "İleri", "Kâğıda değdi"):
                self.assertTrue(app.press(text), text)
            self.assertEqual((app.plot_step, app.plot_paper_page, app.plot_paper_mode),
                             ("area", 3, "shown") if first else ("area", 1, ""))
            if first:
                self.assertEqual(app.plot_offset_x, 53.0)
                self.assert_pose(app, (45.0, 0.0, 0.0))
                self.assertTrue(app.press("Tamam"))

    def test_shelf_edge_follows_the_pen_position_along_the_edge(self):
        app = self.shown((250.0, -61.95), (240.0, 200.0), "Yalnız kenar", front=True)
        pose = app.plot_paper_pose()
        tilt = math.atan2(10.0, 261.95)
        self.assertAlmostEqual(math.radians(pose[2]), tilt)
        front = self.on_bed(pose, 210.0, 0.0)
        self.assertAlmostEqual(front[1], -76.5)
        app.plot_offset_measured = False
        self.assertTrue(app.set_plot_setting("plot_offset_y", -50.0))
        self.assertEqual(app.plot_paper_mode, "shown")
        now = self.on_bed(app.plot_paper_pose(), 210.0, 0.0)
        self.assertAlmostEqual(now[1], -76.5, msg="the front edge still lies at the front edge of the shelf")
        # the edge itself is where the nozzle was: 6 mm further to the rear for the pen, at the same X
        self.assertAlmostEqual(now[0] - front[0], 6.0 * math.tan(tilt))
        again = self.make_app(measured=False, paper=None)
        self.assertAlmostEqual(self.on_bed(again.plot_paper_pose(), 210.0, 0.0)[0], now[0])

    def test_pen_position_changed_during_a_drawing_reaches_klipper_afterwards(self):
        app = self.shown()
        app.plot_offset_measured = True
        with mock.patch.dict(os.environ, {"FAKE_PLOT_MODE": "ok"}):
            self.assertTrue(app.press("logo.gcode"))
        self.assertTrue(app.press("Çizimi başlat"))
        app.refresh()
        self.printer.gcodes.clear()
        self.assertTrue(app.set_plot_setting("plot_offset_x", 60.0))
        self.assertEqual(self.printer.gcodes, [])
        self.printer.status["print_stats"]["state"] = "complete"
        app.refresh()
        self.assertEqual(app.plot_step, "done")
        self.assertIn("OFFSET_X=60.00", "\n".join(self.printer.gcodes))
        self.assertTrue(app._plot_zero_invalid(), "known at once, not at the next poll")
        self.assertTrue(app.press("Yeni kâğıt"))
        self.assertEqual(app.plot_step, "zero")
        self.assertTrue(app.press("Kâğıda değdi"))
        self.assertEqual((app.plot_step, app.plot_paper_page, self.pen()), ("area", 1, (250.0, 0.0)))

    def test_skipping_the_measurement_still_asks_for_the_sheet(self):
        app = self.shown((230.0, 20.0), (230.0, 200.0))
        pose = app.plot_paper_pose()
        app = self.make_app(measured=False, paper=None)  # a restart: the paper may have been moved
        app.plot_open()
        self.assertTrue(app.press("Kalemi çıkardım"))
        app.open("plot_settings")
        self.assertTrue(app.press("Kalem yerini ölç"))
        for text in ("İleri", "İleri", "Kâğıda değdi"):
            self.assertTrue(app.press(text), text)
        self.assertEqual(app.plot_step, "mark")
        self.printer.gcodes.clear()
        self.assertTrue(app.press("Atla"))
        self.assertEqual((app.plot_step, app.plot_paper_page, app.plot_paper_pose()), ("area", 3, pose))
        self.assertIn("Kâğıt aynı yerde mi?", self.texts(app))
        self.assertEqual(self.printer.gcodes, [])
        self.assertTrue(app.press("Tamam"))
        self.assertEqual(app.plot_step, "file")

        app = self.make_app(measured=False, paper=None, rinkhals_home=os.path.join(self.tmp.name, "new"))
        app.plot_pen_fitted = False
        app.plot_open()
        for text in ("Kâğıt yeri", "Kalem yerini ölç"):
            app.open("plot_settings")
            self.assertTrue(app.press(text), text)
        for text in ("İleri", "İleri", "Kâğıda değdi", "Atla"):
            self.assertTrue(app.press(text), text)
        self.assertEqual((app.plot_step, app.plot_paper_page, self.pen()), ("area", 1, (250.0, 0.0)))
        self.show(app, (250.0, 0.0), (250.0, 200.0))
        self.assertTrue(app.press("Tamam"))
        self.assertEqual((app.plot_step, app.plot_paper_mode, app.plot_paper_wanted), ("file", "shown", False))

        self.assertTrue(app.plot_start_measure())
        self.printer.status["gcode_macro _OK_PLOT"]["zero_valid"] = 0
        app.refresh()
        self.assertTrue(app.press("Atla"))
        self.assertEqual(app.plot_step, "zero", "no page whose buttons are all locked")
        self.assertTrue(app.press("Kâğıda değdi"))
        self.assertEqual((app.plot_step, app.plot_paper_page), ("area", 3))

    # ---- settings of older versions ----

    def test_old_settings_become_an_a4_sheet(self):
        points = [[-8.0, 61.0], [197.0, 61.0], [197.0, 259.0], [-8.0, 259.0]]
        cases = (
            ({"plot_placement": "center"}, ("", "page")),
            ({"plot_placement": "keep"}, ("", "page")),
            ({"plot_area_mode": "corner", "plot_area_points": [], "plot_placement": "center"}, ("corner", "page")),
            ({"plot_area_mode": "points", "plot_area_points": points, "plot_placement": "keep"}, ("", "page")),
            ({"plot_area_mode": "corner", "plot_paper_mode": "", "plot_placement": "center"}, ("", "center")),
            ({"plot_area_mode": "points", "plot_paper_mode": "corner", "plot_placement": "page"}, ("corner", "page")),
            ({"plot_paper_mode": "corner"}, ("corner", "page")),
        )
        for cfg, want in cases:
            self.write_config(cfg)
            app = self.make_app(measured=False, paper=None)
            self.assertEqual((app.plot_paper_mode, app.plot_placement), want, cfg)

    def test_old_skip_does_not_come_back_after_the_shelf_was_switched(self):
        self.write_config({"plot_area_mode": "corner", "plot_area_points": [], "plot_placement": "center"})
        app = self.make_app(measured=False, paper=None)
        self.assertEqual(app.plot_paper_mode, "corner")
        self.assertTrue(app.plot_toggle_front())
        again = self.make_app(measured=False, paper=None)
        self.assertEqual((again.plot_front, again.plot_paper_mode, again.plot_placement), (True, "", "page"))

    def test_broken_saved_sheet_is_asked_again(self):
        good = {"plot_paper_mode": "shown", "plot_paper": [-8.0, 56.0, 2.0], "plot_paper_edge": False}
        for bad in ([1, 2], "x", None, 5, [["a"], 1, 2], [-8.0, 56.0, 40.0], [900.0, 56.0, 0.0], [-8.0, float("nan"), 0.0],
                    [float("nan"), 56.0, 0.0], [-8.0, 56.0, float("inf")]):
            self.write_config(dict(good, plot_paper=bad))
            app = self.make_app(measured=False, paper=None)
            self.assertEqual((app.plot_paper_mode, app.plot_paper), ("", None), bad)
            self.assertEqual(app.plot_paper_pose(), (40.0, 0.0, 0.0))
        self.write_config(good)
        self.assert_pose(self.make_app(measured=False, paper=None), (40.0, 0.0, 2.0))

    def test_placement_is_the_users_and_survives_a_restart(self):
        app = self.at_paper()
        self.assertEqual(app.plot_placement, "page")
        app.plot_toggle_placement()
        self.show(app, (250.0, 0.0), (250.0, 200.0))
        self.assertTrue(app.press("Tamam"))
        self.assertEqual(app.plot_placement, "center")
        app = self.make_app(measured=False, paper=None)
        self.assertEqual(app.plot_placement, "center")
        app.plot_toggle_placement()
        self.assertEqual(self.make_app(measured=False, paper=None).plot_placement, "page")

    # ---- conversion ----

    def test_converter_gets_sheet_and_reach_and_the_cache_follows_them(self):
        app = self.at_paper(front=True)
        self.assertTrue(app.press("Atla"))
        rels, before = [], 0

        def converted():
            with mock.patch.dict(os.environ, {"FAKE_PLOT_MODE": "ok", "FAKE_PLOT_LOG": self.conv_log}):
                self.assertTrue(app.plot_convert_file("logo.gcode"), app.plot_error)
            with open(self.conv_log, "r", encoding="utf-8") as fh:
                calls = [json.loads(ln) for ln in fh]
            rels.append(app.plot_dst_rel)
            return calls[-1]["payload"], len(calls)

        payload, n = converted()
        self.assertEqual(payload["paper"], [40.0, -76.5, 0.0], "a skipped sheet is named too")
        self.assertEqual(payload["area"], [28.55, -61.95, 326.45, 203.95])
        self.assertEqual((payload["settings"]["placement"], payload["settings"]["offset_x"]), ("page", 48.0))
        self.assertNotIn("rect", payload)
        self.assertEqual(converted()[1], n, "same sheet: from the cache")
        for paper in ((-8.0, -5.0, 0.0), (-8.0, -5.0, 0.01), (-8.5, -5.0, 0.0)):
            app.plot_paper_mode, app.plot_paper = "shown", paper
            payload, before = converted()
            self.assertEqual(payload["paper"], [paper[0] + 48.0, paper[1] - 56.0, paper[2]])
        self.assertEqual(before, n + 3)
        self.assertEqual(len(set(rels)), 4)

    def test_file_is_drawn_where_it_is_on_the_shown_sheet(self):
        tilt = math.radians(3.0)
        rear = 200.0
        app = self.shown((245.0, 5.0), (round(245.0 - (rear - 5.0) * math.tan(tilt), 2), rear))
        pose = app.plot_paper_pose()
        self.assertAlmostEqual(pose[2], 3.0, places=2)
        res = self.convert(app, 30, 20, 180, 150)
        self.assertEqual((res["placed"], res["scale"], res["turned"], res["off_page"]), ("page", 1.0, False, False))
        for corner, (u, v) in zip(res["corners"], ((30, 20), (180, 20), (180, 150), (30, 150))):
            self.assertAlmostEqual(math.dist(corner, self.on_bed(pose, u, v)), 0.0, places=2)
        self.assertIn("Çizgi sayısı", self.texts(app))
        self.assertIn("A4'teki yer", self.buttons(app))
        self.printer.gcodes.clear()
        self.assertTrue(app.press("Çerçeveyi göster"))
        self.assertRegex(self.printer.gcodes[0], r"^OK_PLOT_FRAME X1=\S+ Y1=\S+ X2=\S+ Y2=\S+ X3=\S+ Y3=\S+ X4=\S+ Y4=\S+$")

    def test_frame_of_a_drawing_on_the_very_limit_is_not_refused(self):
        """0.01 mm over the reach is drawn where it is, held at the limit; so is its frame."""
        for front, (y0, y1) in ((False, (50.0, 203.96)), (True, (14.54, 100.0))):
            app = self.shown((250.0, 0.0), (250.0, 200.0), "Yalnız kenar" if front else "Bu köşe", front=front,
                             rinkhals_home=os.path.join(self.tmp.name, "limit_%d" % front))
            res = self.convert(app, 20, y0, 120, y1)
            self.assertEqual((res["placed"], res["scale"], res["angle"]), ("page", 1.0, 0.0))
            self.assertTrue(app.press("Çerçeveyi göster"))
            self.assertEqual(app.message, "Çerçeve gösterildi", front)
            app.plot_exit()

    def test_frame_card_says_what_happened_to_the_drawing(self):
        app = self.shown()
        self.convert(app, 10, 20, 200, 277)
        texts = self.texts(app)
        self.assertIn("Kaydı 46 mm, %79", texts)
        self.assertNotIn("Çizgi sayısı", texts)
        self.assertIn("Boyut", texts)
        self.convert(app, 10, 150, 100, 250)
        self.assertIn("Kaydı 46 mm", self.texts(app))
        self.assertTrue(app.press("A4'teki yer"))
        self.assertIn("Ortala", self.buttons(app))
        self.assertEqual((app.plot_result["placed"], app.plot_result["shift"]), ("center", 0.0))
        self.assertIn("Çizgi sayısı", self.texts(app), "centred, not moved")
        self.convert(app, 10, 20, 200, 277)
        self.assertIn("Küçültüldü: %79", self.texts(app))
        self.assertTrue(app.press("Ortala"))
        self.assertIn("A4'teki yer", self.buttons(app))

        res = self.convert(app, 10, 10, 287, 100)
        self.assertTrue(res["turned"])
        texts = self.texts(app)
        self.assertIn("Boyut (90° döndü)", texts)
        self.assertIn("%.0f x %.0f mm" % (res["width"], res["height"]), texts)
        self.assertGreater(res["width"], res["height"])

    def test_file_without_a4_coordinates_is_reported_and_the_button_keeps_the_setting(self):
        app = self.shown()
        for x0, y0, x1, y1 in ((-400, -300, 500, 400), (-50, 0, 50, 60)):
            app.notify("", 0)
            res = self.convert(app, x0, y0, x1, y1)
            self.assertTrue(res["off_page"])
            self.assertEqual(app.message, "Dosya A4 sayfasına göre değil, ortalandı")
            self.assertIn("A4'teki yer", self.buttons(app))
        app.notify("", 0)
        self.convert(app, 10, 10, 50, 60)
        self.assertEqual(app.message, "")

    # ---- the paper beside the table ----

    def test_warning_when_the_paper_hangs_off_the_table(self):
        def lines(app):
            return [t for t in self.texts(app) if "tablanın dışında" in t]

        app = self.at_paper()
        for front, rear, want in (
            ((252.9, 0.0), (252.9, 200.0), []),
            ((257.0, 0.0), (257.0, 200.0), ["Kâğıdın 7 mm'si tablanın dışında"]),
            ((250.0, -2.9), (250.0, 200.0), []),
            ((250.0, -20.0), (250.0, 200.0), ["Kâğıdın 20 mm'si tablanın dışında"]),
            ((250.0, 5.0), (260.0, 203.95), ["Kâğıdın 10 mm'si tablanın dışında"]),
        ):
            self.show(app, front, rear)
            self.assertEqual(lines(app), want, (front, rear))
            self.assertIsNotNone(self.buttons(app)["Tamam"].action, "only a warning")
            self.assertTrue(app.press("Baştan"))

        shelf = self.at_paper(front=True, rinkhals_home=os.path.join(self.tmp.name, "warn"))
        self.show(shelf, (250.0, -61.95), (250.0, 200.0), "Yalnız kenar")
        self.assertEqual(lines(shelf), [])
        self.assertTrue(shelf.press("Baştan"))
        self.show(shelf, (256.0, -61.95), (256.0, 200.0), "Yalnız kenar")
        self.assertEqual(lines(shelf), ["Kâğıdın 6 mm'si tablanın dışında"])

    # ---- trouble ----

    def test_motors_off_failed_move_and_lost_zero(self):
        app = self.at_paper()
        self.printer.fail_next_gcode = "klipper says no"
        self.assertTrue(app.press("X+"))
        self.assertEqual((app.plot_step, app.plot_paper_page), ("area", 1))
        self.printer.status["gcode_macro _OK_PLOT"]["zero_valid"] = 0
        app.refresh()
        self.assertIsNone(self.buttons(app)["Bu köşe"].action)
        self.assertFalse(app.plot_paper_front())
        self.printer.status["gcode_macro _OK_PLOT"]["zero_valid"] = 1
        app.refresh()
        self.show(app, (250.0, 0.0), (250.0, 200.0))
        self.printer.status["gcode_macro _OK_PLOT"]["zero_valid"] = 0
        app.refresh()
        self.assertIsNone(self.buttons(app)["Köşeleri göster"].action)
        self.assertIsNotNone(self.buttons(app)["Tamam"].action, "the sheet was shown with a good zero")
        self.printer.status["toolhead"]["homed_axes"] = ""
        app.refresh()
        self.assertEqual((app.plot_step, app.plot_paper_mode), ("prep", ""))

    def test_second_page_opens_even_when_the_pen_cannot_go_there(self):
        app = self.at_paper()
        self.printer.fail_next_gcode = "klipper says no"
        self.assertTrue(app.press("Bu köşe"))
        self.assertEqual(app.plot_paper_page, 2)
        self.assertTrue(app.press("Geri"))
        self.assertEqual((app.plot_paper_page, self.pen()), (1, (250.0, 0.0)))

    @unittest.skipUnless(render_pil.ui_font_available(), "needs AlibabaSans-Regular.ttf")
    def test_paper_pages_fit_in_all_three_languages(self):
        paper = (-8.0, 60.0, -1.5)
        for lang in i18n.language_codes():
            app = self.at_paper(lang=lang, rinkhals_home=os.path.join(self.tmp.name, "area_" + lang))
            for front in (False, True):
                app.plot_front = front
                name = "%s:%s" % (lang, "shelf" if front else "table")
                app.plot_step = "area"
                for mode in ("", "shown"):
                    app.plot_paper_mode, app.plot_paper = mode, paper if mode else None
                    for page in (1, 2):
                        app.plot_paper_page = page
                        _assert_layout_fits(self, app, "%s_page_%d" % (name, page))
                        self.assert_labels_whole(app, name)
                    app.plot_paper_page = 1
                    app.plot_error = app.tr("Noktalar A4 kâğıda uymuyor. Kâğıdın SAĞ kenarını gösterin")
                    _assert_layout_fits(self, app, "%s_wrong_points" % name)
                    app.plot_error = ""
                app.plot_paper_page = 3
                for new in (None, ((-8.0, 60.0, -14.9), True)):
                    app._plot_paper_new = new
                    app.plot_paper_edge = True
                    _assert_layout_fits(self, app, "%s_page_3" % name)
                    self.assert_labels_whole(app, name)
                app._plot_paper_new, app.plot_paper_edge = None, False
                for mode in ("", "corner", "shown"):
                    app.plot_paper_mode, app.plot_paper = mode, paper if mode == "shown" else None
                    app.plot_step = "pen"
                    _assert_layout_fits(self, app, "%s_pen_%s" % (name, mode))
                    app.open("plot_settings")
                    for app.plot_placement in ("page", "center"):
                        _assert_layout_fits(self, app, "%s_settings_%s" % (name, mode))
                        self.assert_labels_whole(app, name)
                    app.back()
            app.plot_front = False
            app.plot_paper_mode, app.plot_paper = "", None

            app.plot_src_path, app.plot_dst_rel, app.plot_step = "logo.gcode", "plotter-hazir/a.gcode", "frame"
            for turned, shift, scale in ((True, 146.5, 0.52), (True, 146.5, 1.0), (False, 0.0, 0.52), (False, 0.0, 1.0)):
                app.plot_result = {"width": 277.0, "height": 190.0, "seconds": 9500.0,
                                   "strokes": 1200, "pen_changes": 12, "turned": turned, "shift": shift, "scale": scale}
                for zero in (1, 0):
                    self.printer.status["gcode_macro _OK_PLOT"]["zero_valid"] = zero
                    app.refresh()
                    app.plot_step = "frame"
                    _assert_layout_fits(self, app, "%s:frame_%d_%g_%d" % (lang, turned, shift, zero))
                    self.assert_labels_whole(app, lang)
            for text in ("Dosya A4 sayfasına göre değil, ortalandı", "Kâğıt sağ ön köşeye yaslı sayılacak",
                         "Kâğıt rafın ön kenarına yaslı sayılacak", "Kalem bu yönde daha ileri gidemez",
                         "Kâğıt yüksekliği değişti, sıfırı yeniden alın",
                         "Makrolar eski, yazıcıyı yeniden başlatın"):
                app.notify(app.tr(text))
                self.assert_labels_whole(app, lang)
            app.notify("", 0)
            self.printer.status["gcode_macro _OK_PLOT"].update(pen_fitted=0, active=0)
            self.printer.status["toolhead"]["homed_axes"] = ""

    def assert_labels_whole(self, app, name):
        for item in app.layout():
            if isinstance(item.widget, Button) and not item.widget.sub:
                self.assertEqual(button_label(item)[1], item.widget.text, name)


if __name__ == "__main__":
    unittest.main()
