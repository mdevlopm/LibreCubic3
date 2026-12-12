"""Settings > Yazıcı kalibrasyonu: macro detection, step selection, the G-code sent, progress, stop, results."""

import os
import tempfile
import unittest

from fake_moonraker import CAL_CFG, CAL_MACROS, FakePrinter, FakeWifiManager, cfg_message, serve
from kobra_screen import calibration, i18n, render_pil
from kobra_screen.app import App
from kobra_screen.moonraker import Moonraker
from kobra_screen.render_pil import render
from kobra_screen.widgets import Button, Label
import test_i18n


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class CalibrationBase(unittest.TestCase):
    lang = "tr"

    def setUp(self):
        self.printer = FakePrinter()
        self.httpd = serve(self.printer, simulate=False)
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.clock = Clock()
        self.deferred = []  # the long macro runs "on its own thread": the test decides when it ends
        self.app = App(Moonraker("127.0.0.1", self.httpd.server_address[1]), cache_dir=self.tmp.name,
                       wifi=FakeWifiManager(), rinkhals_home=self.tmp.name, lang=self.lang, clock_fn=self.clock,
                       run_urgent=self.deferred.append)
        self.app.extrusion_lock = False
        self.app.refresh()

    def t(self, text):
        return i18n.tr(text, self.lang)

    def press(self, *texts, icon=None):
        for text in texts:
            self.assertTrue(self.app.press(self.t(text), icon), "button not found: %r" % text)
        self.app.refresh()

    def buttons(self):
        return {item.widget.text: item.widget for item in self.app.layout() if isinstance(item.widget, Button)}

    def texts(self):
        return [item.widget.text for item in self.app.layout() if isinstance(item.widget, (Button, Label))]

    def calibration_gcodes(self):
        return [g for g in self.printer.gcodes if g.startswith("OK_")]

    def open_page(self):
        self.press("Ayarlar", "Kalibrasyon", "Yazıcı kalibrasyonu")

    def finish_macro(self):
        self.assertTrue(self.deferred, "no calibration thread was started")
        self.deferred.pop(0)()
        self.app.refresh()


class MacroDetectionTests(CalibrationBase):
    def test_macros_are_read_from_the_printer_object_list(self):
        self.assertEqual(self.app.cal_macros_present(), frozenset(CAL_MACROS))
        self.assertTrue(self.app.calibration_available())

    def test_entry_is_passive_with_an_explanation_when_no_macro_exists(self):
        self.printer.cal_macros = []
        self.app.state.settings = {}  # a Klipper restart: macros are read again
        self.app.refresh()
        self.assertFalse(self.app.calibration_available())
        self.press("Ayarlar", "Kalibrasyon")
        button = self.buttons()["Yazıcı kalibrasyonu"]
        self.assertIsNone(button.action)
        self.assertEqual(button.sub, "Yazıcıda makro yok")
        self.assertFalse(self.app.press("Yazıcı kalibrasyonu"))
        self.assertEqual(self.app.pages, [("grp_calibration", None)])

    def test_entry_opens_the_page_with_every_step_chosen(self):
        self.press("Ayarlar", "Kalibrasyon")
        self.assertIsNotNone(self.buttons()["Yazıcı kalibrasyonu"].action)
        self.press("Yazıcı kalibrasyonu")
        self.assertEqual(self.app.pages[-1][0], "calibration")
        texts = self.texts()
        for name in ("Nozul PID", "Tabla PID", "Z-offset", "Tabla ağı", "Titreşim ayarı", "Akış / PA testi",
                     "Hepsini başlat"):
            self.assertIn(name, texts)
        self.assertEqual(self.app.cal.selected, set(calibration.DEFAULT_SELECTION))

    def test_a_step_without_its_macro_is_passive(self):
        self.printer.cal_macros = [m for m in CAL_MACROS if m != "OK_CAL_SHAPER"]
        self.app.state.settings = {}
        self.app.refresh()
        self.press("Ayarlar", "Kalibrasyon", "Yazıcı kalibrasyonu")
        self.assertNotIn("Titreşim ayarı", [b.text for b in self.buttons().values() if b.action])
        self.assertEqual(calibration.ordered(self.app.cal.selected), calibration.DEFAULT_SELECTION)

    def test_objects_list_failure_is_not_taken_for_no_macros(self):
        from kobra_screen.moonraker import MoonrakerError

        def broken():
            raise MoonrakerError("boom")
        self.app.client.objects_list = broken
        self.assertIsNone(self.app._read_macros())


class CommandTests(unittest.TestCase):
    def test_all_five_steps_use_the_full_macro_with_explicit_flags(self):
        self.assertEqual(
            calibration.command_for(calibration.DEFAULT_SELECTION),
            "OK_FULL_CALIBRATION PID_NOZZLE=1 PID_BED=1 ZOFFSET=1 MESH=1 SHAPER=1")

    def test_a_subset_switches_the_others_off(self):
        self.assertEqual(
            calibration.command_for(("mesh", "zoffset")),
            "OK_FULL_CALIBRATION PID_NOZZLE=0 PID_BED=0 ZOFFSET=1 MESH=1 SHAPER=0")

    def test_one_step_calls_its_own_macro(self):
        self.assertEqual(calibration.command_for(("pid_bed",)), "OK_CAL_PID_BED")
        self.assertEqual(calibration.command_for(("flow",)), "OK_CAL_FLOW")

    def test_flow_is_never_part_of_the_full_macro(self):
        with self.assertRaises(ValueError):
            calibration.command_for(("mesh", "flow"))
        with self.assertRaises(ValueError):
            calibration.command_for(())

    def test_stage_is_recognised_in_console_lines(self):
        self.assertEqual(calibration.parse_stage("OK_CAL_PID_NOZZLE: heating"), "pid_nozzle")
        self.assertEqual(calibration.parse_stage("PID_CALIBRATE HEATER=heater_bed TARGET=60"), "pid_bed")
        self.assertEqual(calibration.parse_stage("OK_CAL_ZOFFSET started"), "zoffset")
        self.assertEqual(calibration.parse_stage("bed_mesh: probing"), "mesh")
        self.assertEqual(calibration.parse_stage("SHAPER_CALIBRATE"), "shaper")
        self.assertIsNone(calibration.parse_stage("hello"))
        # a line that names its own step wins over the other step it mentions
        self.assertEqual(calibration.parse_stage("OK_CAL_MESH: nozzle is already clean from the Z-offset step"), "mesh")
        self.assertEqual(calibration.parse_stage("OK_CAL_FLOW: pressure advance tower 30 mm"), "flow")
        self.assertIsNone(calibration.parse_stage("OK_CAL: saving the new values with SAVE_CONFIG, Klipper restarts"))

    def test_safety_tables_know_the_new_macros(self):
        from kobra_screen.gcode_safety import _AppGcodeMixin
        for macro in calibration.ALL_MACROS:
            self.assertTrue(_AppGcodeMixin.script_heats_printer(macro + " TEMP=200"), macro)
        self.assertTrue(_AppGcodeMixin.script_extrudes("OK_CAL_FLOW"))
        self.assertFalse(_AppGcodeMixin.script_extrudes("OK_CAL_MESH"))


class RunTests(CalibrationBase):
    def start_all(self):
        self.open_page()
        self.press("Hepsini başlat")
        self.assertIsNotNone(self.app.modal, "a confirmation must come before anything heats")
        self.assertEqual(self.calibration_gcodes(), [])
        self.press("Başlat")

    def test_start_all_confirms_then_sends_the_full_macro(self):
        self.start_all()
        self.assertEqual(self.app.cal.phase, calibration.RUNNING)
        self.finish_macro()
        self.assertEqual(self.calibration_gcodes(),
                         ["OK_FULL_CALIBRATION PID_NOZZLE=1 PID_BED=1 ZOFFSET=1 MESH=1 SHAPER=1"])
        self.assertEqual(self.app.cal.phase, calibration.DONE)

    def test_a_single_step_can_be_started_from_its_play_button(self):
        self.open_page()
        plays = [item for item in self.app.layout()
                 if isinstance(item.widget, Button) and item.widget.icon == "play" and not item.widget.text
                 and item.widget.action]
        self.assertEqual(len(plays), 5)
        plays[2].widget.action()  # third row: Z-offset
        self.press("Başlat")
        self.finish_macro()
        self.assertEqual(self.calibration_gcodes(), ["OK_CAL_ZOFFSET"])

    def test_toggling_changes_the_command_and_the_button_label(self):
        self.open_page()
        self.press("Titreşim ayarı")
        self.press("Tabla PID")
        self.assertIn("Seçilenleri başlat", self.buttons())
        self.assertNotIn("Hepsini başlat", self.buttons())
        self.press("Seçilenleri başlat", "Başlat")
        self.finish_macro()
        self.assertEqual(self.calibration_gcodes(),
                         ["OK_FULL_CALIBRATION PID_NOZZLE=1 PID_BED=0 ZOFFSET=1 MESH=1 SHAPER=0"])

    def test_nothing_chosen_cannot_start(self):
        self.open_page()
        for key in list(self.app.cal.selected):
            self.app.cal_toggle(key)
        self.assertIsNone(self.buttons()["Seçilenleri başlat"].action)
        self.assertFalse(self.app.cal_start())
        self.assertEqual(self.calibration_gcodes(), [])

    def test_flow_has_its_own_start_and_says_what_it_does(self):
        self.open_page()
        self.press("Akış / PA testi")
        self.assertIn("test kulesi", self.app.modal.text)
        self.press("Başlat")
        self.finish_macro()
        self.assertEqual(self.calibration_gcodes(), ["OK_CAL_FLOW"])

    def test_cannot_start_while_printing(self):
        self.open_page()
        self.printer.status["print_stats"]["state"] = "printing"
        self.app.refresh()
        self.assertIsNone(self.buttons()["Hepsini başlat"].action)
        self.assertIn("Baskı sürerken başlatılamaz", self.texts())
        self.assertFalse(self.app.cal_start())
        self.assertEqual(self.deferred, [])
        self.assertEqual(self.calibration_gcodes(), [])

    def test_cannot_start_while_paused_or_with_the_heating_lock(self):
        self.open_page()
        self.printer.status["print_stats"]["state"] = "paused"
        self.app.refresh()
        self.assertFalse(self.app.cal_start())
        self.printer.status["print_stats"]["state"] = "standby"
        self.app.refresh()
        self.app.heating_lock = True
        self.assertFalse(self.app.cal_start())
        self.assertIsNone(self.buttons()["Hepsini başlat"].action)
        self.assertEqual(self.deferred, [])

    def test_flow_is_blocked_by_the_extrusion_lock_but_a_mesh_is_not(self):
        self.app.extrusion_lock = True
        self.assertFalse(self.app.cal_start(("flow",)))
        self.assertTrue(self.app.cal_start(("mesh",)))

    def test_a_missing_macro_is_refused(self):
        self.printer.cal_macros = ["OK_CAL_MESH"]
        self.app.state.settings = {}
        self.app.refresh()
        self.assertFalse(self.app.cal_start(("zoffset", "mesh")))  # needs OK_FULL_CALIBRATION
        self.assertTrue(self.app.cal_start(("mesh",)))

    def test_a_running_calibration_blocks_printing_and_wizards(self):
        self.start_all()
        self.assertFalse(self.app.idle)
        self.assertFalse(self.app.cal_start())
        self.assertFalse(self.app.start_print("kutu_01.gcode"))
        self.assertEqual(self.printer.gcodes, [])

    def test_running_screen_has_no_tab_bar_or_back_button_but_cancel_and_estop(self):
        self.start_all()
        labels = [b.text for b in self.buttons().values()]
        self.assertIn("Durdur", labels)
        for tab in ("Ana", "Kontrol", "Filament", "Ayarlar"):
            self.assertNotIn(tab, labels)
        self.assertFalse([item for item in self.app.layout()
                          if isinstance(item.widget, Button) and item.widget.icon == "back"])
        self.assertTrue([item for item in self.app.layout()
                         if isinstance(item.widget, Button) and item.widget.icon == "stop" and not item.widget.text])
        self.assertLessEqual(self.app.content_bottom, self.app.content_limit)

    def test_stage_messages_from_the_console_move_the_checklist(self):
        self.start_all()
        self.printer.respond("// OK_CAL_PID_NOZZLE: heating")
        self.printer.respond("// OK_CAL_ZOFFSET: probing")
        self.clock.now += 5
        self.app.refresh()
        cal = self.app.cal
        self.assertEqual(cal.stage, "zoffset")
        self.assertEqual(cal.done_keys, {"pid_nozzle", "pid_bed"})
        self.assertEqual(cal.last_message, "OK_CAL_ZOFFSET: probing")
        self.assertIn("Z-offset", self.texts())
        self.assertIn("OK_CAL_ZOFFSET: probing", self.texts())
        self.printer.respond("// OK_CAL_PID_BED: old line arriving late")
        self.clock.now += 5
        self.app.refresh()
        self.assertEqual(cal.stage, "zoffset")  # a step never goes backwards

    def test_progress_is_a_time_estimate_and_never_reaches_one_before_the_end(self):
        self.start_all()
        cal = self.app.cal
        self.assertEqual(cal.fraction(cal.started), 0.0)
        self.assertLess(cal.fraction(cal.started + 100000), 1.0)
        mid = cal.fraction(cal.started + calibration.total_minutes(cal.keys) * 30)
        self.assertTrue(0.3 < mid < 0.7, mid)

    def test_elapsed_time_redraws_once_a_second(self):
        self.start_all()
        self.app.tick_timers()  # first tick draws the 0 s
        self.app.dirty = False
        self.clock.now += 0.2
        self.assertFalse(self.app.tick_timers())
        self.clock.now += 1.0
        self.assertTrue(self.app.tick_timers())

    def test_stop_asks_first_then_sends_the_emergency_stop(self):
        self.start_all()
        self.press("Durdur")
        self.assertIn("acil durdurma", self.app.modal.text.lower())
        self.assertFalse(self.printer.klippy == "shutdown")
        self.press("Devam")
        self.assertEqual(self.app.cal.phase, calibration.RUNNING)
        self.press("Durdur", "Evet, durdur")
        self.deferred.pop()()  # the emergency stop runs on its own urgent thread, the macro thread is still first
        self.assertEqual(self.printer.klippy, "shutdown")
        self.assertEqual(self.app.cal.phase, calibration.CANCELLED)
        self.assertIn("Klipper'ı yeniden başlat", self.buttons())
        # the macro call dies with Klipper; its late error must not turn "stopped" into "failed"
        self.finish_macro()
        self.assertEqual(self.app.cal.phase, calibration.CANCELLED)

    def test_failure_shows_the_error_and_allows_a_retry(self):
        self.start_all()
        self.printer.fail_next_gcode = "Heater extruder not heating at expected rate"
        self.finish_macro()
        self.assertEqual(self.app.cal.phase, calibration.FAILED)
        self.assertIn("Kalibrasyon başarısız", self.texts())
        self.assertIn("Heater extruder not heating at expected rate", self.texts())
        self.press("Yeniden dene")
        self.press("Başlat")
        self.finish_macro()
        self.assertEqual(self.app.cal.phase, calibration.DONE)

    def test_done_screen_leaves_to_the_list_and_keeps_the_choice(self):
        self.start_all()
        self.finish_macro()
        self.press("Bitir")
        self.assertEqual(self.app.pages, [("grp_calibration", None)])
        self.press("Yazıcı kalibrasyonu")
        self.assertEqual(self.app.cal.phase, calibration.SELECT)
        self.assertEqual(self.app.cal.selected, set(calibration.DEFAULT_SELECTION))

    def test_klipper_restart_at_the_end_is_not_a_failure(self):
        """The macro's SAVE_CONFIG restarts Klipper, so the request itself may die: wait, then read the result."""
        self.start_all()
        self.printer.respond("echo: OK_FULL_CALIBRATION: all chosen steps finished")
        self.printer.respond("echo: OK_CAL: saving the new values with SAVE_CONFIG, Klipper restarts")
        self.clock.now += 3
        self.app.refresh()  # the poll saw the final line before Klipper went down
        self.printer.fail_next_gcode = "Klippy Disconnected"
        self.finish_macro()
        self.assertEqual(self.app.cal.phase, calibration.RESTARTING)
        self.assertIn("Klipper yeniden başlıyor", self.texts())
        self.assertIsNone(self.buttons()["Durdur"].action)  # nothing left to stop: Klipper is saving
        self.printer.klippy = "startup"
        self.clock.now += 3
        self.app.refresh()
        self.app.tick_timers()
        self.assertTrue(self.app.cal.restart_seen)
        self.printer.klippy = "ready"
        self.clock.now += 3
        self.app.refresh()
        self.app.tick_timers()
        self.assertEqual(self.app.cal.phase, calibration.DONE)  # (the summary is read inline in tests)
        self.assertIn("z_offset", self.app.cal.after)

    def test_klipper_that_does_not_come_back_fails_the_run(self):
        self.start_all()
        self.printer.fail_next_gcode = "Klippy Disconnected"
        self.finish_macro()
        self.printer.klippy = "startup"
        self.app.refresh()
        self.app.tick_timers()
        self.clock.now += 400
        self.app.tick_timers()
        self.assertEqual(self.app.cal.phase, calibration.FAILED)

    def test_klipper_shutdown_after_the_error_fails_the_run(self):
        self.start_all()
        self.printer.fail_next_gcode = "Klippy not ready"
        self.finish_macro()
        self.printer.klippy = "shutdown"
        self.app.refresh()
        self.app.tick_timers()
        self.assertEqual(self.app.cal.phase, calibration.FAILED)


class OutcomeTests(CalibrationBase):
    """When is a run over?  Only when the printer or the request says so, never because time passed."""

    def start_all(self):
        self.open_page()
        self.press("Hepsini başlat", "Başlat")

    def poll_console(self, seconds=3):
        self.clock.now += seconds
        self.app.refresh()

    def test_an_accelerometer_error_is_a_failure_not_a_restart(self):
        error = ("Invalid adxl345 id (got 0 vs e5).\nThis is generally indicative of connection problems "
                 "(e.g. faulty wiring)")
        self.assertFalse(calibration.looks_like_restart(error))
        self.assertFalse(calibration.looks_like_restart("Klippy not ready"))
        self.assertTrue(calibration.looks_like_restart("Klippy Disconnected"))
        self.start_all()
        self.printer.fail_next_gcode = error
        self.finish_macro()
        self.assertEqual(self.app.cal.phase, calibration.FAILED)
        self.assertIn("Kalibrasyon başarısız", self.texts())
        self.clock.now += 100
        self.app.tick_timers()
        self.assertEqual(self.app.cal.phase, calibration.FAILED)
        self.assertFalse(self.app.cal.busy)  # the macro is over: the lock is free for the user to decide

    def test_a_restart_is_never_judged_by_time_alone(self):
        self.start_all()
        self.printer.fail_next_gcode = "Klippy Disconnected"
        self.finish_macro()
        self.assertEqual(self.app.cal.phase, calibration.RESTARTING)
        for _ in range(5):  # Klipper stays "ready" in every poll: no restart was seen
            self.clock.now += 10
            self.app.refresh()
            self.app.tick_timers()
        self.assertEqual(self.app.cal.phase, calibration.RESTARTING)
        self.assertEqual(self.calibration_gcodes()[-1].split()[0], "OK_FULL_CALIBRATION")
        self.clock.now += 100
        self.app.refresh()
        self.app.tick_timers()
        self.assertEqual(self.app.cal.phase, calibration.UNKNOWN)
        self.assertTrue(self.app.cal.busy)
        self.assertFalse(self.app.idle)

    def test_a_restart_seen_by_the_poll_between_two_ticks_counts(self):
        self.start_all()
        self.printer.respond("echo: OK_FULL_CALIBRATION: all chosen steps finished")
        self.printer.respond("echo: OK_CAL: nothing to save")
        self.clock.now += 3
        self.app.refresh()
        self.printer.fail_next_gcode = "Klippy Disconnected"
        self.finish_macro()
        self.printer.klippy = "startup"
        self.app.refresh()  # the poll sees it, the UI tick does not run meanwhile
        self.printer.klippy = "ready"
        self.app.refresh()
        self.app.tick_timers()
        self.assertEqual(self.app.cal.phase, calibration.DONE)

    def lose_connection(self):
        from kobra_screen.moonraker import MoonrakerError

        def broken(script, timeout=300):
            raise MoonrakerError("Moonraker'a ulaşılamıyor: timed out")  # the macro runs on, unseen
        self.app.client.gcode = broken
        self.start_all()
        self.finish_macro()

    def test_a_lost_connection_keeps_the_lock(self):
        self.lose_connection()
        cal = self.app.cal
        self.assertEqual(cal.phase, calibration.UNKNOWN)
        self.assertEqual(cal.unknown_reason, "lost")
        self.assertIn("Durum belirsiz", self.texts())
        self.clock.now += 5000
        self.app.tick_timers()
        self.assertEqual(cal.phase, calibration.UNKNOWN)  # a timeout never releases the lock
        self.assertFalse(self.app.idle)
        self.assertFalse(self.app.start_print("kutu_01.gcode"))
        self.assertFalse(self.app.cal_start())
        self.assertIn("Durdur", self.buttons())
        self.assertIn("Kilidi bırak", self.buttons())

    def test_the_macros_own_end_line_completes_an_unknown_run(self):
        self.lose_connection()
        self.printer.respond("echo: OK_CAL_MESH: done, the 'default' mesh profile is pending")  # a step, not the end
        self.poll_console()
        self.assertEqual(self.app.cal.phase, calibration.UNKNOWN)
        self.printer.respond("echo: OK_FULL_CALIBRATION: all chosen steps finished")
        self.printer.respond("echo: OK_CAL: nothing to save")
        self.poll_console()
        self.assertEqual(self.app.cal.phase, calibration.DONE)

    def test_an_error_line_fails_an_unknown_run(self):
        self.lose_connection()
        self.printer.respond("!! OK_CAL_SHAPER: no [resonance_tester] in the configuration")
        self.poll_console()
        self.assertEqual(self.app.cal.phase, calibration.FAILED)
        self.assertIn("resonance_tester", self.app.cal.error)

    def test_the_user_can_release_an_unknown_lock_after_confirming(self):
        self.lose_connection()
        self.press("Kilidi bırak")
        self.assertIsNotNone(self.app.modal)
        self.assertEqual(self.app.cal.phase, calibration.UNKNOWN)
        self.press("Vazgeç")
        self.assertEqual(self.app.cal.phase, calibration.UNKNOWN)
        self.press("Kilidi bırak", "Kilidi bırak")
        self.assertEqual(self.app.cal.phase, calibration.FAILED)
        self.assertFalse(self.app.cal.busy)

    def test_an_unknown_run_can_still_be_stopped(self):
        self.lose_connection()
        self.press("Durdur", "Evet, durdur")
        self.deferred.pop()()
        self.assertEqual(self.printer.klippy, "shutdown")
        self.assertEqual(self.app.cal.phase, calibration.CANCELLED)


class RunTokenTests(CalibrationBase):
    def test_an_old_thread_cannot_end_a_newer_run(self):
        self.open_page()
        self.assertTrue(self.app.cal_start(("zoffset",)))
        old_thread = self.deferred.pop(0)
        cal = self.app.cal
        first_id = cal.run_id
        cal.phase = calibration.FAILED  # e.g. released by the user while the old thread is still waiting
        cal.reset()
        self.assertTrue(self.app.cal_start(("mesh",)))
        self.assertEqual(cal.run_id, first_id + 1)
        old_thread()  # its macro "finishes" now
        self.app.refresh()
        self.assertEqual(cal.phase, calibration.RUNNING)
        self.assertEqual(cal.keys, ("mesh",))
        self.assertEqual(cal.after, {})
        self.finish_macro()
        self.assertEqual(cal.phase, calibration.DONE)

    def test_old_thread_error_does_not_fail_the_new_run(self):
        from kobra_screen.moonraker import MoonrakerError
        self.open_page()
        self.assertTrue(self.app.cal_start(("zoffset",)))
        cal = self.app.cal
        old_id = cal.run_id
        cal.phase = calibration.FAILED
        cal.reset()
        self.assertTrue(self.app.cal_start(("mesh",)))
        self.app._cal_finished(cal, old_id, "Moonraker'a ulaşılamıyor: timed out")
        self.assertEqual(cal.phase, calibration.RUNNING)


class MacroListRetryTests(CalibrationBase):
    def test_a_failed_object_list_is_asked_again(self):
        from kobra_screen.moonraker import MoonrakerError
        self.printer.cal_macros = list(CAL_MACROS)
        self.app.state.settings = {}
        real = self.app.client.objects_list
        calls = []

        def flaky():
            calls.append(1)
            if len(calls) == 1:
                raise MoonrakerError("boom")
            return real()
        self.app.client.objects_list = flaky
        self.app.refresh()
        self.assertIsNone(self.app.state.macros)
        self.assertFalse(self.app.calibration_available())
        self.app.refresh()
        self.assertEqual(len(calls), 2)
        self.assertEqual(self.app.cal_macros_present(), frozenset(CAL_MACROS))
        self.app.refresh()
        self.assertEqual(len(calls), 2)  # read once it worked


class MeshAfterRestartTests(CalibrationBase):
    def test_summary_falls_back_to_the_saved_profile(self):
        self.open_page()
        self.assertTrue(self.app.cal_start(("mesh", "zoffset")))
        self.finish_macro()
        # OK_FULL_CALIBRATION ended with SAVE_CONFIG: the fake restarted Klipper, the measured matrix is gone
        self.assertEqual(self.printer.status["bed_mesh"]["probed_matrix"], [[]])
        self.assertEqual(self.app.cal.after["mesh_points"], 25)
        self.assertEqual(self.app.cal_result_lines("mesh"), ["fark 0.28 mm", "-0.20 … +0.08 mm"])

    def test_profile_values_are_used_only_when_the_live_matrix_is_empty(self):
        mesh = {"probed_matrix": [[0.0, 0.1]], "profile_name": "x", "profiles": {"x": {"points": [[5.0]]}}}
        self.assertEqual(self.app._cal_mesh_values(mesh), [0.0, 0.1])
        mesh["probed_matrix"] = [[]]
        self.assertEqual(self.app._cal_mesh_values(mesh), [5.0])
        self.assertEqual(self.app._cal_mesh_values({"profile_name": "x", "profiles": {}}), [])
        self.assertEqual(self.app._cal_mesh_values({"probed_matrix": [[]], "profiles": {"default": {"points": [[1, 2]]}}}),
                         [1.0, 2.0])


class RecoveryTests(CalibrationBase):
    """The screen app restarted while a macro was running: take the lock back."""

    def fresh_app(self):
        app = App(Moonraker("127.0.0.1", self.httpd.server_address[1]), cache_dir=self.tmp.name,
                  wifi=FakeWifiManager(), rinkhals_home=self.tmp.name, lang="tr", clock_fn=self.clock,
                  run_urgent=self.deferred.append)
        app.extrusion_lock = False
        app.refresh()
        return app

    def test_a_running_macro_is_recovered_from_the_console(self):
        self.printer.respond("echo: OK_CAL_MESH: full bed mesh, bed 60 C")
        self.printer.status["idle_timeout"] = {"state": "Printing"}
        app = self.fresh_app()
        cal = app.cal
        self.assertEqual(cal.phase, calibration.UNKNOWN)
        self.assertEqual(cal.unknown_reason, "recovered")
        self.assertEqual(cal.stage, "mesh")
        self.assertFalse(app.idle)
        self.assertFalse(app.start_print("kutu_01.gcode"))
        # ... and its end line completes it
        self.printer.respond("echo: OK_CAL: nothing to save")
        self.clock.now += 3
        app.refresh()
        self.assertEqual(cal.phase, calibration.DONE)

    def test_a_hot_heater_also_counts_as_busy(self):
        self.printer.respond("echo: OK_CAL_PID_BED: bed PID tuning at 60 C")
        self.printer.status["heater_bed"]["target"] = 60.0
        self.assertEqual(self.fresh_app().cal.phase, calibration.UNKNOWN)

    def test_nothing_is_recovered_without_evidence(self):
        for lines, status in (
            ([], {"idle_timeout": {"state": "Printing"}}),  # busy, but no calibration line
            (["echo: OK_CAL_MESH: full bed mesh", "echo: OK_CAL: nothing to save"], {"idle_timeout": {"state": "Printing"}}),
            (["echo: OK_CAL_FLOW: tower done. Find the height"], {"idle_timeout": {"state": "Printing"}}),
            (["echo: OK_CAL_MESH: full bed mesh"], {"idle_timeout": {"state": "Ready"}}),  # idle printer
            (["echo: OK_CAL_MESH: full bed mesh"], {"idle_timeout": {"state": "Printing"},
                                                    "print_stats": {"state": "printing", "filename": "a.gcode"}}),
        ):
            printer = FakePrinter()
            printer.status.update(status)
            for line in lines:
                printer.respond(line)
            httpd = serve(printer, simulate=False)
            try:
                app = App(Moonraker("127.0.0.1", httpd.server_address[1]), cache_dir=self.tmp.name,
                          wifi=FakeWifiManager(), rinkhals_home=self.tmp.name, lang="tr")
                app.refresh()
                self.assertEqual(app.cal.phase, calibration.SELECT, (lines, status))
            finally:
                httpd.shutdown()
                httpd.server_close()

    def test_an_old_calibration_line_is_not_recovered(self):
        self.printer.gcode_store.append({"message": "echo: OK_CAL_MESH: full bed mesh", "type": "response",
                                         "time": __import__("time").time() - 7200})
        self.printer.status["idle_timeout"] = {"state": "Printing"}
        self.assertEqual(self.fresh_app().cal.phase, calibration.SELECT)


class FailedScreenTests(CalibrationBase):
    def test_failed_screen_offers_to_switch_the_heaters_off(self):
        self.open_page()
        self.assertTrue(self.app.cal_start(("pid_nozzle",)))
        self.printer.fail_next_gcode = "OK_CAL_PID_NOZZLE: TEMP=999 is outside 170-290 C"
        self.finish_macro()
        self.assertEqual(self.app.cal.phase, calibration.FAILED)
        self.assertIn("Isıtıcılar açık kalmış olabilir", self.texts())
        self.printer.status["extruder"]["target"] = 230.0
        self.press("Isıtıcıları kapat")
        self.assertEqual(self.printer.gcodes[-1], "M104 S0\nM140 S0")
        self.assertEqual(self.printer.status["extruder"]["target"], 0.0)
        self.assertEqual(self.printer.status["heater_bed"]["target"], 0.0)

    def test_heaters_off_works_under_the_heating_lock(self):
        self.app.heating_lock = True
        self.assertTrue(self.app.cal_heaters_off())


class GermanStopWordsTests(unittest.TestCase):
    def test_stop_and_back_are_not_both_abbrechen(self):
        de = lambda text: i18n.tr(text, "de")
        self.assertEqual(de("Durdur"), "Stopp")
        self.assertEqual(de("Devam"), "Weiter")
        self.assertEqual(de("Evet, durdur"), "Ja, stoppen")
        self.assertNotEqual(de("Devam"), de("Vazgeç"))
        self.assertNotEqual(de("Durdur"), de("Vazgeç"))
        self.assertIn("Die Düse heizt auf", de("Nozul ısınır ve tablaya basınç ilerletme (PA) test kulesi basılır; "
                                              "sonucu siz değerlendirirsiniz. Tabla boş ve temiz olsun. Başlatılsın mı?"))


@unittest.skipUnless(os.path.exists(CAL_CFG), "open-kobra/config/open_kobra_homing.cfg not found")
class CfgContractTests(unittest.TestCase):
    """The screen recognises macro output by text: every pattern must exist in the cfg the printer really runs."""

    @classmethod
    def setUpClass(cls):
        import re
        with open(CAL_CFG, encoding="utf-8") as handle:
            cls.text = handle.read()
        cls.messages = [m for m in re.findall(r'RESPOND TYPE=echo MSG="([^"]*)"', cls.text)
                        if m.startswith(("OK_CAL", "OK_FULL"))]
        cls.errors = [m for m in re.findall(r'action_raise_error\("([^"]*)"', cls.text)
                      if m.startswith(("OK_CAL", "OK_FULL", "Calibration refused"))]

    def test_the_cfg_has_every_macro_the_screen_calls(self):
        for macro in calibration.ALL_MACROS + ("OK_CAL_FLOW_RESTORE",):
            self.assertIn("[gcode_macro %s]" % macro, self.text, macro)

    def test_exactly_the_final_lines_count_as_the_end(self):
        finals = {m for m in self.messages if calibration.is_finish_line(m)}
        self.assertEqual({m.split(",")[0].split(".")[0] for m in finals},
                         {"OK_CAL: saving the new values with SAVE_CONFIG", "OK_CAL: nothing to save",
                          "OK_CAL_FLOW: tower done"})
        caller = [m for m in self.messages if "left to the caller" in m]
        self.assertTrue(caller)
        for message in caller:
            self.assertFalse(calibration.is_finish_line(message), message)
        self.assertTrue(any(calibration.is_saving_line(m) for m in self.messages))
        self.assertEqual([m for m in self.messages if calibration.is_all_steps_line(m)],
                         ["OK_FULL_CALIBRATION: all chosen steps finished"])

    def test_every_step_prints_lines_the_screen_attributes_to_it(self):
        for step in calibration.STEPS + (calibration.FLOW_STEP,):
            own = [m for m in self.messages if m.startswith(step.macro + ":")]
            self.assertTrue(own, step.macro)
            for message in own:
                self.assertEqual(calibration.parse_stage(message), step.key, message)
            if step.key != "flow":
                self.assertTrue([m for m in own if m.startswith(step.macro + ": done")], step.macro + " has no done line")
        self.assertTrue([m for m in self.messages if m.startswith("OK_CAL_FLOW: tower done")])

    def test_every_calibration_error_text_is_recognised(self):
        self.assertTrue(self.errors)
        for message in self.errors:
            self.assertTrue(calibration.is_calibration_error(message), message)

    def test_the_fake_prints_what_the_cfg_prints(self):
        printer = FakePrinter()
        printer.cal_macros = list(CAL_MACROS)
        printer.run_gcode("OK_FULL_CALIBRATION PID_NOZZLE=1 PID_BED=0 ZOFFSET=1 MESH=0 SHAPER=0")
        lines = [e["message"][len("echo: "):] for e in printer.gcode_store
                 if e["type"] == "response" and e["message"].startswith("echo: ")]
        self.assertTrue(all(any(line.startswith(m.split("{")[0].rstrip()) for m in self.messages) for line in lines), lines)
        self.assertTrue(calibration.is_all_steps_line(lines[-2]))
        self.assertTrue(calibration.is_finish_line(lines[-1]))
        self.assertEqual(sum("left to the caller" in line for line in lines), 2)


class FinishLineTests(CalibrationBase):
    """Only the run's very last line ends it: every step of OK_FULL_CALIBRATION prints its own "OK_CAL: ..." line."""

    # the exact lines open_kobra_homing.cfg prints (see CfgContractTests)
    CALLER = "echo: " + cfg_message("OK_CAL: new values are pending", "OK_CAL: new values are pending, SAVE_CONFIG was left to the caller")
    ALL = "echo: " + cfg_message("OK_FULL_CALIBRATION: all chosen steps finished", "OK_FULL_CALIBRATION: all chosen steps finished")
    SAVING = "echo: " + cfg_message("OK_CAL: saving", "OK_CAL: saving the new values with SAVE_CONFIG, Klipper restarts")

    def lose_connection(self):
        from kobra_screen.moonraker import MoonrakerError

        def broken(script, timeout=300):
            raise MoonrakerError("Moonraker'a ulaşılamıyor: timed out")
        self.app.client.gcode = broken
        self.open_page()
        self.press("Hepsini başlat", "Başlat")
        self.finish_macro()
        self.assertEqual(self.app.cal.phase, calibration.UNKNOWN)

    def poll(self):
        self.clock.now += 3
        self.app.refresh()

    def test_line_classification(self):
        for line in ("OK_CAL: saving the new values with SAVE_CONFIG, Klipper restarts", "OK_CAL: nothing to save",
                     "OK_CAL_FLOW: tower done. Find the height H"):
            self.assertTrue(calibration.is_finish_line(line), line)
        for line in ("OK_CAL: new values are pending, SAVE_CONFIG was left to the caller",
                     "OK_CAL_MESH: done, the 'default' mesh profile is pending", "OK_FULL_CALIBRATION: start",
                     "OK_FULL_CALIBRATION: all chosen steps finished", "OK_CAL_FLOW: pressure advance tower 30 mm"):
            self.assertFalse(calibration.is_finish_line(line), line)

    def test_an_intermediate_step_line_never_ends_a_full_run(self):
        self.lose_connection()
        self.printer.respond("echo: OK_FULL_CALIBRATION: start")
        self.printer.respond("echo: OK_CAL_PID_NOZZLE: done, new PID values are pending")
        self.printer.respond(self.CALLER)  # the first step is over, the other four are still to run
        self.poll()
        cal = self.app.cal
        self.assertEqual(cal.phase, calibration.UNKNOWN)
        self.assertFalse(cal.finished)
        self.assertFalse(self.app.idle)
        self.assertFalse(self.app.start_print("kutu_01.gcode"))
        for _ in range(4):
            self.printer.respond(self.CALLER)
        self.poll()
        self.assertEqual(cal.phase, calibration.UNKNOWN)

    def test_a_full_run_ends_only_after_all_steps_and_the_final_line(self):
        self.lose_connection()
        self.printer.respond(self.SAVING)  # a final-looking line without "all chosen steps finished" first
        self.poll()
        self.assertEqual(self.app.cal.phase, calibration.UNKNOWN)
        self.printer.respond(self.ALL)
        self.printer.respond("echo: OK_CAL: nothing to save")
        self.poll()
        self.assertEqual(self.app.cal.phase, calibration.DONE)

    def test_a_single_step_ends_with_its_final_line(self):
        self.open_page()
        from kobra_screen.moonraker import MoonrakerError

        def broken(script, timeout=300):
            raise MoonrakerError("Moonraker'a ulaşılamıyor: timed out")
        self.app.client.gcode = broken
        self.assertTrue(self.app.cal_start(("mesh",)))
        self.finish_macro()
        self.printer.respond("echo: OK_CAL_MESH: done, the 'default' mesh profile is pending")
        self.poll()
        self.assertEqual(self.app.cal.phase, calibration.UNKNOWN)
        self.printer.respond("echo: OK_CAL: nothing to save")  # no SAVE_CONFIG: no restart to wait for
        self.poll()
        self.assertEqual(self.app.cal.phase, calibration.DONE)

    def test_saving_line_waits_for_the_restart_before_reading_the_result(self):
        from kobra_screen.moonraker import MoonrakerError

        def broken(script, timeout=300):
            raise MoonrakerError("Moonraker'a ulaşılamıyor: timed out")
        self.open_page()
        self.app.client.gcode = broken
        self.assertTrue(self.app.cal_start(("mesh",)))
        self.finish_macro()
        self.printer.respond(self.SAVING)
        self.poll()
        cal = self.app.cal
        self.assertEqual(cal.phase, calibration.RESTARTING)  # SAVE_CONFIG restarts Klipper now
        self.assertTrue(cal.busy)
        self.printer.klippy = "startup"
        self.poll()
        self.printer.klippy = "ready"
        self.poll()
        self.app.tick_timers()
        self.assertEqual(cal.phase, calibration.DONE)

    def test_the_fake_prints_the_real_intermediate_lines(self):
        self.open_page()
        self.assertTrue(self.app.cal_start(("pid_nozzle", "mesh")))
        self.finish_macro()
        lines = [e["message"] for e in self.printer.gcode_store if e["type"] == "response"]
        self.assertEqual(sum(self.CALLER == l for l in lines), 2)
        self.assertEqual(lines[-2:], [self.ALL, self.SAVING])

    def test_foreign_error_lines_do_not_fail_the_run(self):
        self.lose_connection()
        self.printer.respond("!! ACE[0]: feed timeout on slot 2")
        self.poll()
        cal = self.app.cal
        self.assertEqual(cal.phase, calibration.UNKNOWN)
        self.assertEqual(cal.last_message, "ACE[0]: feed timeout on slot 2")  # shown, nothing more
        self.printer.respond("!! Must home axis first")
        self.poll()
        self.assertEqual(cal.phase, calibration.FAILED)

    def test_calibration_error_lines_are_recognised(self):
        for line in ("Calibration refused: a print is running (printing). Cancel it first.",
                     "OK_CAL_SHAPER: no [resonance_tester] in the configuration",
                     "Invalid adxl345 id (got 0 vs e5)", "Probe triggered prior to movement",
                     "Heater extruder not heating at expected rate", "Must home axis first",
                     "PID_CALIBRATE: Failed to converge"):
            self.assertTrue(calibration.is_calibration_error(line), line)
        for line in ("Move out of range", "Extrude below minimum temp", "Heater heater_bed not heating at expected rate"):
            self.assertTrue(calibration.is_calibration_error(line), line)
        for line in ("ACE[0]: feed timeout on slot 2", "Unknown command:\"FOO\"", "Timer too close"):
            self.assertFalse(calibration.is_calibration_error(line), line)


class RecoveryEndTests(RecoveryTests):
    def test_an_error_after_the_last_calibration_line_prevents_recovery(self):
        self.printer.respond("echo: OK_CAL_MESH: full bed mesh, bed 60 C")
        self.printer.respond("!! OK_CAL_MESH: bed mesh failed")
        self.printer.status["idle_timeout"] = {"state": "Printing"}
        self.assertEqual(self.fresh_app().cal.phase, calibration.SELECT)

    def test_a_foreign_error_does_not_prevent_recovery(self):
        self.printer.respond("echo: OK_CAL_MESH: full bed mesh, bed 60 C")
        self.printer.respond("!! ACE[0]: feed timeout")
        self.printer.status["idle_timeout"] = {"state": "Printing"}
        self.assertEqual(self.fresh_app().cal.phase, calibration.UNKNOWN)

    def test_a_final_line_after_the_last_step_line_prevents_recovery(self):
        self.printer.respond("echo: OK_CAL_MESH: done, the 'default' mesh profile is pending")
        self.printer.respond("echo: OK_CAL: saving the new values with SAVE_CONFIG, Klipper restarts")
        self.printer.status["idle_timeout"] = {"state": "Printing"}
        self.assertEqual(self.fresh_app().cal.phase, calibration.SELECT)

    def test_a_step_line_of_an_unfinished_full_run_is_recovered_and_needs_the_full_end(self):
        for line in ("echo: OK_FULL_CALIBRATION: start", "echo: OK_CAL_ZOFFSET: done, the new Z-offset is pending",
                     FinishLineTests.CALLER):
            self.printer.respond(line)
        self.printer.status["idle_timeout"] = {"state": "Printing"}
        app = self.fresh_app()
        cal = app.cal
        self.assertEqual(cal.phase, calibration.UNKNOWN)
        self.assertEqual(cal.keys, calibration.DEFAULT_SELECTION)
        self.printer.respond("echo: OK_CAL: nothing to save")  # not preceded by "all chosen steps finished"
        self.clock.now += 3
        app.refresh()
        self.assertEqual(cal.phase, calibration.UNKNOWN)
        self.printer.respond(FinishLineTests.ALL)
        self.printer.respond("echo: OK_CAL: nothing to save")
        self.clock.now += 3
        app.refresh()
        self.assertEqual(cal.phase, calibration.DONE)


class RestartWithoutFinishTests(CalibrationBase):
    """A Klipper restart in the middle of a run (FIRMWARE_RESTART, crash) must not look like a finished run."""

    def start_and_drop(self):
        self.open_page()
        self.press("Hepsini başlat", "Başlat")
        self.printer.respond("echo: OK_CAL_PID_NOZZLE: done, new PID values are pending")
        self.printer.respond(FinishLineTests.CALLER)
        self.clock.now += 3
        self.app.refresh()
        self.printer.fail_next_gcode = "Klippy Disconnected"
        self.finish_macro()
        self.assertEqual(self.app.cal.phase, calibration.RESTARTING)

    def restart(self):
        self.printer.klippy = "startup"
        self.clock.now += 3
        self.app.refresh()
        self.app.tick_timers()
        self.printer.klippy = "ready"
        self.clock.now += 3
        self.app.refresh()
        self.app.tick_timers()

    def test_restart_without_the_final_line_is_interrupted_not_done(self):
        self.start_and_drop()
        self.restart()
        cal = self.app.cal
        self.assertEqual(cal.phase, calibration.INTERRUPTED)
        self.assertFalse(cal.busy)
        self.assertNotIn("Kalibrasyon tamamlandı", self.texts())
        self.assertIn("Kalibrasyon kesildi", self.texts())
        self.assertEqual(self.app.cal.after, {})

    def test_the_final_line_missed_by_the_poll_is_found_in_the_console_afterwards(self):
        self.start_and_drop()
        self.printer.respond(FinishLineTests.ALL)
        self.printer.respond(FinishLineTests.SAVING)
        cal = self.app.cal
        self.assertFalse(cal.finished)  # no poll ran between the line and the restart
        self.printer.klippy = "startup"
        self.app.state.klippy = "startup"  # the poll saw Klipper down, but not the console (nothing synced yet)
        self.app.cal_note_klippy(False)
        self.printer.klippy = "ready"
        self.app.state.klippy = "ready"
        self.app.cal_tick()  # Klipper is back: the console is read once more
        self.assertEqual(cal.phase, calibration.DONE)
        self.assertTrue(cal.finished)

    def test_a_multi_step_run_needs_all_steps_line_in_the_console_too(self):
        self.start_and_drop()
        self.printer.respond(FinishLineTests.SAVING)  # a final-looking line without "all chosen steps finished"
        self.app.cal_note_klippy(False)
        self.app.cal_tick()
        self.app.state.klippy = "ready"
        self.app.cal_tick()
        self.assertEqual(self.app.cal.phase, calibration.INTERRUPTED)


class StopTests(CalibrationBase):
    def test_a_macro_is_not_sent_when_the_run_was_stopped_during_the_snapshot(self):
        self.open_page()
        self.assertTrue(self.app.cal_start(("mesh",)))
        thread = self.deferred.pop(0)
        self.app.cal.cancelled = True
        self.app.cal.phase = calibration.CANCELLED
        thread()
        self.assertEqual(self.calibration_gcodes(), [])

    def test_a_replaced_run_is_not_sent_either(self):
        self.open_page()
        self.assertTrue(self.app.cal_start(("mesh",)))
        thread = self.deferred.pop(0)
        self.app.cal.phase = calibration.FAILED
        self.app.cal.reset()
        thread()
        self.assertEqual(self.calibration_gcodes(), [])

    def test_a_failed_emergency_stop_keeps_the_lock_and_can_be_retried(self):
        from kobra_screen.moonraker import MoonrakerError
        self.open_page()
        self.press("Hepsini başlat", "Başlat")
        real = self.app.client.emergency_stop
        calls = []

        def flaky(timeout=None):
            calls.append(1)
            if len(calls) == 1:
                raise MoonrakerError("Moonraker'a ulaşılamıyor: timed out")
            return real(timeout)
        self.app.client.emergency_stop = flaky
        self.press("Durdur", "Evet, durdur")
        self.deferred.pop()()
        cal = self.app.cal
        self.assertEqual(cal.phase, calibration.RUNNING)  # not "stopped", heaters are not known to be off
        self.assertFalse(cal.cancelled)
        self.assertTrue(cal.busy)
        self.assertIn("Acil durdurma gönderilemedi", self.app.message)
        self.assertNotIn("Kalibrasyon durduruldu", self.texts())
        self.press("Durdur", "Evet, durdur")
        self.deferred.pop()()
        self.assertEqual(cal.phase, calibration.CANCELLED)
        self.assertEqual(self.printer.klippy, "shutdown")


class FlowRestoreTests(CalibrationBase):
    def fail_flow(self):
        self.open_page()
        self.assertTrue(self.app.cal_start(("flow",)))
        self.printer.fail_next_gcode = "OK_CAL_FLOW: TEMP, BED, HEIGHT or PA_MAX is outside the allowed range"
        self.finish_macro()
        self.assertEqual(self.app.cal.phase, calibration.FAILED)

    def test_failed_pa_tower_offers_restore(self):
        self.fail_flow()
        self.assertIn("Ayarları geri al", self.buttons())
        self.press("Ayarları geri al")
        self.assertEqual(self.printer.gcodes[-1], "OK_CAL_FLOW_RESTORE")

    def test_restore_is_passive_without_its_macro_and_absent_for_other_steps(self):
        self.printer.cal_macros = [m for m in CAL_MACROS if m != "OK_CAL_FLOW"] + ["OK_CAL_FLOW"]
        self.fail_flow()
        self.app.state.macros = frozenset(self.app.state.macros) - {"OK_CAL_FLOW_RESTORE"}
        self.assertIsNone(self.buttons()["Ayarları geri al"].action)
        self.app.cal_finish()
        self.assertTrue(self.app.cal_start(("mesh",)))
        self.printer.fail_next_gcode = "OK_CAL_MESH: bed mesh failed"
        self.finish_macro()
        self.assertNotIn("Ayarları geri al", self.buttons())


class ShaperTimeTests(unittest.TestCase):
    def test_shaper_estimate_matches_the_macro(self):
        self.assertEqual(calibration.BY_KEY["shaper"].minutes, 15)
        self.assertEqual(calibration.total_minutes(calibration.DEFAULT_SELECTION), 38)


class InterruptedTests(CalibrationBase):
    def lose(self):
        from kobra_screen.moonraker import MoonrakerError

        def broken(script, timeout=300):
            raise MoonrakerError("Moonraker'a ulaşılamıyor: timed out")
        self.app.client.gcode = broken
        self.open_page()
        self.press("Hepsini başlat", "Başlat")
        self.finish_macro()
        self.assertEqual(self.app.cal.phase, calibration.UNKNOWN)

    def test_klipper_going_down_and_coming_back_releases_the_lock_without_saying_done(self):
        self.lose()
        self.printer.klippy = "startup"
        self.app.refresh()
        self.app.tick_timers()
        self.assertEqual(self.app.cal.phase, calibration.UNKNOWN)  # still down: nothing to judge yet
        self.printer.klippy = "ready"
        self.app.refresh()
        self.app.tick_timers()
        cal = self.app.cal
        self.assertEqual(cal.phase, calibration.INTERRUPTED)
        self.assertFalse(cal.busy)
        self.assertTrue(self.app.idle)
        self.assertIn("Kalibrasyon kesildi", self.texts())
        self.assertIn("Klipper yeniden başladı; sonuçları kontrol edin", self.texts())
        self.assertNotIn("Kalibrasyon tamamlandı", self.texts())
        self.press("Tamam")
        self.assertEqual(self.app.cal.phase, calibration.SELECT)

    def test_a_dropped_moonraker_connection_is_not_a_klipper_restart(self):
        self.lose()
        self.app.cal_note_klippy(False, connected=False)  # Moonraker unreachable: says nothing about Klipper
        self.printer.klippy = "ready"
        self.app.refresh()
        self.app.tick_timers()
        self.assertEqual(self.app.cal.phase, calibration.UNKNOWN)
        self.assertFalse(self.app.cal.restart_seen)

    def test_a_restart_seen_before_the_error_does_not_release_a_later_unknown(self):
        self.lose()
        self.assertFalse(self.app.cal.restart_seen)
        self.clock.now += 1000
        self.app.refresh()
        self.app.tick_timers()
        self.assertEqual(self.app.cal.phase, calibration.UNKNOWN)


class ResultTests(CalibrationBase):
    def run_steps(self, keys):
        self.assertTrue(self.app.cal_start(keys))
        self.finish_macro()

    def test_full_run_summary_reads_values_from_moonraker(self):
        self.open_page()
        self.run_steps(calibration.DEFAULT_SELECTION)
        cal = self.app.cal
        self.assertEqual(cal.phase, calibration.DONE)
        self.assertFalse(cal.save_pending)  # OK_FULL_CALIBRATION saved by itself
        self.assertEqual(self.app.cal_result_lines("zoffset"), ["-0.172 mm", "önce -0.165 mm"])
        self.assertEqual(self.app.cal_result_lines("pid_nozzle"), ["Kp 23.4 · Ki 1.92", "Kd 71.4"])
        self.assertEqual(self.app.cal_result_lines("pid_bed"), ["Kp 54.0 · Ki 0.77", "Kd 948.2"])
        mesh = self.app.cal_result_lines("mesh")
        self.assertEqual(mesh, ["fark 0.28 mm", "-0.20 … +0.08 mm"])
        self.assertEqual(self.app.cal_result_lines("shaper"), ["X: MZV 54.2 Hz", "Y: EI 41.0 Hz"])
        texts = self.texts()
        self.assertIn("Kalibrasyon tamamlandı", texts)
        self.assertIn("Bitir", texts)
        self.assertNotIn("Kaydet", texts)

    def test_new_bed_mesh_is_reloaded_after_a_mesh_run(self):
        self.printer.config_files["printer_mutable.cfg"] = b"{}"
        self.run_steps(("mesh",))
        self.assertEqual(self.app.state.status["bed_mesh"]["profile_name"], "default")

    def test_single_step_leaves_results_pending_until_saved(self):
        self.printer.save_on_finish = False  # a macro that left the SAVE_CONFIG to the caller
        self.open_page()
        self.run_steps(("pid_nozzle",))
        cal = self.app.cal
        self.assertTrue(cal.save_pending)
        self.assertIn("Sonuçlar henüz kaydedilmedi", self.texts())
        self.press("Kaydet")
        self.assertEqual(self.printer.gcodes[-1], "SAVE_CONFIG")
        self.assertEqual(self.printer.pending_items, {})
        self.assertEqual(self.app.cal.phase, calibration.SELECT)
        self.assertEqual(self.app.pages, [("grp_calibration", None)])  # back on the Calibration group

    def test_leaving_without_saving_sends_nothing(self):
        self.printer.save_on_finish = False
        self.open_page()
        self.run_steps(("shaper",))
        self.press("Sonra")
        self.assertNotIn("SAVE_CONFIG", self.printer.gcodes)
        self.assertTrue(self.printer.pending_items)

    def test_flow_summary_is_honest_about_manual_input(self):
        self.open_page()
        self.run_steps(("flow",))
        self.assertEqual(self.app.cal_result_lines("flow"), ["Kuleyi inceleyip PA değerini elle girin"])

    def test_values_the_printer_cannot_tell_say_so(self):
        self.open_page()
        self.run_steps(("mesh",))
        self.app.cal.after = {}
        self.assertIn("Değer okunamadı", [item.widget.text for item in self.app.layout()
                                          if isinstance(item.widget, Label)])

    def test_the_run_is_in_the_event_log(self):
        self.open_page()
        self.run_steps(("zoffset",))
        messages = [e["message"] for e in self.app.event_log]
        self.assertTrue(any(m.startswith("Kalibrasyon başladı: OK_CAL_ZOFFSET") for m in messages), messages)
        self.assertIn("Kalibrasyon tamamlandı", messages)


class LayoutTests(CalibrationBase):
    """Every calibration view fits the 272x480 panel in every language (strict checks of test_i18n)."""

    def views(self):
        app = self.app
        deferred = self.deferred
        app.select_tab("settings")
        yield "settings"
        self.press("Kalibrasyon")
        yield "calibration group"
        self.printer.cal_macros = []
        app.state.settings = {}
        app.refresh()
        yield "settings no macros"
        self.printer.cal_macros = list(CAL_MACROS)
        app.state.settings = {}
        app.refresh()
        self.press("Yazıcı kalibrasyonu")
        yield "select"
        self.printer.status["print_stats"]["state"] = "printing"
        app.refresh()
        yield "select printing"
        self.printer.status["print_stats"]["state"] = "standby"
        app.refresh()
        app.heating_lock = True
        yield "select heating lock"
        app.heating_lock = False
        self.printer.cal_macros = ["OK_CAL_MESH"]
        app.state.settings = {}
        app.refresh()
        yield "select partial"
        self.printer.cal_macros = list(CAL_MACROS)
        app.state.settings = {}
        app.refresh()
        self.press("Hepsini başlat")
        yield "confirm all"
        self.press("Vazgeç")
        self.press("Akış / PA testi")
        yield "confirm flow"
        self.press("Vazgeç")
        self.press("Hepsini başlat", "Başlat")
        yield "running"
        self.printer.status["extruder"].update(target=230.0, temperature=120.0)
        app.refresh()
        yield "running nozzle heating"
        self.printer.status["extruder"].update(target=0.0, temperature=24.0)
        self.printer.status["heater_bed"].update(target=60.0, temperature=30.0)
        app.refresh()
        yield "running bed heating"
        app.cal.note_stage("mesh", app._clock())
        app.cal.last_message = "OK_CAL_MESH: probe point 12 of 25 at X120.0 Y120.0 (very long text here)"
        self.clock.now += 3725
        yield "running mesh"
        self.press("Durdur")
        yield "stop confirm"
        self.press("Devam")
        app.cal.phase = calibration.RESTARTING
        yield "restarting"
        app.cal.phase = calibration.UNKNOWN
        for reason in ("lost", "recovered", "restart"):
            app.cal.unknown_reason = reason
            yield "unknown " + reason
        app.cal.phase = calibration.RUNNING
        self.deferred.pop(0)()
        app.refresh()
        yield "done"
        app.cal.save_pending = True
        yield "done pending"
        app.cal.after = {}
        yield "done no values"
        self.press("Sonra")
        self.press("Ayarlar", "Kalibrasyon", "Yazıcı kalibrasyonu")
        app.cal.begin(("pid_nozzle", "mesh"), "x", 0.0)
        app.cal.phase = calibration.FAILED
        app.cal.error = "Heater extruder not heating at expected rate"
        yield "failed"
        app.cal.begin(("flow",), "x", 0.0)
        app.cal.phase = calibration.FAILED
        app.cal.error = "OK_CAL_FLOW: TEMP, BED, HEIGHT (10-60 mm) or PA_MAX (0-0.3) is outside the allowed range"
        yield "failed flow"
        app.cal.phase = calibration.INTERRUPTED
        yield "interrupted"
        app.cal.phase = calibration.CANCELLED
        yield "stopped"

    def check(self, lang):
        self.lang = lang
        self.app.lang = lang
        seen = 0
        for name in self.views():
            test_i18n.I18nTests._assert_layout_fits(self, self.app, "%s:%s" % (lang, name))
            seen += 1
        self.assertGreater(seen, 15)

    @unittest.skipUnless(render_pil.ui_font_available(), "needs AlibabaSans-Regular.ttf")
    def test_every_calibration_view_fits_in_turkish(self):
        self.check("tr")

    @unittest.skipUnless(render_pil.ui_font_available(), "needs AlibabaSans-Regular.ttf")
    def test_every_calibration_view_fits_in_english(self):
        self.check("en")

    @unittest.skipUnless(render_pil.ui_font_available(), "needs AlibabaSans-Regular.ttf")
    def test_every_calibration_view_fits_in_german(self):
        self.check("de")

    def test_every_view_renders(self):
        for name in self.views():
            self.assertEqual(render(self.app.layout()).size, (272, 480), name)

    def test_page_is_a_debug_goto_target_and_never_starts_anything(self):
        self.assertTrue(self.app.debug_goto("page:calibration"))
        self.assertEqual(self.app.pages[-1][0], "calibration")
        self.assertEqual(self.printer.gcodes, [])
        self.assertEqual(self.deferred, [])


if __name__ == "__main__":
    unittest.main()
