"""Findings of the December 2026 review that were reproduced and fixed."""

import unittest
from unittest import mock

from tests._fakes import make_manager, open_fake_port, FakeGcmd, FakeSerial
import ace.commands as commands


class Base(unittest.TestCase):
    state = "printing"

    def setUp(self):
        self.printer, self.manager = make_manager(print_state=self.state)
        self.gcode = self.printer.gcode
        self.reactor = self.printer.reactor
        self.ace = self.manager.instances[0]
        self.serial = self.ace.serial_mgr
        for slot in self.ace.inventory:
            slot.update(status="ready", material="PLA", color=[1, 1, 1], temp=200)

    def cmd(self, func, **params):
        return func(FakeGcmd(self.gcode, params))


class UsbLostWhileConnecting(Base):
    """5: connect() runs in a reactor timer; anything but SerialException used to shut Klipper down."""

    def check(self, exc):
        class Dying(FakeSerial):
            def reset_input_buffer(self):
                raise exc
        opened = []
        self.serial._open_serial = lambda port, baud: opened.append(Dying(port)) or opened[-1]
        self.serial.connect_timer = "retry timer"
        self.assertFalse(self.serial.connect("/dev/ttyACM0", 115200))
        self.assertTrue(opened[0].closed)
        self.assertFalse(self.serial.is_connected())
        self.assertEqual(self.serial.connect_timer, "retry timer", "the retry must go on")
        self.assertNotEqual(self.serial.connection_state, "connected")

    def test_oserror(self):
        self.check(OSError(5, "Input/output error"))

    def test_termios_error(self):
        import termios
        self.check(termios.error(5, "Input/output error"))

    def test_open_fails(self):
        self.serial._open_serial = mock.Mock(side_effect=OSError(19, "No such device"))
        self.assertFalse(self.serial.connect("/dev/ttyACM0", 115200))


class FullUnload(Base):
    """3: unloading another slot must not forget the filament in the nozzle."""
    state = "standby"

    def setUp(self):
        super().setUp()
        self.manager.state.set("ace_current_index", 0)
        self.manager.full_unload_slot = lambda tool: True

    def test_other_slot_keeps_the_loaded_tool(self):
        self.cmd(commands.cmd_ACE_FULL_UNLOAD, TOOL=2)
        self.assertEqual(self.manager.state.get("ace_current_index"), 0)

    def test_loaded_tool_is_cleared(self):
        self.cmd(commands.cmd_ACE_FULL_UNLOAD, TOOL=0)
        self.assertEqual(self.manager.state.get("ace_current_index"), -1)


class FeedAssistOfAnotherSlot(Base):
    """25: a second filament must not be pushed into the shared tube during a print."""

    def setUp(self):
        super().setUp()
        open_fake_port(self.serial)
        self.enabled = []
        self.ace._enable_feed_assist = self.enabled.append
        self.manager.state.set("ace_current_index", 1)

    def test_refused_for_another_slot(self):
        with self.assertRaises(Exception):
            self.cmd(commands.cmd_ACE_ENABLE_FEED_ASSIST, INSTANCE=0, INDEX=0)
        self.assertEqual(self.enabled, [])

    def test_allowed_for_the_loaded_slot(self):
        self.cmd(commands.cmd_ACE_ENABLE_FEED_ASSIST, INSTANCE=0, INDEX=1)
        self.assertEqual(self.enabled, [1])

    def test_allowed_when_idle(self):
        self.printer.print_stats.state = "standby"
        self.cmd(commands.cmd_ACE_ENABLE_FEED_ASSIST, INSTANCE=0, INDEX=0)
        self.assertEqual(self.enabled, [0])


class EndlessSpoolWithoutMap(Base):
    """12: after a swap the file's T<n> of the empty slot goes to the new one, with or without a tool map."""

    def swap(self):
        self.manager.perform_tool_change = lambda *a, **k: "ok"
        self.manager.endless_spool.execute_swap(0, 2)

    def test_no_map(self):
        self.swap()
        self.assertEqual([self.manager.map_tool(t) for t in range(4)], [2, 1, 2, 3])

    def test_with_map(self):
        self.manager.set_tool_map({0: 1, 1: 0})
        self.swap()
        self.assertEqual([self.manager.map_tool(t) for t in (0, 1)], [1, 2])

    def test_map_ends_with_the_print(self):
        self.swap()
        self.manager.update_tool_map_lifecycle(prefetch=False)
        self.printer.print_stats.state = "complete"
        self.manager.update_tool_map_lifecycle(prefetch=False)
        self.assertEqual(self.manager.map_tool(0), 0)


class AutoMapAsksAgain(Base):
    """11: an empty metadata answer was remembered, so the 'up to 3 tries' never asked again."""

    def test_second_try_gets_the_answer(self):
        self.printer.print_stats.filename = "a.gcode"
        open_fake_port(self.serial)
        mapper = self.manager._auto_tool_mapper
        answers = [None, {"filament_colors": ["#010101"]}]
        asked = []
        mapper._metadata_fetcher = lambda name: asked.append(name) or answers[len(asked) - 1]
        self.assertIsNone(mapper._await_metadata("a.gcode"))
        with mock.patch.object(self.manager, "is_ace_connected", lambda: True):
            mapper.ensure_for_toolchange()      # drops the empty answer
            mapper._await_metadata("a.gcode")
        self.assertEqual(len(asked), 2)

    def test_background_prefetch_repeats_until_there_is_an_answer(self):
        mapper = self.manager._auto_tool_mapper
        answers = [None, {"x": 1}, {"x": 2}]
        asked = []
        mapper._metadata_fetcher = lambda name: asked.append(name) or answers[len(asked) - 1]
        for _ in range(3):
            mapper._start_prefetch("a.gcode").done.wait(2)
        self.assertEqual(len(asked), 2)


    def test_background_prefetch_does_not_ask_on_every_tick(self):
        mapper = self.manager._auto_tool_mapper
        self.printer.print_stats.filename = "a.gcode"
        asked = []
        mapper._metadata_fetcher = asked.append
        with mock.patch.object(self.manager, "is_ace_connected", lambda: True):
            for _ in range(50):         # 100 s
                mapper.on_lifecycle_tick()
                mapper._prefetch.done.wait(2)
                self.reactor.advance(2.0)
        self.assertLessEqual(len(asked), 11)


class ConnectionIssue(Base):
    """7: a warning shown while idle kept the next print from being paused."""
    state = "standby"

    def tick(self):
        status = dict(self.serial.get_connection_status(), recent_reconnects=99, stable=False, connected=False)
        with mock.patch.object(self.serial, "get_connection_status", lambda: status):
            self.manager._health_monitor._check_connection_health(self.reactor.now)

    def test_print_is_paused_after_an_idle_warning(self):
        paused = []
        self.manager._pause_for_connection_issue = paused.append
        self.manager._show_connection_issue_dialog = lambda *a, **k: None
        self.tick()
        self.assertEqual(paused, [])
        self.printer.print_stats.state = "printing"
        self.tick()
        self.tick()
        self.assertEqual(len(paused), 1)


class BrokenInventory(Base):
    """A saved inventory of another shape kept Klipper from starting."""

    def test_replaced_by_an_empty_one(self):
        for broken in ("x", [1, 2, 3, 4], [{}], {"a": 1}):
            with self.subTest(broken=broken), mock.patch.object(self.manager.state, "get", lambda *a: broken):
                self.manager._load_all_inventories()
                self.assertEqual([s["status"] for s in self.ace.inventory], ["empty"] * 4)


class CoordinatedRetraction(Base):
    """N12: "synchronized" was: first the ACE alone, then the extruder."""

    def test_extruder_starts_before_the_ace_call_blocks(self):
        order = []
        run = self.gcode.run_script_from_command
        self.gcode.run_script_from_command = lambda s: order.append(s) or run(s)
        self.ace._retract = lambda *a, **k: order.append("ACE")
        self.ace.wait_ready = lambda *a, **k: None
        self.manager._wait_toolhead_move_finished = lambda: order.append("wait")
        self.manager.execute_coordinated_retraction(55.0, 5.0, 300.0, 1)
        moves = [o for o in order if o in ("ACE", "wait") or o.startswith("G1 E-55")]
        self.assertEqual(moves, ["G1 E-55.0 F300.0", "ACE", "wait"])


class AceAbsent(Base):
    """15: the 120 s grace starts when the ACE was last seen, not when it was plugged in."""
    state = "standby"

    def test_short_usb_drop_after_a_long_connection(self):
        del self.manager.is_ace_absent          # make_manager() replaces it
        open_fake_port(self.serial)
        self.manager._ready_time = self.serial._last_connected_time = self.reactor.now
        self.reactor.advance(3600)
        self.serial.disconnect()
        self.assertFalse(self.manager.is_ace_absent())
        self.reactor.advance(self.manager.ACE_ABSENT_AFTER_S + 1)
        self.assertTrue(self.manager.is_ace_absent())


class StandbyTimerAfterRetry(Base):
    """N22: a successful Retry leaves the print paused with a hot nozzle."""

    def change(self, state, **params):
        self.printer.print_stats.state = state
        self.printer.pause_resume.is_paused = state == "paused"
        self.printer.add_object("gcode_macro PAUSE", type("M", (), {"variables": {"nozzle_timeout_seconds": 600}})())
        self.printer.add_object("delayed_gcode PAUSE_NOZZLE_TIMEOUT", object())
        self.manager.perform_tool_change = lambda *a, **k: "ok"
        self.cmd(commands.cmd_ACE_CHANGE_TOOL_WRAPPER, TOOL=1, **params)
        return "UPDATE_DELAYED_GCODE ID=PAUSE_NOZZLE_TIMEOUT DURATION=600" in self.gcode.scripts

    def test_retry_while_paused(self):
        self.assertTrue(self.change("paused"))
        self.assertTrue(self.change("paused", RAW=1))

    def test_not_for_the_reload_of_resume(self):
        self.assertFalse(self.change("paused", RAW=1, RESUME=1))

    def test_not_while_printing(self):
        self.assertFalse(self.change("printing"))


class RunoutDuringChange(Base):
    """Filament that ends during a tool change or a pause was never noticed: the print went on empty."""

    def setUp(self):
        super().setUp()
        self.mon = self.manager.runout_monitor
        self.manager.state.set("ace_current_index", 1)
        self.manager.state.set("ace_filament_pos", "nozzle")
        self.present = False
        self.manager.get_switch_state = lambda name: self.present
        self.handled = []
        self.mon._handle_runout_detected = self.handled.append

    def run_monitor(self, state="printing", n=6):
        self.printer.print_stats.state = state
        for _ in range(n):
            self.reactor.advance(0.3)
            self.mon._monitor_runout(self.reactor.now)

    def test_after_resume(self):
        self.present = True
        self.run_monitor()
        self.run_monitor("paused")
        self.present = False
        self.run_monitor()
        self.assertEqual(self.handled[:1], [1])

    def test_no_alarm_while_filament_is_there(self):
        self.present = True
        self.run_monitor()
        self.run_monitor("paused")
        self.run_monitor()
        self.assertEqual(self.handled, [])

    def test_no_alarm_while_drawing_with_a_pen(self):
        self.printer.add_object("gcode_macro _OK_PLOT", type("M", (), {"variables": {"active": 1}})())
        self.present = True
        self.run_monitor()
        self.run_monitor("paused")
        self.present = False
        self.run_monitor()
        self.assertEqual(self.handled, [])

    def test_no_alarm_when_nothing_is_loaded(self):
        self.manager.state.set("ace_filament_pos", "bowden")
        self.run_monitor("paused")
        self.run_monitor()
        self.assertEqual(self.handled, [])


class SmartLoadAfterFailedSlot(Base):
    """8: a slot that did not reach the sensor stayed in the shared tube while the next one was fed."""
    state = "standby"

    def load(self, retract_fails=False):
        self.moves = []

        def feed(slot, sensor, length):
            self.moves.append(("feed", slot))
            if slot == 1:
                raise ValueError("sensor not triggered")

        def retract(slot, length, speed, **kw):
            self.moves.append(("retract", slot))
            if retract_fails and slot == 1:
                raise ValueError("no answer")
        self.manager.has_rdm_sensor = lambda: False
        self.manager.get_switch_state = lambda name: bool(self.moves) and self.moves[-1] in (("feed", 0), ("feed", 2), ("feed", 3))
        self.manager.is_filament_path_free = lambda: True
        self.ace._feed_filament_to_verification_sensor, self.ace._retract = feed, retract
        self.ace._stop_feed = lambda slot: None
        self.manager._toolchange_spool.smart_load()

    def test_failed_slot_is_pulled_back_first(self):
        self.load()
        i = self.moves.index(("feed", 1))
        self.assertEqual(self.moves[i:i + 3], [("feed", 1), ("retract", 1), ("feed", 2)])

    def test_stops_when_it_cannot_be_pulled_back(self):
        self.load(retract_fails=True)
        self.assertNotIn(("feed", 2), self.moves)


class FeedAssistStopRefused(Base):
    """16: a refused stop was remembered as done, the next one was not sent any more."""

    def stop(self, response):
        open_fake_port(self.serial)
        self.ace.wait_ready = lambda *a, **k: None
        self.ace._feed_assist_index = 1
        sent = []
        self.ace.send_urgent_request = lambda request, callback: sent.append(request) or callback(response)
        self.ace._disable_feed_assist(1)
        self.ace._disable_feed_assist(1)
        return len(sent)

    def test_refused(self):
        self.assertEqual(self.stop({"code": 1, "msg": "FORBIDDEN"}), 2)

    def test_accepted(self):
        self.assertEqual(self.stop({"code": 0, "msg": "success"}), 1)

    def test_not_connected_is_sent_later_by_the_serial_manager(self):
        self.assertEqual(self.stop(None), 1)


if __name__ == "__main__":
    unittest.main()
