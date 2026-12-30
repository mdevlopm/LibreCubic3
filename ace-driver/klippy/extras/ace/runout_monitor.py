"""
Runout and tangle monitoring module for ACE Pro filament management system.

This module handles filament runout detection during printing, coordinating
with the endless spool system for automatic material swapping when runout
is detected.

Optional tangle detection (``tangle_detection: True`` in ``[ace]``):
    While printing with feed-assist active, compares extruder stepper
    movement against RDM encoder pulses.  If the extruder extrudes more
    than ``tangle_detection_length`` (default 15 mm, configurable in
    ``[ace]``) without any encoder activity, and both RDM and nozzle
    sensors still show filament present, a spool tangle is declared —
    the filament is stuck between the spool and RDM while the extruder
    consumes the RDM-to-nozzle buffer.
"""

import logging
from .reporting import emit_error
from .klipper_utils import pause_print_from_event

from .config import (
    SENSOR_TOOLHEAD,
    SENSOR_RDM,
    get_instance_from_tool,
    get_local_slot,
    ACE_INSTANCES,
)


class RunoutMonitor:
    """
    Monitors filament sensors during printing and handles runout detection.

    Responsibilities:
    - Track sensor state changes during print
    - Detect filament runout (sensor present → absent transition)
    - Detect spool tangle (extruder moves but encoder is stalled)
    - Coordinate with endless spool for automatic material swapping
    - Show user prompts when manual intervention needed
    - Manage runout handling state machine

    The monitor runs as a periodic callback registered with the Klipper reactor,
    checking sensor states and print status to detect runout events.
    """

    # Default detection length for tangle checking (mm).
    DEFAULT_TANGLE_DETECTION_LENGTH = 15.0

    # How often the tangle check runs (seconds).  250 ms matches the
    # Klipper filament_motion_sensor cadence.
    TANGLE_CHECK_INTERVAL = 0.250

    def __init__(self, printer, gcode, reactor, endless_spool, manager,
                 runout_debounce_count=1, tangle_detection=False,
                 tangle_detection_length=None):
        """
        Initialize runout monitor.

        Args:
            printer: Klipper printer object for accessing printer state
            gcode: Klipper gcode object for sending commands and responses
            reactor: Klipper reactor for timer management
            endless_spool: EndlessSpool instance for automatic swapping
            manager: AceManager instance (for sensor queries and state)
            runout_debounce_count: Number of consecutive sensor-absent readings
                required before confirming a runout event. At the default 50ms
                poll interval, 3 readings ≈ 150ms debounce window. Set to 1
                for immediate (no debounce) behaviour (default).
            tangle_detection: When True, monitor encoder vs extruder
                movement to detect spool tangles while printing.
            tangle_detection_length: Distance in mm the extruder must
                move without encoder activity before a tangle is declared.
                Defaults to DEFAULT_TANGLE_DETECTION_LENGTH (15.0 mm).
        """
        self.printer = printer
        self.gcode = gcode
        self.reactor = reactor
        self.endless_spool = endless_spool
        self.manager = manager  # Reference back to manager for sensor queries

        # Debounce configuration
        self.runout_debounce_count = max(1, int(runout_debounce_count))
        self._runout_false_count = 0

        # State tracking
        self.prev_toolhead_sensor_state = None
        self.last_printing_active = False
        self.last_print_state = "idle"
        self._print_stop_cleanup_pending = False
        self.monitor_debug_counter = 0
        self._last_debug_log_time = None

        # Control flags
        self.runout_detection_active = False
        self.runout_handling_in_progress = False

        # Timer handle
        self._monitoring_timer = None

        # --- Tangle detection state ---
        self.tangle_detection_enabled = bool(tangle_detection)
        self.tangle_detection_length = float(
            tangle_detection_length if tangle_detection_length is not None
            else self.DEFAULT_TANGLE_DETECTION_LENGTH
        )
        # Extruder position beyond which a tangle is declared
        self._tangle_runout_pos = None
        # Encoder pulse snapshot at the time the window was set
        self._tangle_encoder_snapshot = None
        # Klipper objects resolved at first use
        self._extruder = None
        self._estimated_print_time = None

    def start_monitoring(self):
        """Start runout detection monitor loop."""
        self.gcode.respond_info("ACE: Starting runout detection monitor")
        self.set_detection_active(True)
        self._monitoring_timer = self.reactor.register_timer(
            self._monitor_runout,
            self.reactor.NOW
        )

    def stop_monitoring(self):
        """Stop runout monitoring."""
        self.gcode.respond_info("ACE: Stopping runout detection monitor")
        self.set_detection_active(False)
        if self._monitoring_timer:
            try:
                self.reactor.unregister_timer(self._monitoring_timer)
            except Exception:
                pass
            self._monitoring_timer = None

    def set_detection_active(self, active):
        """
        Enable/disable runout detection with tracing.

        Args:
            active: True to enable detection, False to disable

        Returns:
            bool: The new active state
        """
        old_state = self.runout_detection_active
        self.runout_detection_active = active

        if old_state != active:
            state_str = 'ENABLED' if active else 'DISABLED'
            self.gcode.respond_info(
                f"ACE: Runout detection {state_str} "
                f"(was: {old_state}, now: {active}, "
                f"toolchange_in_progress={self.manager.toolchange_in_progress})"
            )

        return active

    def _monitor_runout(self, eventtime):
        """
        Monitor filament runout during printing.

        This is the main monitoring loop that runs periodically via reactor timer.
        It tracks print state, sensor states, and detects runout events.

        Args:
            eventtime: Current event time from reactor

        Returns:
            float: Next callback time (eventtime + interval)
        """
        # No ACE plugged in: the standard runout sensor handles the external spool
        is_absent = getattr(self.manager, "is_ace_absent", None)
        if callable(is_absent) and is_absent():
            return eventtime + 1.0

        # Get current state
        print_stats = self.printer.lookup_object("print_stats", None)
        is_printing = False
        raw_print_state = ""
        if print_stats:
            try:
                stats = print_stats.get_status(eventtime)
                raw_print_state = (stats.get("state") or "").lower()
                is_printing = raw_print_state == "printing"
            except Exception:
                is_printing = False
                raw_print_state = ""

        current_tool = self.manager.state.get("ace_current_index", -1)
        current_sensor_state = self.manager.get_switch_state(SENSOR_TOOLHEAD)

        # Track state changes for logging
        old_printing_active = self.last_printing_active
        old_print_state = self.last_print_state
        self.last_printing_active = is_printing
        self.last_print_state = raw_print_state

        if old_print_state != raw_print_state:
            self.gcode.respond_info(f"ACE: Print state changed: {old_print_state} → {raw_print_state}")
            if raw_print_state not in ("printing", "paused"):
                self.manager._awaited_tool = -1

        # Detect print start and force initialize
        print_just_started = (
            is_printing and
            not old_printing_active and
            raw_print_state == "printing" and
            current_tool >= 0
        )

        if print_just_started:
            self.gcode.respond_info("ACE: Print started - initializing runout detection")

            # Force initialize baseline. A print that goes on after a pause with a loaded tool needs
            # filament: an empty sensor is a runout there (a new print loads its filament first)
            # - except a drawing with a pen, which runs without filament.
            plot = self.printer.lookup_object("gcode_macro _OK_PLOT", None)
            resumed = (old_print_state == "paused" and self.manager.state.get("ace_filament_pos") == "nozzle"
                       and not int(getattr(plot, "variables", {}).get("active", 0) or 0))
            self.prev_toolhead_sensor_state = current_sensor_state or resumed

            # Enable detection immediately if sensor shows filament
            if current_sensor_state:
                self.set_detection_active(True)
                self.gcode.respond_info(
                    f"ACE: Runout detection ENABLED at print start "
                    f"(sensor: True, tool: T{current_tool})"
                )
            else:
                self.gcode.respond_info(
                    f"ACE: Runout detection WAITING at print start "
                    f"(sensor: False, tool: T{current_tool})"
                )

            # Sync macro state
            try:
                self.gcode.run_script_from_command(
                    f"SET_GCODE_VARIABLE MACRO=_ACE_STATE VARIABLE=active VALUE={current_tool}"
                )
            except Exception as e:
                self.gcode.respond_info(f"ACE: Could not sync macro state: {e}")

            return eventtime + 0.05

        # DEBUG LOGGING every ~15 minutes (eventtime-based so adaptive poll rates work)
        self.monitor_debug_counter += 1
        if self._last_debug_log_time is None:
            self._last_debug_log_time = eventtime
        if eventtime - self._last_debug_log_time >= 900.0:
            self._last_debug_log_time = eventtime
            self.monitor_debug_counter = 0
            self.gcode.respond_info(
                f"ACE: Monitor - Tool: T{current_tool}, "
                f"Printing: {is_printing} ({raw_print_state}), "
                f"Prev sensor: {self.prev_toolhead_sensor_state}, "
                f"Current sensor: {current_sensor_state}, "
                f"Detection active: {self.runout_detection_active}, "
                f"Toolchange: {self.manager.toolchange_in_progress}, "
                f"Runout handling: {self.runout_handling_in_progress}, "
                f"Debounce: {self._runout_false_count}/{self.runout_debounce_count}"
            )

            # For debugging: Auto-recovery check
            # WARN if detection should be active but isn't
            if (is_printing and
                    current_sensor_state and
                    not self.runout_detection_active and
                    current_tool >= 0 and
                    not self.manager.toolchange_in_progress and
                    not self.runout_handling_in_progress):

                self.gcode.respond_info(
                    "ACE: Autorecovery: ⚠ WARNING - Runout detection should be active but is disabled! "
                    "Attempting to enable..."
                )

                # Try to recover
                self.prev_toolhead_sensor_state = current_sensor_state
                self.set_detection_active(True)

                self.gcode.respond_info(
                    f"ACE: Autorecovery: Auto-recovery attempted - detection re-enabled "
                    f"(sensor: {current_sensor_state}, tool: T{current_tool})"
                )

        # PRINT STOPPED - clean up state. This must run BEFORE the early exit
        # below: _ACE_HANDLE_PRINT_END switches detection off and the unloaded
        # tool is -1, so the cleanup used to be skipped for good (and
        # last_printing_active had already been overwritten above). If a
        # toolchange is still running it is only deferred.
        # (printing -> paused -> cancelled is a stop as well, so look at the
        # previous *state*, not only at the previous "printing" flag)
        print_just_stopped = (
            (old_printing_active or old_print_state in ("printing", "paused"))
            and raw_print_state not in ("printing", "paused")
        )
        if print_just_stopped:
            self._print_stop_cleanup_pending = True
        if is_printing:
            self._print_stop_cleanup_pending = False
        if self._print_stop_cleanup_pending and not self.manager.toolchange_in_progress:
            self._print_stop_cleanup_pending = False
            self.gcode.respond_info("ACE: Print stopped/cancelled - resetting monitor baseline")
            self.prev_toolhead_sensor_state = None
            self._runout_false_count = 0
            self._tangle_runout_pos = None
            self.runout_handling_in_progress = False

            if not self.runout_detection_active:
                self.gcode.respond_info("ACE: Restoring runout monitoring after print stop")
                self.set_detection_active(True)

            try:
                self.gcode.run_script_from_command(
                    "SET_GCODE_VARIABLE MACRO=_ACE_STATE VARIABLE=active VALUE=-1"
                )
            except Exception as e:
                self.gcode.respond_info(f"ACE: Could not sync macro state on print stop: {e}")

            return eventtime + (0.25 if (is_printing or raw_print_state == "paused") else 0.5)

        # Early exit if detection disabled or toolchange in progress
        if not self.runout_detection_active or self.manager.toolchange_in_progress:
            self._tangle_runout_pos = None
            return eventtime + (0.25 if (is_printing or raw_print_state == "paused") else 0.5)

        try:
            if current_tool < 0:
                # No active tool - nothing to monitor
                self.prev_toolhead_sensor_state = None
                self._runout_false_count = 0
                return eventtime + (0.25 if is_printing else 0.5)

            # PAUSED or NOT PRINTING - sleep/relax monitoring
            if raw_print_state == "paused" or not is_printing:
                self.prev_toolhead_sensor_state = None
                self._runout_false_count = 0
                self._tangle_runout_pos = None
                return eventtime + (0.25 if raw_print_state == "paused" else 0.5)

            # Enhanced baseline initialization
            if self.prev_toolhead_sensor_state is None:
                filament_pos = self.manager.state.get("ace_filament_pos", "bowden")
                self.prev_toolhead_sensor_state = current_sensor_state
                self._runout_false_count = 0

                self.gcode.respond_info(
                    f"ACE: Monitoring baseline established. "
                    f"Sensor: {'present' if current_sensor_state else 'absent'}, "
                    f"Tool: T{current_tool}, State: {filament_pos}"
                )

                # If sensor has filament and we're printing, enable detection immediately
                if current_sensor_state and is_printing and current_tool >= 0:
                    if not self.runout_detection_active:
                        self.set_detection_active(True)
                        self.gcode.respond_info("ACE: Runout detection enabled (baseline init)")

                # Sync macro state
                try:
                    self.gcode.run_script_from_command(
                        f"SET_GCODE_VARIABLE MACRO=_ACE_STATE VARIABLE=active VALUE={current_tool}"
                    )
                except Exception as e:
                    self.gcode.respond_info(f"ACE: Could not sync macro state: {e}")

                return eventtime + 0.05

            # ===== RUNOUT DETECTION - detect present → absent transition =====
            if self.prev_toolhead_sensor_state is True and current_sensor_state is False:
                # Sensor went absent - increment debounce counter
                self._runout_false_count += 1

                if self._runout_false_count < self.runout_debounce_count:
                    # Not yet confirmed - keep prev as True, poll again quickly
                    return eventtime + 0.05

                # Debounce threshold reached - confirmed runout
                self._runout_false_count = 0

                if self.runout_handling_in_progress:
                    self.gcode.respond_info("ACE: Runout detection suppressed (already handling runout)")
                    self.prev_toolhead_sensor_state = current_sensor_state
                    return eventtime + 0.2

                self.gcode.respond_info(
                    f"ACE: Runout detected on T{current_tool} "
                    f"(sensor: present → absent, confirmed after "
                    f"{self.runout_debounce_count} readings)"
                )

                self._handle_runout_detected(current_tool)

                # The handler may have swapped spools (blocking); the state
                # captured before it is stale - re-read the sensor.
                self.prev_toolhead_sensor_state = self.manager.get_switch_state(SENSOR_TOOLHEAD)
                return eventtime + 0.2

            # Sensor is present (or was already absent) - reset debounce counter
            if self._runout_false_count > 0:
                self._runout_false_count = 0

            # ===== TANGLE DETECTION (optional) =====
            if self.tangle_detection_enabled and not self.runout_handling_in_progress:
                self._check_tangle(eventtime, current_tool)

            # Update previous state for next cycle
            self.prev_toolhead_sensor_state = current_sensor_state
            return eventtime + self.TANGLE_CHECK_INTERVAL

        except self.printer.command_error as e:
            # Klipper printer error
            error_msg = str(e)
            if "shutdown" in error_msg.lower() or "lost communication" in error_msg.lower():
                self.gcode.respond_info("ACE: Monitor stopped due to printer shutdown/MCU disconnect")
                self.set_detection_active(False)
                self.runout_handling_in_progress = False
                return self.reactor.NEVER
            else:
                self.gcode.respond_info(f"ACE: Monitor command error: {e}")
                return eventtime + 1.0

        except Exception as e:
            self.gcode.respond_info(f"ACE: Monitor error: {e}")
            return eventtime + 1.0

    # ========== Tangle Detection ==========

    def _resolve_extruder(self):
        """Lazily look up the Klipper extruder and estimated_print_time.

        Called once on the first tangle check.  Returns True on success.
        """
        if self._extruder is not None:
            return True
        try:
            self._extruder = self.printer.lookup_object("extruder")
            mcu = self.printer.lookup_object("mcu")
            self._estimated_print_time = mcu.estimated_print_time
            return True
        except Exception as e:
            logging.warning("ACE: Tangle detection: cannot resolve extruder: %s", e)
            return False

    def _get_extruder_pos(self, eventtime):
        """Return extruder stepper position in mm at *eventtime*."""
        print_time = self._estimated_print_time(eventtime)
        return self._extruder.find_past_position(print_time)

    def _reset_tangle_window(self, eventtime):
        """Reset the tangle detection window.

        Snapshots the current extruder position and encoder pulse count
        so the next check starts fresh.
        """
        if not self._resolve_extruder():
            self._tangle_runout_pos = None
            return
        encoder_pulse = self.manager.get_rdm_encoder_pulse()
        if encoder_pulse is None:
            self._tangle_runout_pos = None
            return
        extruder_pos = self._get_extruder_pos(eventtime)
        self._tangle_runout_pos = extruder_pos + self.tangle_detection_length
        self._tangle_encoder_snapshot = encoder_pulse

    def _check_tangle(self, eventtime, current_tool):
        """Check for spool tangle condition.

        Tangle is declared when ALL of the following are true:
            1. Print state is "printing" (already guaranteed by caller)
            2. ACE feed-assist is active
            3. RDM detect pin shows filament present
            4. Nozzle sensor shows filament present
            5. Extruder moved >= TANGLE_DETECTION_LENGTH since last reset
            6. RDM encoder pulse count has NOT changed since last reset

        When any condition fails, the detection window is reset so we
        never accumulate stale state.

        Args:
            eventtime: Current reactor eventtime.
            current_tool: Global tool index being printed.
        """
        # Condition 2: feed-assist must be active
        if not self.manager.is_feed_assist_active():
            self._tangle_runout_pos = None
            return

        # Condition 3: RDM sensor shows filament present
        if not self.manager.get_switch_state(SENSOR_RDM):
            self._tangle_runout_pos = None
            return

        # Condition 4: Nozzle sensor shows filament present
        if not self.manager.get_switch_state(SENSOR_TOOLHEAD):
            self._tangle_runout_pos = None
            return

        # Get current encoder pulse count from RDM tracker
        current_encoder = self.manager.get_rdm_encoder_pulse()
        if current_encoder is None:
            # RDM is not a filament_tracker — cannot do tangle detection
            return

        # Initialize window if not set
        if self._tangle_runout_pos is None:
            self._reset_tangle_window(eventtime)
            return

        # Condition 6: If encoder has moved, filament is flowing — reset window
        if current_encoder != self._tangle_encoder_snapshot:
            self._reset_tangle_window(eventtime)
            return

        # Condition 5: Check extruder position
        if not self._resolve_extruder():
            return
        extruder_pos = self._get_extruder_pos(eventtime)
        if extruder_pos < self._tangle_runout_pos:
            # Extruder hasn't moved far enough yet — no tangle
            return

        # ===== ALL 6 CONDITIONS MET — TANGLE DETECTED =====
        logging.warning(
            "ACE: TANGLE DETECTED on T%d — extruder at %.1f mm "
            "(window was %.1f mm), encoder stuck at %d pulses",
            current_tool, extruder_pos,
            self._tangle_runout_pos - self.tangle_detection_length,
            current_encoder,
        )
        self._handle_tangle_detected(current_tool)

    def _run_gcode(self, script):
        """Run a G-code script taking gcode.mutex when invoked from a reactor callback."""
        runner = getattr(self.gcode, "run_script", None) or self.gcode.run_script_from_command
        runner(script)

    def _handle_tangle_detected(self, tool_index):
        """Schedule tangle handling outside the reactor timer callback."""
        self.runout_handling_in_progress = True
        self._tangle_runout_pos = None
        self.reactor.register_callback(
            lambda _eventtime, t=tool_index: self._execute_tangle_detected(t)
        )

    def _execute_tangle_detected(self, tool_index):
        """Handle a confirmed spool tangle in a reactor callback greenlet.

        Pauses the print and shows a Mainsail prompt informing the user
        that a tangle was detected.  Resets the tangle window so that
        after the user resolves the tangle and resumes, detection starts
        fresh.

        Args:
            tool_index: Global tool index where the tangle was detected.
        """
        try:
            self.gcode.respond_info(
                f"ACE: Spool tangle detected on T{tool_index}! "
                f"Filament stuck between spool and RDM. Pausing print."
            )
            self._pause_for_runout()

            # Build prompt
            self._run_gcode(
                'RESPOND TYPE=command MSG="action:prompt_begin Spool Tangle Detected"'
            )
            self._run_gcode(
                f'RESPOND TYPE=command MSG="action:prompt_text '
                f'Spool tangle detected on T{tool_index}! '
                f'The extruder is consuming the tube buffer but no filament '
                f'is passing through the RDM encoder. '
                f'Check the spool for tangles, then resume."'
            )
            self._run_gcode(
                'RESPOND TYPE=command MSG="action:prompt_footer_button '
                'Resume|RESUME|primary"'
            )
            self._run_gcode(
                'RESPOND TYPE=command MSG="action:prompt_footer_button '
                'Cancel Print|CANCEL_PRINT|error"'
            )
            self._run_gcode(
                'RESPOND TYPE=command MSG="action:prompt_show"'
            )
        except Exception as e:
            emit_error(self.gcode, f"ACE: Tangle handling error: {e}")
        finally:
            self.runout_handling_in_progress = False

    def _show_runout_prompt(self, tool_index, instance_num, local_slot, material, color):
        """
        Show simple Mainsail prompt for runout with CANCEL/RESUME buttons.

        Args:
            tool_index: Global tool index (e.g., 0-7)
            instance_num: ACE instance number
            local_slot: Local slot number on instance
            material: Material type (e.g., "PLA")
            color: RGB color array [r, g, b]
        """
        self._run_gcode(
            'RESPOND TYPE=command MSG="action:prompt_begin Filament Runout"'
        )

        color_str = f"RGB({color[0]},{color[1]},{color[2]})"
        prompt_text = (
            f"Filament runout detected on Tool T{tool_index}! "
            f"Please refill ACE {instance_num} Slot {local_slot} with {material} filament "
            f"(Color: {color_str})."
        )

        self._run_gcode(
            f'RESPOND TYPE=command MSG="action:prompt_text {prompt_text}"'
        )

        self._run_gcode(
            f'RESPOND TYPE=command MSG="action:prompt_button Retry T{tool_index}|ACE_CHANGE_TOOL TOOL={tool_index} RAW=1|primary"'
        )

        if getattr(self.manager, "toolhead_extrusion_allowed", False):
            self._run_gcode(
                'RESPOND TYPE=command MSG="action:prompt_button Extrude 100mm|'
                '_EXTRUDE LENGTH=100 SPEED=300|secondary"'
            )

        self._run_gcode(
            'RESPOND TYPE=command MSG="action:prompt_button Retract 100mm|'
            '_RETRACT LENGTH=100 SPEED=300|secondary"'
        )

        self._run_gcode(
            'RESPOND TYPE=command MSG="action:prompt_footer_button Resume|RESUME|primary"'
        )

        self._run_gcode(
            'RESPOND TYPE=command MSG="action:prompt_footer_button Cancel Print|CANCEL_PRINT|error"'
        )

        self._run_gcode(
            'RESPOND TYPE=command MSG="action:prompt_show"'
        )

    def _handle_runout_detected(self, tool_index):
        """Schedule runout handling outside the reactor timer callback."""
        self.gcode.respond_info(f"ACE: Runout detected on T{tool_index}")
        self.runout_handling_in_progress = True
        self.prev_toolhead_sensor_state = None
        self._runout_false_count = 0
        self.reactor.register_callback(
            lambda _eventtime, t=tool_index: self._execute_runout_detected(t)
        )

    def _execute_runout_detected(self, tool_index):
        """
        Handle filament runout detection in a reactor callback greenlet.

        Flow:
        1. Pause the print immediately
        2. Show interactive prompt with CANCEL/RESUME options
        3. Check if endless spool is enabled
        4. If enabled: try to find exact material/color match in other slots
        5. If match found: close prompt, perform automatic tool swap and resume
        6. If no match or endless spool disabled: stay paused (user must refill)

        Resets sensor tracking to prevent repeated triggers.

        Args:
            tool_index: Tool index where runout was detected
        """
        try:
            # Step 1: PAUSE immediately
            self._pause_for_runout()

            # Get runout details for prompt
            instance_num = get_instance_from_tool(tool_index)
            material = "unknown"
            color = [0, 0, 0]
            local_slot = -1

            if instance_num >= 0:
                local_slot = get_local_slot(tool_index, instance_num)
                ace_inst = ACE_INSTANCES.get(instance_num)
                if ace_inst and 0 <= local_slot < len(ace_inst.inventory):
                    inv = ace_inst.inventory[local_slot]
                    material = inv.get("material", "unknown")
                    color = inv.get("color", [0, 0, 0])
                    self.gcode.respond_info(
                        f"ACE: Runout on T{tool_index}: {material} "
                        f"RGB({color[0]},{color[1]},{color[2]})"
                    )

            # Step 3: Show simple interactive prompt
            self._show_runout_prompt(tool_index, instance_num, local_slot, material, color)

            # Step 4: Check if endless spool is enabled
            endless_spool_enabled = self.manager.state.get("ace_endless_spool_enabled", False)

            if not endless_spool_enabled:
                self.gcode.respond_info(
                    "ACE: Endless spool disabled. Staying paused. "
                    "Refill spool and resume manually."
                )
                return

            # Step 5: Try to find exact material/color match
            next_tool = self.endless_spool.find_exact_match(tool_index)
            if next_tool < 0:
                self.gcode.respond_info(
                    f"ACE: No endless spool match found for T{tool_index}. "
                    f"Staying paused. Refill spool or load matching material."
                )
                return

            # Step 6: Match found - close prompt and execute automatic swap
            self.gcode.respond_info(
                f"ACE: Endless spool match found: T{tool_index} → T{next_tool}"
            )

            # Close prompt before auto-swap (since we're handling it automatically)
            self._run_gcode(
                'RESPOND TYPE=command MSG="action:prompt_end"'
            )

            # The swap holds the G-code lock like any T<n>: a Resume or Cancel pressed meanwhile
            # waits behind it instead of running in the middle of the unload/load.
            with self.gcode.get_mutex():
                # The user may have cancelled or resumed the print meanwhile, or PAUSE may have failed
                now = self.manager.reactor.monotonic()
                state = self.manager.printer.lookup_object("print_stats").get_status(now).get("state")
                paused = self.manager.printer.lookup_object("pause_resume").get_status(now).get("is_paused")
                if state not in ("printing", "paused") or not paused:
                    self.gcode.respond_info(
                        f"ACE: Print is '{state}' (paused: {bool(paused)}) - skipping endless spool swap"
                    )
                    return
                self.endless_spool.execute_swap(tool_index, next_tool)

        except Exception as e:
            emit_error(self.gcode, f"ACE: Runout handling error: {e}")
        finally:
            self.prev_toolhead_sensor_state = self.manager.get_switch_state(SENSOR_TOOLHEAD)
            self.runout_handling_in_progress = False

    def _pause_for_runout(self):
        """
        Pause the print for runout handling.

        Uses Klipper's PAUSE command via pause_resume + gcode.mutex.
        """
        try:
            self.gcode.respond_info("ACE: Pausing print")
            pause_print_from_event(self.printer, self.gcode)
        except Exception as e:
            emit_error(self.gcode, f"ACE: Error pausing print: {e}")
