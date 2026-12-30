"""Faults found by the second review of the screens: what the user did, and what must happen instead."""

import os
import tempfile
import time
import unittest

from fake_moonraker import FakePrinter, FakeWifiManager, serve
from kobra_screen import plot_convert, touch_cal, tracker, usb_files
from kobra_screen.app import App
from kobra_screen.moonraker import Moonraker, MoonrakerError
from kobra_screen.widgets import Button


class ReviewCase(unittest.TestCase):
    def setUp(self):
        self.printer = FakePrinter()
        self.httpd = serve(self.printer, simulate=False)
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.app = App(Moonraker("127.0.0.1", self.httpd.server_address[1]), wifi=FakeWifiManager(), lang="tr",
                       rinkhals_home=os.path.join(self.tmp.name, "rh"), cache_dir=os.path.join(self.tmp.name, "cache"))
        self.app.refresh()

    def buttons(self):
        return {i.widget.text or i.widget.icon: i.widget for i in self.app.layout() if isinstance(i.widget, Button)}

    def texts(self):
        return [i.widget.text for i in self.app.layout() if getattr(i.widget, "text", "")]


class PausedPrintTests(ReviewCase):
    def test_no_homing_and_no_motors_off_over_a_paused_part(self):
        self.printer.status["toolhead"]["homed_axes"] = "xyz"
        self.app.select_tab("control")
        self.app.control_seg = "move"
        for state, allowed in (("standby", True), ("paused", False), ("complete", True)):
            self.printer.status["print_stats"].update(state=state, filename="a.gcode")
            self.app.refresh()
            buttons = self.buttons()
            for name in ("home", "XY sıfırla", "Motorları kapat"):
                self.assertEqual(bool(buttons[name].action), allowed, (state, name))
            self.assertTrue(buttons["Z+"].action, state)

    def test_pause_behind_a_long_macro_is_not_called_a_lost_connection(self):
        def busy():
            raise MoonrakerError("Moonraker'a ulaşılamıyor: timed out")
        self.app.client.print_pause = busy
        self.app.pause_print()
        self.assertEqual((self.app.message, self.app.message_kind),
                         ("Klipper meşgul. Süren adım bitince duraklayacak.", "warn"))


class SameNameUploadTests(ReviewCase):
    def setUp(self):
        super().setUp()
        self.upload(1000.0, [0], 600)
        for slot, colour in zip(self.printer.status["ace_instance_0"]["slots"],
                                ([20, 20, 20], [0, 0, 255], [255, 0, 0], [0, 255, 0])):
            slot.update(status="ready", material="PLA", color=colour)
        self.app.refresh()

    def upload(self, modified, tools, seconds):
        self.printer.files = [{"path": "a.gcode", "modified": modified, "size": 5}]
        self.printer.metadata = {"size": 5, "modified": modified, "referenced_tools": tools, "filament_type": "PLA;PLA",
                                 "filament_colors": ["#FF0000", "#00FF00"], "estimated_time": seconds}

    def sent_maps(self):
        return [g for g in self.printer.gcodes if "ACE_SET_TOOL_MAP" in g]

    def test_file_page_shows_the_new_upload(self):
        self.app.open("file", "a.gcode")
        self.assertIn("10dk", self.texts())
        self.app.select_tab("home")
        self.upload(2000.0, [0, 1], 7200)
        self.app.open("file", "a.gcode")
        self.assertIn("2 renk: Yuva 3, 4", self.texts())
        self.assertTrue(self.app.press("Yazdır"))
        self.assertEqual(self.sent_maps(), ["ACE_SET_TOOL_MAP MAP=0:2,1:3"])

    def test_start_uses_the_new_upload(self):
        self.app.load_metadata("a.gcode")
        self.upload(2000.0, [0, 1], 7200)
        self.app.start_print("a.gcode")  # print history, or uploaded while the page was open
        self.assertEqual(self.sent_maps(), ["ACE_SET_TOOL_MAP MAP=0:2,1:3"])

    def test_print_started_elsewhere_uses_the_new_upload(self):
        self.app.load_metadata("a.gcode")
        self.upload(2000.0, [0, 1], 7200)
        self.printer.status["print_stats"].update(state="printing", filename="a.gcode")
        self.app.refresh()
        self.assertEqual(self.app.meta["a.gcode"]["estimated_time"], 7200)

    def test_manual_choice_survives_when_the_file_is_the_same(self):
        self.app.open("file", "a.gcode")
        self.app.set_print_tool_override("a.gcode", 0, 1)
        self.app.start_print("a.gcode")
        self.assertEqual(self.sent_maps(), ["ACE_SET_TOOL_MAP MAP=0:1"])


class SpoolWarningTests(ReviewCase):
    def test_warning_looks_at_the_slot_the_print_will_use(self):
        for slot, material in zip(self.printer.status["ace_instance_0"]["slots"], ("PLA", "PLA", "PETG", "PLA")):
            slot.update(status="ready", material=material)
        self.printer.status["ace_state"]["current_index"] = -1  # nothing loaded after a finished print
        self.app.refresh()
        self.app.set_spool_amount("2", 20, material="PETG")
        self.app.set_spool_amount("external", 1000)
        meta = {"referenced_tools": [0], "filament_type": "PETG", "filament_total": 100000.0}
        self.assertEqual(self.app.check_print_filament_warning("a.gcode", meta=meta)["spool"]["key"], "2")


class EventHistoryTests(ReviewCase):
    def change(self, number):
        now = time.time() + number * 100
        for i in range(20):
            self.printer.gcode_store.append(
                {"message": "// ACE[0]: step %d of change %d" % (i, number), "time": now + i, "type": "response"})
        self.app._sync_gcode_errors()

    def test_an_error_outlives_many_tool_changes_and_the_flash_is_written_once(self):
        self.printer.gcode_store.append({"message": "!! Heater not heating", "time": time.time(), "type": "response"})
        self.app._sync_gcode_errors()
        writes, real = [], touch_cal._atomic_write_text
        touch_cal._atomic_write_text = lambda *a: (writes.append(a[0]), real(*a))
        self.addCleanup(setattr, touch_cal, "_atomic_write_text", real)
        for number in range(1, 9):
            self.change(number)
        self.assertEqual(len(writes), 8)
        self.assertIn("Heater not heating", [e["message"] for e in self.app.event_log])
        self.assertEqual(len(self.app.event_log), tracker.MAX_EVENT_LOG)
        self.assertEqual(self.app.event_log[-1]["message"], "ACE[0]: step 19 of change 8")
        self.assertEqual(tracker.load_event_log(self.app.events_path), self.app.event_log)

    def test_without_ace_lines_the_oldest_goes(self):
        events = [{"message": str(i), "source": "notify", "severity": "info"} for i in range(130)]
        self.assertEqual(tracker.trim_event_log(events), events[30:])


class SmallFaultTests(ReviewCase):
    def test_maintenance_keypad_opens_with_the_value_of_its_own_row(self):
        self.app.open("maintenance")
        for item in tracker.DEFAULT_MAINTENANCE_ITEMS:
            self.assertTrue(self.app.press(item["label"]))
            self.assertEqual(self.app.modal.text, "%d" % item["threshold"], item["label"])
            self.app.close_modal()

    def test_usb_name_gets_an_extension_klipper_opens(self):
        for name, want in (("KUTU.GCODE", "KUTU.gcode"), ("alt/Kutu.Gco", "Kutu.gco"), ("a.b.G", "a.b.g"), ("x.gcode", "x.gcode")):
            self.assertEqual(usb_files.safe_upload_name(name), want)


class PlotterTimeTests(ReviewCase):
    def test_time_is_shown_although_klipper_counts_from_the_first_extrusion(self):
        app = self.app
        app.plot_active = app.plot_pen_fitted = True
        app.plot_step = "run"
        self.printer.status["toolhead"]["homed_axes"] = "xyz"
        self.printer.status["gcode_macro _OK_PLOT"] = {"active": 1, "pen_fitted": 1, "zero_valid": 1}
        self.printer.status["virtual_sdcard"]["progress"] = 0.5
        self.printer.status["print_stats"].update(state="printing", filename="plotter-hazir/a.gcode",
                                                  print_duration=0.0, total_duration=600.0)
        app.open("plotter")
        app.refresh()
        self.assertIn("Geçen 10dk", self.texts())
        self.assertIn("Kalan 10dk", self.texts())  # no estimate after a restart of the screen
        self.printer.status["print_stats"].update(state="complete", total_duration=1500.0)
        app.refresh()
        self.assertIn("Süre 25dk", self.texts())


class PlotConvertTests(unittest.TestCase):
    AREA = (-500.0, -500.0, 500.0, 500.0)

    def convert(self, source, code="utf-8"):
        with tempfile.TemporaryDirectory() as tmp:
            src, dst = os.path.join(tmp, "a.nc"), os.path.join(tmp, "o.gcode")
            with open(src, "wb") as fh:
                fh.write(source.encode(code))
            result = plot_convert.convert(src, dst, {"lift": 3.0}, self.AREA, (0.0, 0.0, 0.0))
            with open(dst, encoding="utf-8") as fh:
                return result, fh.read()

    def test_dots_are_drawn(self):
        for header in ("", "M3\n"):  # Gcodetools switches a spindle on at the top
            source = "G21\nG90\n" + header + "G0 Z5\nG0 X10 Y10\nG1 Z0\nG1 X60\nG0 Z5\nG0 X20 Y40\nG1 Z0\nG0 Z5\nG0 X30 Y40\nG1 Z0\nG0 Z5\n"
            result, text = self.convert(source)
            self.assertEqual((result["strokes"], result["width"], result["height"]), (3, 50.0, 30.0))
            self.assertIn("G0 X20 Y40 F9000\nG1 Z0 F600\nG0 Z3\nG0 X30 Y40 F9000\nG1 Z0 F600\nG0 Z3\n", text)

    def test_only_a_lift_makes_a_dot(self):
        source = "G21\nG90\nG0 Z0\nG0 Z5\nG0 X10 Y10\nG1 Z0\nG1 X60\nG0 Z5\nG0 X0 Y0\nG0 Z0\n"  # Z0 at both ends
        result, _ = self.convert(source)
        self.assertEqual((result["strokes"], result["width"], result["height"]), (1, 50.0, 0.0))

    def test_dot_lowered_in_two_steps_stays_inside_the_frame(self):
        source = "G21\nG90\nM3\nG0 Z5\nG0 X50 Y50\nG1 Z0\nG1 X60\nG0 Z5\nG0 X90 Y80\nG0 Z0\nG1 Z-1\nG0 Z5\nM5\n"
        result, text = self.convert(source)
        self.assertEqual((result["strokes"], result["width"], result["height"]), (2, 40.0, 30.0))
        # a rapid that stays low is no lift: nothing may be drawn that the frame does not show
        source = "G21\nG90\nM3\nG0 Z5\nG0 X50 Y50\nG1 Z0\nG1 X60\nG0 Z5\nG0 X90 Y80\nG1 Z0\nG0 Z-1\nG0 X10 Y10\nG0 Z5\nM5\n"
        result, text = self.convert(source)
        self.assertEqual((result["strokes"], result["width"], result["height"]), (1, 10.0, 0.0))

    def test_comment_in_a_windows_code_page(self):
        lines = "G21\nG90\nG0 Z5\nG0 X10 Y10\nG1 Z0\nG1 X60\nG0 Z5\n"
        self.assertEqual(self.convert("(Çiçek şablonu)\n" + lines, "cp1254")[0]["strokes"], 1)
        with self.assertRaises(plot_convert.PlotError):
            self.convert(lines + "Ş10\n", "cp1254")


if __name__ == "__main__":
    unittest.main()
