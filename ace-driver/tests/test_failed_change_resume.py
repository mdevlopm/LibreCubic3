"""What Resume does after a tool change that failed in the middle of a print, and the endless spool lock."""

import unittest
from unittest import mock

from tests._fakes import make_manager, open_fake_port, FakeGcmd
import ace.commands as commands


class Base(unittest.TestCase):
    def setUp(self):
        self.printer, self.manager = make_manager(print_state="printing")
        self.gcode = self.printer.gcode
        open_fake_port(self.manager.instances[0].serial_mgr)
        self.manager.state.set("ace_current_index", 0)
        self.manager.state.set("ace_filament_pos", "nozzle")
        self.fail = "Unload failed for T0"
        self.calls = []

        def change(cur, tgt, **kw):
            self.calls.append((cur, tgt))
            self.manager._toolchange_load_started = False
            if self.fail:
                raise RuntimeError(self.fail)
            self.manager.state.set("ace_current_index", tgt)
            return "ok"
        self.manager.perform_tool_change = change

    def tool(self, tool, **params):
        return commands.safe_gcode_command(commands.cmd_ACE_CHANGE_TOOL_WRAPPER)(
            FakeGcmd(self.gcode, dict(params, TOOL=tool)))

    def paused(self):
        self.printer.print_stats.state = "paused"


class ResumeTests(Base):
    def test_failed_reload_stops_the_resume_macro(self):
        """ACE_CHANGE_TOOL is registered through safe_gcode_command: that must not swallow the abort."""
        self.paused()
        with self.assertRaises(Exception) as ctx:
            self.tool(0, RAW=1, RESUME=1)
        self.assertTrue(getattr(ctx.exception, "ace_resume_abort", False))

    def test_a_failure_while_printing_pauses_and_does_not_raise(self):
        self.tool(1)
        self.assertIn("PAUSE", self.gcode.scripts)

    def test_resume_changes_to_the_tool_the_print_waits_for(self):
        self.tool(1)                             # print wants T1, T0 could not be pulled out
        self.paused()
        self.fail = None
        self.tool(0, RAW=1, RESUME=1)            # the RESUME macro only knows the tool in the path
        self.assertEqual(self.calls[-1], (0, 1))

    def test_resume_stays_with_a_tool_the_user_loaded_by_hand(self):
        self.tool(1)
        self.paused()
        self.fail = None
        self.tool(2)
        self.tool(2, RAW=1, RESUME=1)
        self.assertEqual(self.calls[-1], (2, 2))

    def test_retry_then_resume_changes_nothing_more(self):
        self.tool(1)
        self.paused()
        self.fail = None
        self.tool(1)
        self.tool(1, RAW=1, RESUME=1)
        self.assertEqual(self.calls[-1], (1, 1))

    def test_the_wait_does_not_reach_the_next_print(self):
        self.tool(1)
        mon = self.manager.runout_monitor
        for state in ("paused", "cancelled", "printing"):
            self.printer.print_stats.state = state
            self.printer.reactor.run_callbacks()
            mon._monitor_runout(self.printer.reactor.now)
        self.paused()
        self.fail = None
        self.tool(0, RAW=1, RESUME=1)
        self.assertEqual(self.calls[-1], (0, 0))


class PausePositionTests(Base):
    """RESUME must go back to where THIS change failed, not to the position of an earlier failure."""

    def setUp(self):
        super().setUp()
        self.move = type("GcodeMove", (), {"reset_last_position": lambda s: None})()
        self.move.saved_states = {}
        self.printer.add_object("gcode_move", self.move)

    def change_fails(self, z, started):
        self.move.saved_states["purge_state"] = {"last_position": [120., 150., z, 0.], "base_position": [0.] * 4}
        self.move.saved_states["PAUSE_STATE"] = {"last_position": [271., 240., z + 2, 0.]}
        self.manager.perform_tool_change = lambda *a, **k: self.started(started)

    def started(self, done):
        self.manager._pre_toolchange_done = done
        raise RuntimeError("failed")

    def z(self):
        return self.move.saved_states["PAUSE_STATE"]["last_position"][2]

    def test_position_of_the_failed_change(self):
        self.change_fails(5., started=True)
        self.tool(1)
        self.assertEqual(self.z(), 5.)

    def test_not_the_position_of_an_earlier_retry(self):
        self.paused()
        self.change_fails(5., started=True)
        with self.assertRaises(Exception):
            self.tool(1)                        # Retry fails while paused
        self.printer.print_stats.state = "printing"
        self.change_fails(30., started=False)   # later in the print: fails before the head has moved
        self.tool(1)
        self.assertEqual(self.z(), 32.)


class EndlessSpoolLockTests(Base):
    def setUp(self):
        super().setUp()
        self.fail = None
        for i, slot in enumerate(self.manager.instances[0].inventory):
            slot.update(status="empty" if i == 0 else "ready", material="PLA", color=[1, 1, 1], temp=200)
        self.manager.state.set("ace_endless_spool_enabled", True)
        self.locked = []
        change = self.manager.perform_tool_change

        def watch(*a, **k):
            self.locked.append(self.gcode.mutex.locked)
            return change(*a, **k)
        self.manager.perform_tool_change = watch

    def runout(self):
        self.manager.runout_monitor._execute_runout_detected(0)

    def test_swap_and_resume_run_under_the_gcode_lock(self):
        self.runout()
        self.assertEqual(self.locked, [True])
        self.assertIn(("run_script_from_command", "RESUME PURGE=0"), self.gcode.script_log)
        self.assertFalse(self.gcode.mutex.locked)

    def test_lock_is_released_when_the_swap_fails(self):
        self.fail = "jam"
        self.runout()
        self.assertFalse(self.gcode.mutex.locked)
        self.assertNotIn("RESUME PURGE=0", self.gcode.scripts)

    def test_no_swap_when_the_pause_did_not_work(self):
        with mock.patch.object(self.printer.pause_resume, "get_status", lambda t: {"is_paused": False}):
            self.runout()
        self.assertEqual(self.locked, [])

    def test_no_swap_when_the_user_resumed_or_cancelled_before_it(self):
        self.printer.print_stats.state = "cancelled"
        self.runout()
        self.assertEqual(self.locked, [])


if __name__ == "__main__":
    unittest.main()
