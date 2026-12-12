"""Print start with filament in the nozzle that the driver does not know about (0.3.9, plan 11 Dec, task P).

State found at a print start: ``ace_current_index == -1`` (nothing recorded) while the nozzle
sensor still sees filament - after a crash, a power loss, a hand feed or a failed unload.

* The new tool is never pushed on top of that filament: the driver cuts/retracts and identifies
  the slot first, even when the stale ``ace_filament_pos`` is not 'bowden'.
* The slot ACE is feeding (feed assist) is tested first when identifying the slot.
* Without a path (RDM) sensor, which the Kobra 3 does not have (printer.ace.rdm_sensor is null), the slot the
  filament came from cannot be proven: the start stops after the unload, nothing is loaded.
* If no slot clears the sensor the print start stops with a message that says what to do.
* Known tool already loaded: nothing is unloaded or purged (the slicer's T0 right after the
  start macro is a no-op).
"""

import unittest

from tests._fakes import FakeGcmd, make_manager, open_fake_port
from tests.test_extrusion_guard import FakeGcodeMove, FakeToolhead
import ace.commands as commands
import ace.config as ace_config
import ace.serial_manager as sm_mod
import tests._fakes as _fakes

sm_mod.termios = _fakes.FakeTermios()


class UnknownFilamentTests(unittest.TestCase):
    def build(self, state="printing"):
        cfg = {
            "toolhead_extrusion_allowed": True,
            "extruder_feeding_length": 45,
            "extruder_feeding_speed": 4,
            "toolhead_full_purge_length": 60,
            "default_color_change_purge_length": 50,
            "default_color_change_purge_speed": 300,
        }
        self.printer, self.manager = make_manager(cfg, print_state=state)
        self.ace = self.manager.instances[0]
        self.gcode = self.printer.gcode
        open_fake_port(self.ace.serial_mgr)
        self.printer.add_object("toolhead", FakeToolhead())
        self.printer.add_object("gcode_move", FakeGcodeMove())
        self.manager.check_and_wait_for_spool_ready = lambda tool, **kw: True
        self.manager.sensors = {}
        self.ace.wait_ready = lambda: None
        for slot in range(4):
            self.ace.inventory[slot]["status"] = "ready"
        self.ace._feed_assist_index = -1
        self.events = []
        self.safe_flags = []
        self.manager._ensure_hot_for_recovery_unload = lambda cur, tgt: self.events.append(("heat", cur, tgt))

        def fake_feed(tool, **kw):
            self.events.append(("load", tool))
            return 60.0
        self.ace._feed_filament_into_toolhead = fake_feed
        # nozzle sensor sees filament until an unload removes it
        self.sensor = True
        self.manager.get_switch_state = lambda name: self.sensor and name == ace_config.SENSOR_TOOLHEAD

    def unload_ok(self):
        def fake_unload(tool_index=-1, prepare_toolhead=True, keep_heater=False, safe_unknown=False):
            self.events.append(("unload", tool_index))
            self.safe_flags.append(safe_unknown)
            self.sensor = False
            return True
        self.manager.smart_unload = fake_unload

    def test_unknown_filament_without_path_sensor_is_pulled_out_and_nothing_is_loaded(self):
        """K3: no RDM/path sensor on the Kobra 3 -> the slot cannot be verified, so the start stops after the unload."""
        self.build()
        self.unload_ok()
        self.manager.has_rdm_sensor = lambda: False
        self.manager.state.set("ace_current_index", -1)
        self.manager.state.set("ace_filament_pos", ace_config.FILAMENT_STATE_NOZZLE)  # stale, not 'bowden'
        with self.assertRaises(Exception) as ctx:
            self.manager.perform_tool_change(-1, 2)
        self.assertIn(("unload", -1), self.events)
        self.assertEqual(self.safe_flags, [True], "without a path sensor the unload must be the nozzle-only one")
        self.assertEqual([e for e in self.events if e[0] == "load"], [], self.events)
        self.assertIn("could not be verified", str(ctx.exception))
        self.assertIn("no path sensor", str(ctx.exception))
        self.assertEqual(self.manager.state.get("ace_current_index"), -1)
        self.assertTrue(any("UNKNOWN FILAMENT" in m for m in self.gcode.info), self.gcode.info)
        self.assertEqual([s for s in self.gcode.scripts if "_ACE_POST_TOOLCHANGE" in s], [])

    def test_unknown_filament_with_a_path_sensor_is_unloaded_then_loaded(self):
        """With a real path sensor the driver can prove the tube is clear: the old flow stays."""
        self.build()
        self.unload_ok()
        self.manager.has_rdm_sensor = lambda: True
        self.manager.state.set("ace_current_index", -1)
        self.manager.state.set("ace_filament_pos", ace_config.FILAMENT_STATE_NOZZLE)
        self.manager.perform_tool_change(-1, 2)
        kinds = [e[0] for e in self.events]
        self.assertLess(kinds.index("unload"), kinds.index("load"), self.events)
        self.assertEqual(self.manager.state.get("ace_current_index"), 2)
        self.assertEqual(self.safe_flags, [False])

    def _real_unload_setup(self, feed_assist_slot):
        """Real smart_unload with a recorder instead of the hardware."""
        self.build()
        self.manager.has_rdm_sensor = lambda: False
        self.ace._feed_assist_index = feed_assist_slot
        self.calls = []
        self.manager.prepare_toolhead_for_filament_retraction = lambda tool_index=-1: self.calls.append("cut") or True
        self.manager._extruder_move = lambda length, speed, wait_for_move_end=False: self.calls.append(("extruder", length))
        self.manager.execute_coordinated_retraction = lambda rl, rs, rsm, tool: self.calls.append(("coordinated", rl, tool))
        self.manager._smart_unload_slot_calls = []
        self.ace._smart_unload_slot = lambda *a, **k: self.calls.append("LONG_REWIND") or True
        self.ace._retract = lambda *a, **k: self.calls.append("ACE_RETRACT")
        self.manager._identify_and_unload_by_cycling = lambda *a, **k: self.calls.append("CYCLING") or True
        self.manager.get_instant_switch_state = lambda name: self.sensor
        # retracting empties the nozzle sensor
        orig_move, orig_coord = self.manager._extruder_move, self.manager.execute_coordinated_retraction
        self.manager._extruder_move = lambda *a, **k: (orig_move(*a, **k), setattr(self, "sensor", False))[0]
        self.manager.execute_coordinated_retraction = lambda *a, **k: (orig_coord(*a, **k), setattr(self, "sensor", False))[0]

    def test_unknown_unload_without_path_sensor_retracts_the_extruder_only(self):
        """K3 (round 2): no slot is cycled and nothing is rewound from the ACE when the slot cannot be proven."""
        self._real_unload_setup(feed_assist_slot=-1)
        ok = self.manager.smart_unload(tool_index=-1, keep_heater=True, safe_unknown=True)
        self.assertTrue(ok)
        self.assertEqual(self.calls, ["cut", ("extruder", -self.manager.toolhead_retraction_length)], self.calls)
        self.assertEqual(self.manager.state.get("ace_filament_pos"), ace_config.FILAMENT_STATE_BOWDEN)

    def test_unknown_unload_without_path_sensor_retracts_only_the_feed_assist_slot_briefly(self):
        self._real_unload_setup(feed_assist_slot=2)
        ok = self.manager.smart_unload(tool_index=-1, keep_heater=True, safe_unknown=True)
        self.assertTrue(ok)
        self.assertEqual(self.calls, ["cut", ("coordinated", self.manager.toolhead_retraction_length, 2)], self.calls)
        self.assertNotIn("LONG_REWIND", self.calls)
        self.assertNotIn("CYCLING", self.calls)

    def test_unknown_unload_stays_false_when_the_nozzle_sensor_does_not_clear(self):
        self._real_unload_setup(feed_assist_slot=-1)
        self.manager._extruder_move = lambda *a, **k: self.calls.append("extruder")   # sensor stays triggered
        self.assertFalse(self.manager.smart_unload(tool_index=-1, keep_heater=True, safe_unknown=True))

    def test_default_unknown_unload_still_cycles_when_not_asked_to_be_safe(self):
        """ACE_SMART_UNLOAD by hand keeps the slot cycling (a path sensor or the user decides)."""
        self._real_unload_setup(feed_assist_slot=-1)
        self.manager.smart_unload(tool_index=-1, keep_heater=True)
        self.assertIn("CYCLING", self.calls)

    def test_nozzle_empty_and_nothing_recorded_loads_directly(self):
        self.build()
        self.sensor = False
        self.unload_ok()
        self.manager.state.set("ace_current_index", -1)
        self.manager.state.set("ace_filament_pos", ace_config.FILAMENT_STATE_BOWDEN)
        self.manager.perform_tool_change(-1, 1)
        self.assertEqual([e for e in self.events if e[0] == "unload"], [])
        self.assertIn(("load", 1), self.events)

    def test_failed_identification_stops_the_start_with_a_clear_message(self):
        self.build()
        self.manager.smart_unload = lambda *a, **k: False
        self.manager.has_rdm_sensor = lambda: False
        self.manager.state.set("ace_current_index", -1)
        self.manager.state.set("ace_filament_pos", ace_config.FILAMENT_STATE_NOZZLE)
        with self.assertRaises(Exception) as ctx:
            self.manager.perform_tool_change(-1, 2)
        self.assertIn("unknown filament", str(ctx.exception))
        self.assertIn("Remove it by hand", str(ctx.exception))
        self.assertEqual([e for e in self.events if e[0] == "load"], [])
        self.assertEqual(self.manager.state.get("ace_current_index"), -1)

    def test_known_tool_already_loaded_is_a_no_op(self):
        self.build()
        self.unload_ok()
        self.ace._feed_assist_index = 2
        self.manager.state.set("ace_current_index", 2)
        self.manager.state.set("ace_filament_pos", ace_config.FILAMENT_STATE_NOZZLE)
        res = self.manager.perform_tool_change(2, 2)
        self.assertIn("already loaded", res)
        self.assertEqual(self.events, [])
        self.assertEqual([s for s in self.gcode.scripts if "_ACE_POST_TOOLCHANGE" in s], [])

    def test_known_tool_different_target_is_unloaded_then_loaded_and_purged(self):
        self.build()
        self.unload_ok()
        self.manager.state.set("ace_current_index", 1)
        self.manager.state.set("ace_filament_pos", ace_config.FILAMENT_STATE_NOZZLE)
        self.manager.perform_tool_change(1, 3)
        kinds = [e[0] for e in self.events]
        self.assertEqual(kinds, ["unload", "load"], self.events)
        self.assertEqual(self.events[0], ("unload", 1))
        self.assertEqual(len([s for s in self.gcode.scripts if "_ACE_POST_TOOLCHANGE" in s]), 1)

    def test_cycling_tests_the_feed_assist_slot_first(self):
        self.build()
        self.ace._feed_assist_index = 2
        tested = []
        self.manager.execute_coordinated_retraction = lambda rl, rs, rsm, tool: tested.append(tool)
        # the sensor clears as soon as slot 2 (T2) has been retracted
        self.manager.get_instant_switch_state = lambda name: 2 not in tested
        self.ace._smart_unload_slot = lambda slot, length=0, **kw: True
        self.manager.is_filament_path_free = lambda: True
        ok = self.manager._cycle_slots_with_sensor_check(
            -1, -1, 55.0, 5.0, 300.0, 115.0,
            sensor_name=ace_config.SENSOR_TOOLHEAD, use_extruder=True)
        self.assertTrue(ok)
        self.assertEqual(tested, [2], "slot 0 and 1 must not be retracted when the feed assist slot is known")

    def test_cycling_without_feed_assist_hint_starts_at_slot_zero(self):
        self.build()
        tested = []
        self.manager.execute_coordinated_retraction = lambda rl, rs, rsm, tool: tested.append(tool)
        self.manager.get_instant_switch_state = lambda name: 3 not in tested
        self.ace._smart_unload_slot = lambda slot, length=0, **kw: True
        self.manager.is_filament_path_free = lambda: True
        ok = self.manager._cycle_slots_with_sensor_check(
            -1, -1, 55.0, 5.0, 300.0, 115.0,
            sensor_name=ace_config.SENSOR_TOOLHEAD, use_extruder=True)
        self.assertTrue(ok)
        self.assertEqual(tested, [0, 1, 2, 3])


if __name__ == "__main__":
    unittest.main()
