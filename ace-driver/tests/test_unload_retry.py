"""Unloading a known tool from the nozzle (Kobra 3: only the toolhead sensor).

The ACE pulls the filament back by friction, so the length it really moves is
shorter than the length it was told. Printer log of 29 Dec 2026, slot 4: one
170 mm pull at 50 mm/s, the sensor was judged before the extruder had finished
its own 55 mm, no second try -> "Unload failed for T3", three times out of three.

The model below: the extruder decides while its gears hold the filament, the ACE
only wins with ``ace_grip`` (0 = slips completely), and is alone after that.
"""

import unittest

from tests._fakes import make_manager, open_fake_port
import ace.config as ace_config

SENSOR_ABOVE_CUT = 50.0     # cut tip -> toolhead sensor (mm)


class FakeToolhead:
    def __init__(self, path):
        self.path = path

    def get_position(self):
        return [0.0, 0.0, 0.0, 0.0]

    def wait_moves(self):
        self.path.wait_extruder()


class Path:
    """Filament tip position: > 0 still in the toolhead, <= 0 past the sensor."""

    def __init__(self, reactor, ace_grip=0.0, extruder_grip=1.0, tip=SENSOR_ABOVE_CUT):
        self.reactor = reactor
        self.tip = tip
        self.ace_grip, self.extruder_grip = ace_grip, extruder_grip
        self.ext_end = self.ext_speed = 0.0
        self.ace_end = self.ace_speed = 0.0
        self.last = reactor.now
        self.ace_moves, self.ext_moves = [], []
        reactor.on_pause = self.advance_to

    def present(self):
        return self.tip > 0

    def advance_to(self, waketime):
        t = self.last
        while t < waketime - 1e-9:
            step = min(0.05, waketime - t)
            ext = self.ext_speed if t < self.ext_end else 0.0
            ace = self.ace_speed if t < self.ace_end else 0.0
            if self.tip > 0:
                self.tip -= step * max(ext * self.extruder_grip, ace * self.ace_grip)
            else:
                self.tip -= step * ace
            t += step
        self.last = max(self.last, waketime)

    def extrude(self, length, speed, wait_for_move_end=False):
        self.ext_moves.append((length, speed))
        self.ext_speed, self.ext_end = speed, max(self.reactor.now, self.ext_end) + abs(length) / speed
        if wait_for_move_end:
            self.wait_extruder()

    def wait_extruder(self):
        if self.ext_end > self.reactor.now:
            self.reactor.pause(self.ext_end)

    def retract(self, slot, length, speed, on_retract_started=None, on_wait_for_ready=None,
                early_stop_callback=None):
        self.ace_moves.append((slot, length, speed))
        self.ace_speed, self.ace_end = speed, self.reactor.now + length / speed
        end = self.ace_end + 1.0
        while self.reactor.now < end:
            if on_wait_for_ready:
                on_wait_for_ready()
            if early_stop_callback and early_stop_callback():
                self.ace_end = self.reactor.now
                break
            self.reactor.pause(self.reactor.now + 0.2)
        return {"code": 0}


class UnloadBase(unittest.TestCase):
    def build(self, **path):
        self.printer, self.manager = make_manager({
            "parkposition_to_toolhead_length": 115, "retract_speed": 50,
            "toolhead_retraction_speed": 5, "toolhead_retraction_length": 55,
            "toolhead_extrusion_allowed": True}, print_state="printing")
        self.gcode = self.printer.gcode
        self.ace = self.manager.instances[0]
        open_fake_port(self.ace.serial_mgr)
        self.path = Path(self.printer.reactor, **path)
        self.printer.add_object("toolhead", FakeToolhead(self.path))
        self.manager.has_rdm_sensor = lambda: False
        see = lambda name: name == ace_config.SENSOR_TOOLHEAD and self.path.present()
        self.manager.get_switch_state = self.manager.get_instant_switch_state = see
        self.manager.is_filament_path_free = self.manager.is_filament_path_free_instant = lambda: not self.path.present()
        self.manager._extruder_move = self.path.extrude
        self.manager._wait_toolhead_move_finished = self.path.wait_extruder
        self.ace._retract = self.path.retract
        self.ace.wait_ready = lambda *a, **k: None
        self.ace._is_slot_empty = lambda slot: False
        self.ace._feed_assist_index = -1
        self.ace._disable_feed_assist = lambda slot=None: None
        for slot in range(4):
            self.ace.inventory[slot]["status"] = "ready"
        self.manager.state.set("ace_current_index", 3)
        self.manager.state.set("ace_filament_pos", ace_config.FILAMENT_STATE_NOZZLE)

    def unload(self):
        return self.manager.smart_unload(tool_index=3, prepare_toolhead=False, keep_heater=True)


class UnloadRetryTests(UnloadBase):
    def test_ace_slips_and_the_extruder_brings_the_tip_out_late(self):
        """The printer's case: the tip leaves the sensor only at the end of the extruder move."""
        self.build(ace_grip=0.0)
        self.assertTrue(self.unload())
        self.assertEqual(self.manager.state.get("ace_filament_pos"), ace_config.FILAMENT_STATE_BOWDEN)
        self.assertEqual(len(self.path.ext_moves), 1, "the extruder had already done the job")
        self.assertLessEqual(self.path.tip, -100, "the tube must be freed for the next filament")

    def test_filament_that_needs_more_than_one_pull_is_pulled_again(self):
        self.build(ace_grip=0.0, extruder_grip=0.4)     # 55 mm commanded, 22 mm moved
        self.assertTrue(self.unload())
        self.assertGreater(len(self.path.ext_moves), 1)
        self.assertLessEqual(self.path.tip, -100)

    def test_repeated_pulls_run_both_motors_at_the_same_slow_speed(self):
        self.build(ace_grip=0.0, extruder_grip=0.4)
        self.unload()
        slot, length, speed = self.path.ace_moves[1]
        self.assertEqual(slot, 3)
        self.assertLessEqual(speed, 6, "a fast ACE only slips on filament the extruder still holds")
        self.assertEqual({v for _, v in self.path.ext_moves[1:]}, {speed})

    def test_a_pull_ends_when_the_sensor_clears(self):
        """8 mm are left after the first pull: a few seconds, not the whole 20 s."""
        self.build(ace_grip=0.0, tip=63.0)
        self.assertTrue(self.unload())
        self.assertLessEqual(sum(abs(l) for l, _ in self.path.ext_moves[1:]), 20)
        self.assertEqual(len(self.path.ace_moves), 3, "one fast pull, one slow pull, one to free the tube")

    def test_filament_that_comes_out_in_the_third_pull_is_enough(self):
        self.build(ace_grip=0.0, extruder_grip=0.2)     # 11 + 20 + 20 mm, the last 9 in the third pull
        self.path.tip = 60.0
        self.assertTrue(self.unload())
        self.assertEqual(self.manager.state.get("ace_filament_pos"), ace_config.FILAMENT_STATE_BOWDEN)

    def test_stuck_filament_still_fails_after_a_limited_number_of_pulls(self):
        self.build(ace_grip=0.0, extruder_grip=0.0)
        with self.assertRaises(Exception):
            self.unload()
        self.assertEqual(self.manager.state.get("ace_filament_pos"), ace_config.FILAMENT_STATE_NOZZLE)
        slow = self.path.ace_moves[1:]
        self.assertEqual([length / speed for _, length, speed in slow], [20.0, 20.0, 20.0])
        self.assertAlmostEqual(sum(l / v for l, v in self.path.ext_moves[1:]), -60.0, delta=3.0)

    def test_good_unload_needs_no_second_extruder_pull_and_frees_the_tube(self):
        self.build(ace_grip=0.36)       # sensor clears at 83 % of the pull, like slot 3 on the printer
        self.assertTrue(self.unload())
        self.assertEqual(len(self.path.ext_moves), 1)
        self.assertLessEqual(self.path.tip, -100)

    def test_early_clear_does_not_pull_a_second_time(self):
        self.build(ace_grip=1.0)        # sensor clears after 1 s: more than 115 mm of the pull is left
        self.assertTrue(self.unload())
        self.assertEqual(len(self.path.ace_moves), 1)

    def test_empty_slot_ends_the_pulls(self):
        self.build(ace_grip=0.0, extruder_grip=0.0)
        self.ace._is_slot_empty = lambda slot: True
        with self.assertRaises(Exception):
            self.unload()
        self.assertEqual(len(self.path.ext_moves), 1)


class PathClearAfterFailedUnloadTests(UnloadBase):
    """'nozzle' is recorded but the sensor is clear: the tip may sit just above the sensor."""

    def change(self):
        self.loaded = []
        self.printer.add_object("gcode_move", type("M", (), {"reset_last_position": lambda s: None})())
        self.manager.check_and_wait_for_spool_ready = lambda tool, **kw: True
        self.ace._feed_filament_into_toolhead = lambda tool, **kw: self.loaded.append((tool, self.path.tip)) or 60.0
        self.manager.perform_tool_change(3, 2)

    def test_old_filament_is_pulled_out_of_the_tube_before_the_next_one(self):
        self.build(tip=-2.0)
        self.change()
        self.assertEqual(self.loaded[0][0], 2)
        self.assertLessEqual(self.loaded[0][1], -100)
        self.assertEqual({m[0] for m in self.path.ace_moves}, {3})

    def test_empty_slot_is_not_pulled(self):
        self.build(tip=-2.0)
        self.ace.inventory[3]["status"] = "empty"
        self.change()
        self.assertEqual(self.path.ace_moves, [])
        self.assertEqual(self.loaded[0][0], 2)


if __name__ == "__main__":
    unittest.main()
