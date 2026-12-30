"""Findings of the December 2026 review that were reproduced and fixed."""

import tempfile
import threading
import time
import unittest
from unittest import mock

from fake_moonraker import FakePrinter, serve
from kobra_screen import network, screens_ace, tracker
from kobra_screen.app import App
from kobra_screen.app_models import Confirm
from kobra_screen.moonraker import Moonraker, MoonrakerError


class Base(unittest.TestCase):
    def setUp(self):
        self.printer = FakePrinter()
        self.httpd = serve(self.printer, simulate=False)
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.app = App(Moonraker("127.0.0.1", self.httpd.server_address[1]), cache_dir=tmp.name, rinkhals_home=tmp.name)
        self.app.extrusion_lock = self.app.heating_lock = False
        self.app.refresh()
        self.sent = []
        self.app.gcode = lambda script, *a, **k: self.sent.append(script) or True

    def printing(self, state="printing"):
        self.printer.status["print_stats"]["state"] = state
        self.printer.status["extruder"]["target"] = 220
        self.printer.status["heater_bed"]["target"] = 60
        self.app.refresh()

    def console(self, *lines):
        store = [{"type": "response", "message": m, "time": t} for t, m in lines]
        self.app.client.gcode_store = lambda count=0: {"gcode_store": store}
        self.app._sync_gcode_errors()


class HeaterOffDuringPrint(Base):
    """24: one wrong tap cooled the nozzle of a running print."""

    def heat_page(self):
        self.app.select_tab("control")
        for name in ("Isı", "Sıcaklık"):
            self.app.press(name)

    def test_question_first(self):
        self.printing()
        self.heat_page()
        self.assertTrue(self.app.press("Hepsini kapat"))
        self.assertEqual(self.sent, [])
        self.assertIsInstance(self.app.modal, Confirm)
        self.app.press("Evet")
        self.assertEqual(self.sent, ["TURN_OFF_HEATERS"])

    def test_no_question_when_idle(self):
        self.heat_page()
        self.assertTrue(self.app.press("Hepsini kapat"))
        self.assertEqual(self.sent, ["TURN_OFF_HEATERS"])


class KlipperDiedDuringPrint(Base):
    """N3: the last polled print_stats kept the recovery buttons locked."""

    def test_not_printing_after_shutdown(self):
        self.printing()
        self.assertTrue(self.app.printing)
        self.printer.klippy = "shutdown"
        self.app.refresh()
        self.assertFalse(self.app.printing)
        self.assertFalse(self.app.idle)


class WizardWhilePrinting(Base):
    """N4: the question stayed open while a print was started elsewhere."""

    def test_refused(self):
        self.printing()
        self.assertFalse(self.app.start_wizard("level"))
        self.assertIsNone(self.app.wizard)

    def test_unload_by_hand_is_refused_for_ace_filament(self):
        with mock.patch.object(self.app, "active_spool_key", lambda: "2"):     # 17
            screens_ace._unload_by_hand(self.app)
            self.assertIsNone(self.app.wizard)
            self.assertIn("ACE", self.app.message)
        with mock.patch.object(self.app, "active_spool_key", lambda: "external"):
            screens_ace._unload_by_hand(self.app)
            self.assertIsNotNone(self.app.wizard)


class LimitsRollback(Base):
    """N5: Klipper answers "ready" for a moment after the restart request; that cancelled the way back."""

    def test_ready_before_the_restart_does_not_cancel_it(self):
        self.app.client.firmware_restart = lambda: None
        self.app._pending_rollback_prev = "[old]"
        self.app.restart_klipper()
        self.app.refresh()
        self.assertIsNotNone(self.app._limits_rollback)
        self.printer.klippy = "startup"
        self.app.refresh()
        self.printer.klippy = "ready"
        self.app.refresh()
        self.assertIsNone(self.app._limits_rollback)


class Prompts(Base):
    """N6: a dialog of the ACE driver was lost when a keypad was open."""

    def test_shown_after_the_keypad_closes(self):
        self.console()
        now = time.time()
        self.app.keypad("x", 0, 10, lambda v: None)
        lines = [(now, "// action:prompt_begin Tool Change Failed"), (now + .1, "// action:prompt_text hata"),
                 (now + .2, "// action:prompt_button Retry T1|T1|primary"), (now + .3, "// action:prompt_show")]
        self.console(*lines)
        self.assertEqual(type(self.app.modal).__name__, "Keypad")
        self.app.close_modal()
        self.console(*lines)
        self.assertEqual(type(self.app.modal).__name__, "PromptDialog")
        self.app.close_modal()
        self.console(*lines)
        self.assertIsNone(self.app.modal, "closed by the user: it must not come back")


class ClockWentBack(Base):
    """14: no new error was shown while the clock was behind the last one seen."""

    def errors(self):
        return [e["message"] for e in self.app.event_log if e["severity"] == "error"]

    def test_new_error_is_shown(self):
        now = time.time()
        self.console((now, "!! eski"))
        self.app._wall_clock = lambda: now - 86400
        self.console((now - 86400, "!! yeni"))
        self.assertIn("yeni", " ".join(self.errors()))

    def test_cleared_history_stays_cleared(self):
        now = time.time()
        self.console((now - 60, "!! eski"))
        self.app.clear_events()
        self.app._seen_gcode_errors.clear()
        self.console((now - 60, "!! eski"))
        self.assertEqual(self.errors(), [])

    def test_old_lines_are_not_repeated(self):
        now = time.time()
        self.console((now, "!! eski"))
        self.app._seen_gcode_errors.clear()     # as after a restart of the screen app
        n = len(self.errors())
        self.console((now, "!! eski"), (now + 5, "// ok"))
        self.assertEqual(len(self.errors()), n)


class Metadata(Base):
    """N8: a missing thumbnail threw away print time, filament and colours."""

    def test_kept_without_thumbnail(self):
        self.app.client.metadata = lambda name: {"filament_total": 1234.0, "thumbnails": [
            {"relative_path": ".thumbs/a.png", "width": 48}]}
        self.app.client.download = mock.Mock(side_effect=MoonrakerError("404"))
        self.app.load_metadata("a.gcode")
        self.assertEqual(self.app.meta["a.gcode"]["filament_total"], 1234.0)


class TemperatureHistory(Base):
    """One failed request switched the history chart off until the next start of the app."""

    def test_only_a_refusal_switches_it_off(self):
        for text, supported in (("Moonraker'a ulaşılamıyor: timed out", True), ("Not Found", False)):
            self.app.client.temperature_store = mock.Mock(side_effect=MoonrakerError(text))
            self.app._sync_temperature_store()
            self.assertEqual(self.app._temp_store_supported, supported)


class SeveralColours(Base):
    """22: the total of all colours was compared with the active spool."""

    def test_no_warning_from_one_spool(self):
        self.app.spool_info = lambda key: {"configured": True, "remaining_mm": 100.0, "material": "PLA"}
        meta = {"filament_total": 5000.0}
        self.assertIsNotNone(self.app.check_print_filament_warning("a", dict(meta, referenced_tools=[0])))
        self.assertIsNone(self.app.check_print_filament_warning("a", dict(meta, referenced_tools=[0, 1])))


class HeatingLock(Base):
    """18: "Retry T1" heats the nozzle although the heating lock is on."""

    def test_tool_command_heats(self):
        self.assertTrue(self.app.script_heats_printer("T1"))
        self.assertFalse(self.app.script_heats_printer("TURN_OFF_HEATERS"))


class EventLogLocks(Base):
    """N1: the log was written with the locks taken in the opposite order of the calibration code."""

    def test_writer_does_not_need_the_main_lock_inside_the_io_lock(self):
        done = threading.Event()
        entered, go = threading.Event(), threading.Event()
        save = tracker.save_event_log

        def slow_save(*a, **k):
            entered.set()
            go.wait(5)
            return save(*a, **k)
        with mock.patch.object(tracker, "save_event_log", slow_save):
            threading.Thread(target=lambda: self.app.log_event("a"), daemon=True).start()
            self.assertTrue(entered.wait(5))
            # calibration code: main lock held, then the log
            threading.Thread(target=self.locked_log, args=(done,), daemon=True).start()
            time.sleep(0.2)
            go.set()
            self.assertTrue(done.wait(5), "deadlock")

    def locked_log(self, done):
        with self.app._lock:
            self.app.log_event("b")
        done.set()

    def test_older_snapshot_never_wins(self):
        self.app._events_saved_seq = 10 ** 6
        with mock.patch.object(tracker, "save_event_log") as save:
            self.app._persist_event_log()
        save.assert_not_called()


class WifiQuotes(unittest.TestCase):
    """21: wpa_supplicant takes the text between the first and the last quote as it is."""

    def test_no_escaping(self):
        block = network._format_network_block('a"b\\c', 'p"w\\d12345', "[WPA2-PSK-CCMP]")
        self.assertIn('\tssid="a"b\\c"', block)
        self.assertIn('\tpsk="p"w\\d12345"', block)

    def test_written_networks_are_read_back(self):
        for ssid, password in (('Ev"Ag', "sifre1234"), ("Ag\\", "sifre1234"), ("A", 'ab"{cd1234'), ("A", 'ab\\"}cd1234'),
                               ("A", "abcdefg\\"), ("A # b", "ab#{cd1234")):
            with self.subTest(ssid=ssid, password=password):
                text = "\n".join(["ctrl_interface=/x"] + network._format_network_block(ssid, password, "[WPA2-PSK-CCMP]")
                                 + network._format_network_block("Ikinci", "12345678", "[WPA2-PSK-CCMP]"))
                self.assertEqual([n[0] for n in network.parse_wpa_conf(text)[1]], [ssid, "Ikinci"])


if __name__ == "__main__":
    unittest.main()
