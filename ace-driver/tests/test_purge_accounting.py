"""
Regression tests for T3(b): color-change extrusion & purge accounting.

Verifies:
1. Default purge_max_chunk_length is 150 mm (stock Kobra 3 extrude_filament limit).
2. _feed_filament_into_toolhead accounts for distance pushed by
   _feed_to_toolhead_with_extruder_assist so extruder_feeding_length and
   toolhead_full_purge_length do not double-extrude (e.g. K3 45 + 60 -> 45 + 15 = 60 mm).
3. When extruder_feeding_length >= toolhead_full_purge_length, the duplicate
   sensor-to-nozzle move is skipped and the accurate total is returned.
4. Loading extrusion beyond SENSOR_TO_NOZZLE_PATH_MM (50 mm) is deducted from
   the post-toolchange purge length so total extrusion matches stock logic.
5. ACE_SET_PURGE_AMOUNT is one-shot: it resets back to default purge length and
   speed after a toolchange completes, and does not stick to subsequent toolchanges
   or endless spool swaps.
6. ACE_SET_PURGE_AMOUNT is preserved across an unload-only T-1 or a pre-load
   failure so a retried toolchange still honors it.
"""

import unittest

from tests._fakes import (
    FakeGcmd,
    make_manager,
    open_fake_port,
)
from tests.test_extrusion_guard import FakeGcodeMove, FakeToolhead
import ace.commands as commands
import ace.config as ace_config
import ace.serial_manager as sm_mod
import ace.toolchange as tc_mod
import tests._fakes as _fakes

sm_mod.termios = _fakes.FakeTermios()


class PurgeAccountingTests(unittest.TestCase):
    def build(self, overrides=None, state="printing"):
        cfg = {
            "toolhead_extrusion_allowed": True,
            "extruder_feeding_length": 45,
            "extruder_feeding_speed": 4,
            "toolhead_full_purge_length": 60,
            "default_color_change_purge_length": 50,
            "default_color_change_purge_speed": 300,
        }
        if overrides:
            cfg.update(overrides)
        self.printer, self.manager = make_manager(cfg, print_state=state)
        self.ace = self.manager.instances[0]
        self.gcode = self.printer.gcode
        open_fake_port(self.ace.serial_mgr)
        self.toolhead = FakeToolhead()
        self.printer.add_object("toolhead", self.toolhead)
        self.printer.add_object("gcode_move", FakeGcodeMove())

        # Common hardware stubs for clean toolchange execution
        self.manager.check_and_wait_for_spool_ready = lambda tool, **kw: True
        self.manager.sensors = {}
        self.ace.wait_ready = lambda: None

    def _stub_assist_with_real_move(self):
        """Simulate _feed_to_toolhead_with_extruder_assist pushing extruder_feeding_length."""
        def fake_assist(local_slot, load_len, feed_spd, ext_len, ext_spd):
            if self.ace.toolhead_extrusion_allowed and ext_len > 0:
                self.ace._extruder_move(ext_len, ext_spd, wait_for_move_end=True)
                return float(ext_len)
            return 0.0
        self.ace._feed_to_toolhead_with_extruder_assist = fake_assist

    def test_default_purge_max_chunk_length_matches_stock_k3(self):
        _, mgr = make_manager(None)
        self.assertEqual(mgr.purge_max_chunk_length, 150.0)

    def test_k3_loading_does_not_stack_assist_and_full_purge(self):
        """With K3 config (assist=45, full=60), total load move is 60mm, not 105mm."""
        self.build()
        self._stub_assist_with_real_move()

        commands.cmd_ACE_CHANGE_TOOL(self.manager, FakeGcmd(self.gcode, {}), 0)

        # Moves are cumulative positions on FakeToolhead: +45 then +15 -> E=60.0
        self.assertEqual(len(self.toolhead.moves), 2)
        self.assertAlmostEqual(self.toolhead.moves[0][0][3], 45.0)
        self.assertAlmostEqual(self.toolhead.moves[1][0][3], 60.0)

        post_scripts = [s for s in self.gcode.scripts if "_ACE_POST_TOOLCHANGE" in s]
        self.assertEqual(len(post_scripts), 1)
        # 60mm loaded = 50mm path + 10mm excess pre-purge -> 50 - 10 = 40mm remaining;
        # PURGED_AMOUNT passes only the 10mm hanging excess that exited the nozzle.
        self.assertIn("PURGED_AMOUNT=10.0", post_scripts[0])
        self.assertIn("PURGELENGTH=40.0", post_scripts[0])

    def test_assist_ge_full_purge_skips_second_move(self):
        """When assist alone reaches or exceeds toolhead_full_purge_length, skip stage 2."""
        self.build({"extruder_feeding_length": 65, "toolhead_full_purge_length": 60})
        self._stub_assist_with_real_move()

        commands.cmd_ACE_CHANGE_TOOL(self.manager, FakeGcmd(self.gcode, {}), 0)

        self.assertEqual(len(self.toolhead.moves), 1)
        self.assertAlmostEqual(self.toolhead.moves[0][0][3], 65.0)

        post_scripts = [s for s in self.gcode.scripts if "_ACE_POST_TOOLCHANGE" in s]
        self.assertEqual(len(post_scripts), 1)
        # 65 - 50 = 15mm hanging excess -> 50 - 15 = 35mm remaining
        self.assertIn("PURGED_AMOUNT=15.0", post_scripts[0])
        self.assertIn("PURGELENGTH=35.0", post_scripts[0])

    def test_sensor_to_nozzle_path_is_configurable(self):
        """Net purge deduction follows configured physical path length."""
        self.build()
        self.manager.ace_config["sensor_to_nozzle_path_length"] = 40.0
        self._stub_assist_with_real_move()

        commands.cmd_ACE_CHANGE_TOOL(self.manager, FakeGcmd(self.gcode, {}), 0)

        post_scripts = [s for s in self.gcode.scripts if "_ACE_POST_TOOLCHANGE" in s]
        self.assertEqual(len(post_scripts), 1)
        # 60 mm loaded, with only 40 mm inside path, means 20 mm hanging excess already exited.
        self.assertIn("PURGED_AMOUNT=20.0", post_scripts[0])
        self.assertIn("PURGELENGTH=30.0", post_scripts[0])

    def test_preload_within_path_reports_zero_hanging_purged_amount(self):
        """When pre-load stays within sensor-to-nozzle path (<= 50 mm), PURGED_AMOUNT is 0.0."""
        self.build({
            "extruder_feeding_length": 45,
            "toolhead_full_purge_length": 45,
            "default_color_change_purge_length": 0,
        })
        self._stub_assist_with_real_move()

        commands.cmd_ACE_CHANGE_TOOL(self.manager, FakeGcmd(self.gcode, {}), 0)

        post_scripts = [s for s in self.gcode.scripts if "_ACE_POST_TOOLCHANGE" in s]
        self.assertEqual(len(post_scripts), 1)
        self.assertIn("PURGED_AMOUNT=0.0", post_scripts[0])
        self.assertIn("PURGELENGTH=0.0", post_scripts[0])

    def test_large_preload_clamps_net_purge_at_zero_and_reports_purged_amount(self):
        """If pre-load excess exceeds requested purge, net PURGELENGTH clamps at 0.0."""
        self.build({"extruder_feeding_length": 45, "toolhead_full_purge_length": 110})
        self._stub_assist_with_real_move()

        commands.cmd_ACE_CHANGE_TOOL(self.manager, FakeGcmd(self.gcode, {}), 0)

        # Total load = 45 + 65 = 110mm; hanging excess = 60mm >= 50mm -> net purge = 0.0
        self.assertAlmostEqual(self.toolhead.moves[-1][0][3], 110.0)
        post_scripts = [s for s in self.gcode.scripts if "_ACE_POST_TOOLCHANGE" in s]
        self.assertEqual(len(post_scripts), 1)
        self.assertIn("PURGED_AMOUNT=60.0", post_scripts[0])
        self.assertIn("PURGELENGTH=0.0", post_scripts[0])

    def test_set_purge_amount_resets_after_one_toolchange(self):
        """ACE_SET_PURGE_AMOUNT applies only to the next toolchange, never sticks."""
        self.build()
        self._stub_assist_with_real_move()

        # Slicer sets a high purge for a dark-to-light transition
        commands.cmd_ACE_SET_PURGE_AMOUNT(
            FakeGcmd(self.gcode, {"PURGELENGTH": 200, "PURGESPEED": 240})
        )
        self.assertEqual(self.manager.toolchange_purge_length, 200.0)
        self.assertEqual(self.manager.toolchange_purge_speed, 240.0)

        # First toolchange consumes the 200mm setting (minus 10mm pre-load excess = 190mm)
        commands.cmd_ACE_CHANGE_TOOL(self.manager, FakeGcmd(self.gcode, {}), 0)
        post_scripts = [s for s in self.gcode.scripts if "_ACE_POST_TOOLCHANGE" in s]
        self.assertEqual(len(post_scripts), 1)
        self.assertIn("PURGELENGTH=190.0", post_scripts[0])
        self.assertIn("PURGESPEED=240.0", post_scripts[0])

        # Manager must have reset back to configured defaults immediately
        self.assertEqual(self.manager.toolchange_purge_length, 50.0)
        self.assertEqual(self.manager.toolchange_purge_speed, 300.0)

        # Subsequent toolchange uses defaults (50 - 10 = 40mm @ 300), NOT stale 200mm
        self.manager.smart_unload = lambda *a, **k: True
        self.gcode.scripts.clear()
        commands.cmd_ACE_CHANGE_TOOL(self.manager, FakeGcmd(self.gcode, {}), 1)
        post_scripts2 = [s for s in self.gcode.scripts if "_ACE_POST_TOOLCHANGE" in s]
        self.assertEqual(len(post_scripts2), 1)
        self.assertIn("PURGELENGTH=40.0", post_scripts2[0])
        self.assertIn("PURGESPEED=300.0", post_scripts2[0])

    def test_set_purge_amount_preserved_on_unload_only_and_pre_load_failure(self):
        """Unload-only (T-1) or failed spool check does not clear a pending purge amount."""
        self.build()
        self._stub_assist_with_real_move()
        self.manager.smart_unload = lambda *a, **k: True

        commands.cmd_ACE_SET_PURGE_AMOUNT(
            FakeGcmd(self.gcode, {"PURGELENGTH": 150, "PURGESPEED": 250})
        )

        # Unload-only T-1 should not consume the one-shot override
        self.manager.state.set("ace_current_index", 0)
        self.manager.state.set("ace_filament_pos", ace_config.FILAMENT_STATE_NOZZLE)
        self.manager.perform_tool_change(0, -1)
        self.assertEqual(self.manager.toolchange_purge_length, 150.0)
        self.assertEqual(self.manager.toolchange_purge_speed, 250.0)

        # Failed spool-ready check before load should also preserve it for retry
        self.manager.check_and_wait_for_spool_ready = lambda tool, **kw: False
        with self.assertRaises(Exception):
            self.manager.perform_tool_change(-1, 1)
        self.assertEqual(self.manager.toolchange_purge_length, 150.0)
        self.assertEqual(self.manager.toolchange_purge_speed, 250.0)

        # Once retry succeeds, override is consumed and reset
        self.manager.check_and_wait_for_spool_ready = lambda tool, **kw: True
        self.gcode.scripts.clear()
        self.manager.perform_tool_change(-1, 1)
        post_scripts = [s for s in self.gcode.scripts if "_ACE_POST_TOOLCHANGE" in s]
        self.assertEqual(len(post_scripts), 1)
        self.assertIn("PURGELENGTH=140.0", post_scripts[0])
        self.assertIn("PURGESPEED=250.0", post_scripts[0])
        self.assertEqual(self.manager.toolchange_purge_length, 50.0)
        self.assertEqual(self.manager.toolchange_purge_speed, 300.0)

    def test_endless_spool_uses_reset_default_not_stale_override(self):
        """Endless spool after a prior high-purge swap does not multiply stale override by 1.5x."""
        self.build()
        self._stub_assist_with_real_move()

        commands.cmd_ACE_SET_PURGE_AMOUNT(FakeGcmd(self.gcode, {"PURGELENGTH": 200}))
        self.manager.perform_tool_change(-1, 0)
        self.gcode.scripts.clear()

        # Endless spool swap T0 -> T1: 50 * 1.5 = 75, minus 10 excess = 65.0
        self.manager.perform_tool_change(0, 1, is_endless_spool=True)
        post_scripts = [s for s in self.gcode.scripts if "_ACE_POST_TOOLCHANGE" in s]
        self.assertEqual(len(post_scripts), 1)
        self.assertIn("PURGELENGTH=65.0", post_scripts[0])
        self.assertEqual(tc_mod.SENSOR_TO_NOZZLE_PATH_MM, 50.0)

    def test_set_purge_amount_resets_when_tool_already_loaded(self):
        """Early return on already-loaded tool (e.g. slicer T0 after G9111) still clears override."""
        self.build()
        self._stub_assist_with_real_move()
        self.manager.state.set("ace_current_index", 0)
        self.manager.state.set("ace_filament_pos", ace_config.FILAMENT_STATE_NOZZLE)
        self.ace._feed_assist_index = 0
        self.manager.get_switch_state = lambda sensor: sensor == ace_config.SENSOR_TOOLHEAD

        commands.cmd_ACE_SET_PURGE_AMOUNT(
            FakeGcmd(self.gcode, {"PURGELENGTH": 200, "PURGESPEED": 220})
        )
        res = self.manager.perform_tool_change(0, 0)
        self.assertIn("already loaded", res)
        self.assertEqual(self.manager.toolchange_purge_length, 50.0)
        self.assertEqual(self.manager.toolchange_purge_speed, 300.0)

        # Follow-up endless spool must use default (50*1.5 - 10 = 65), not stale 200*1.5
        self.gcode.scripts.clear()
        self.manager.perform_tool_change(0, 1, is_endless_spool=True)
        post_scripts = [s for s in self.gcode.scripts if "_ACE_POST_TOOLCHANGE" in s]
        self.assertEqual(len(post_scripts), 1)
        self.assertIn("PURGELENGTH=65.0", post_scripts[0])

    def test_set_purge_amount_resets_on_state_corrected_early_return(self):
        """Early return on state-corrected reselection also clears one-shot purge override."""
        self.build()
        self.manager.state.set("ace_current_index", 0)
        self.manager.state.set("ace_filament_pos", ace_config.FILAMENT_STATE_TOOLHEAD)
        self.manager.get_switch_state = lambda sensor: sensor == ace_config.SENSOR_TOOLHEAD

        commands.cmd_ACE_SET_PURGE_AMOUNT(
            FakeGcmd(self.gcode, {"PURGELENGTH": 180, "PURGESPEED": 210})
        )
        res = self.manager.perform_tool_change(0, 0)
        self.assertIn("state corrected", res)
        self.assertEqual(self.manager.toolchange_purge_length, 50.0)
        self.assertEqual(self.manager.toolchange_purge_speed, 300.0)


if __name__ == "__main__":
    unittest.main()
