"""Settings > Calibration: starting, following, stopping and summarising OK_FULL_CALIBRATION / OK_CAL_* runs."""

from . import calibration
from .calibration import DONE, FAILED, INTERRUPTED, RESTARTING, RUNNING, SELECT, CANCELLED
from .moonraker import MoonrakerError

RESTART_WAIT_SEC = 180.0  # how long Klipper may take to come back after the macro's SAVE_CONFIG
RESTART_UNSEEN_SEC = 90.0  # Klipper "restarting" but never seen going down for this long: outcome unknown
CONSOLE_SCAN_COUNT = 100  # console lines read again after a restart
RECOVER_MAX_AGE_SEC = 3600.0  # a calibration line older than this is not taken for a running one
SNAPSHOT_QUERY = {
    "configfile": ["settings", "save_config_pending", "save_config_pending_items"],
    "input_shaper": None, "bed_mesh": None, "leviq3": None,
}


def _float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


class _AppCalibrationMixin:
    # ---- availability ----

    def cal_macros_present(self):
        return calibration.macros_present(self._cal_macro_names())

    def calibration_available(self):
        """True when the printer has at least one OK_CAL_* / OK_FULL_CALIBRATION macro."""
        return bool(self.cal_macros_present())

    @property
    def cal_busy(self):
        return self.cal.busy

    def cal_focus(self):
        """The calibration page shows a run or its outcome: it gets the whole screen (no tab bar)."""
        return self.cal.busy or (bool(self.pages) and self.pages[-1][0] == "calibration"
                                 and self.cal.phase != SELECT)

    def cal_blocker(self, keys=None):
        """Why a calibration cannot start now (translated text), or "" when it can."""
        if not self.state.connected or self.state.klippy != "ready":
            return self.tr("Klipper hazır değil")
        if self.printing:
            return self.tr("Baskı sürerken başlatılamaz")
        if self.cal.busy or (self.wizard is not None and self.wizard.running):
            return self.tr("Yazıcı meşgul")
        if self.plot_active or self.plot_pen_fitted:
            return self.tr("Plotter modu açık")
        if self.heating_lock:
            return self.tr("Isıtma kilidi açık")
        keys = calibration.ordered(self.cal.selected if keys is None else keys)
        if keys and self.extrusion_lock and any(calibration.BY_KEY[key].needs_extrusion for key in keys):
            return self.tr("Ekstrüzyon kilidi açık")
        return ""

    # ---- screen actions ----

    def open_calibration(self):
        with self._lock:
            self.cal.reset()
            self.dirty = True
        self.open("calibration")

    def cal_toggle(self, key):
        with self._lock:
            if not self.cal.busy and key in calibration.BY_KEY:
                self.cal.toggle(key)
                self.dirty = True

    def cal_start(self, keys=None):
        """Send OK_FULL_CALIBRATION (or the one step's macro) for `keys`; returns False when it may not start."""
        chosen = calibration.ordered(self.cal.selected if keys is None else keys)
        if not chosen:
            return False
        reason = self.cal_blocker(chosen)
        if reason:
            self.notify(reason)
            return False
        macros = self._cal_macro_names()
        if len(chosen) > 1 and calibration.FLOW_STEP.key in chosen:
            return False
        if not calibration.macro_ok(chosen, macros):
            self.notify(self.tr("Yazıcıda kalibrasyon makrosu yok"))
            return False
        command = calibration.command_for(chosen)
        timeout = max(1200.0, calibration.total_minutes(chosen) * 60.0 * 3 + 600.0)
        with self._lock:
            cal = self.cal
            run_id = cal.begin(chosen, command, self._clock(), self._wall_clock())
            self._cal_shown_sec = -1
            self.dirty = True
        self.log_event("%s: %s" % (self.tr("Kalibrasyon başladı"), command), severity="info", source="notify")
        self.run_urgent(lambda: self._cal_work(cal, run_id, command, timeout))
        return True

    def cal_start_one(self, key):
        return self.cal_start((key,))

    def _cal_macro_names(self):
        with self._lock:
            return self.state.macros or frozenset()

    def _cal_current(self, cal, run_id):
        """True while `cal` is still the run this thread started (a newer run or a stop replaces it)."""
        return cal is self.cal and cal.run_id == run_id

    def _cal_work(self, cal, run_id, command, timeout):
        """Runs on its own thread: snapshot, the long macro, then the outcome."""
        before = self._cal_snapshot()
        with self._lock:
            if not self._cal_current(cal, run_id) or cal.cancelled or cal.phase != RUNNING:
                return  # stopped (or replaced) while the snapshot was read: the macro must not start
            cal.before = before
        try:
            self.client.gcode(command, timeout=timeout)
            error = ""
        except MoonrakerError as exc:
            error = str(exc)
        self._cal_finished(cal, run_id, error)

    def _cal_finished(self, cal, run_id, error):
        with self._lock:
            if not self._cal_current(cal, run_id) or cal.cancelled or cal.phase != RUNNING:
                return
            if error and calibration.looks_like_restart(error):
                # the macro's SAVE_CONFIG restarts Klipper: the result is judged once Klipper has been seen
                # going down and coming back
                cal.phase = RESTARTING
                cal.restart_started = self._clock()
                cal.restart_seen = self.state.klippy != "ready" or not self.state.connected
                self.dirty = True
                return
            if error and calibration.lost_connection(error):
                # no answer at all: the macro may still be running, so the lock stays
                cal.phase = calibration.UNKNOWN
                cal.unknown_reason = "lost"
                cal.error = error
                self.dirty = True
                return
            if error:
                cal.phase = FAILED  # Klipper answered with an error: the macro has stopped
                cal.error = error
                cal.ended = self._clock()
                self.dirty = True
        if error:
            self.notify(self.tr_error(error))
            self.trigger_beep("error")
            self._sync_gcode_errors()
            return
        self._cal_complete(cal, run_id)

    def _cal_complete(self, cal, run_id=None):
        run_id = cal.run_id if run_id is None else run_id
        after = self._cal_snapshot()
        with self._lock:
            if not self._cal_current(cal, run_id) or cal.cancelled or cal.phase == calibration.DONE:
                return
            cal.after = after
            cal.save_pending = bool(after.get("pending"))
            cal.phase = DONE
            cal.ended = self._clock()
            self.dirty = True
            keys = cal.keys
        if "mesh" in keys:
            self.refresh_bed_mesh()
        self.log_event(self.tr("Kalibrasyon tamamlandı"), severity="ok", source="notify")
        self.trigger_beep("complete")

    def _cal_fail(self, cal, error):
        with self._lock:
            if cal is not self.cal or not cal.busy:
                return
            cal.phase = FAILED
            cal.error = error
            cal.ended = self._clock()
            self.dirty = True
        self.notify(self.tr_error(error))
        self.trigger_beep("error")

    def _cal_interrupt(self, cal):
        """The macro died with a Klipper restart before its last line: release the lock, claim nothing."""
        with self._lock:
            if cal is not self.cal or not cal.busy:
                return
            cal.phase = INTERRUPTED
            cal.ended = self._clock()
            self.dirty = True
        self.log_event(self.tr("Klipper yeniden başladı; sonuçları kontrol edin"), severity="warn", source="notify")
        self.notify(self.tr("Klipper yeniden başladı; sonuçları kontrol edin"), 8, "warn")

    def _cal_scan_console(self, cal):
        """One more look at the console after a restart: the final line may have come between two polls."""
        try:
            res = self.client.gcode_store(count=CONSOLE_SCAN_COUNT)
        except (MoonrakerError, AttributeError):
            return
        entries = res.get("gcode_store") if isinstance(res, dict) else None
        for item in entries or ():
            if isinstance(item, dict):
                with self._lock:
                    cal.feed(item.get("type"), item.get("message"), float(item.get("time") or 0.0), self._clock())

    def _cal_after_restart(self, cal, run_id):
        """Klipper is back after a restart seen during the run: the run is only complete when its own final
        line (before the restart) says so; otherwise it was cut short (FIRMWARE_RESTART, crash)."""
        if not cal.finished:
            self._cal_scan_console(cal)
        with self._lock:
            if not self._cal_current(cal, run_id) or not cal.busy:
                return
            finished = cal.finished
        if finished:
            self._cal_complete(cal, run_id)
        else:
            self._cal_interrupt(cal)

    def cal_note_klippy(self, ready, connected=True):
        """Called by the poll with every Klipper state: a restart is only believed when it was seen.

        While the outcome is unknown a dropped Moonraker connection says nothing about Klipper, so only a
        reachable Moonraker reporting a Klipper that is not ready counts."""
        cal = self.cal
        if ready:
            return
        if cal.phase == RESTARTING or (cal.phase == calibration.UNKNOWN and connected):
            cal.restart_seen = True

    def cal_tick(self):
        """Once a second: redraw the running screen, and watch Klipper come back after a restart."""
        cal = self.cal
        if not cal.busy:
            return False
        finish = None
        failed = None
        interrupted = False
        with self._lock:
            now = self._clock()
            changed = False
            st = self.state
            if cal.phase in (RUNNING, calibration.UNKNOWN):
                sec = int(now - cal.started)
                if sec != self._cal_shown_sec:
                    self._cal_shown_sec = sec
                    changed = True
            if cal.phase == calibration.UNKNOWN and st.connected:
                if st.klippy != "ready":
                    cal.restart_seen = True
                elif cal.restart_seen:
                    # Klipper went down and came back: the macro died with it.  Release the lock, but this is
                    # not "done" - nobody knows how far it got.
                    changed = True
                    interrupted = True
            if cal.phase == RESTARTING:
                if st.connected and st.klippy in ("shutdown", "error"):
                    failed = st.klippy_message or ("Klipper: " + st.klippy)
                elif not st.connected or st.klippy != "ready":
                    cal.restart_seen = True
                    if now - cal.restart_started > RESTART_WAIT_SEC:
                        failed = self.tr("Klipper yeniden başlamadı")
                elif cal.restart_seen:
                    if not cal.completing:
                        cal.completing = True  # still busy until the outcome is decided
                        finish = cal
                elif now - cal.restart_started > RESTART_UNSEEN_SEC:
                    cal.phase = calibration.UNKNOWN  # Klipper never seemed to go down: do not guess
                    cal.unknown_reason = "restart"
                    changed = True
            if changed:
                self.dirty = True
        if interrupted:
            self._cal_interrupt(cal)
        if failed is not None:
            self._cal_fail(cal, failed)
            return True
        if finish is not None:
            run_id = finish.run_id
            self.run_async(lambda: self._cal_after_restart(finish, run_id))
        return changed

    def cal_feed(self, kind, message, stamp):
        """A console line while a calibration runs: shows the printer's own stage messages.

        While the outcome is unknown (lost connection, restart, screen restarted) the macro's own last line decides:
        its "finished" line completes the run, a "!!" error line fails it."""
        cal = self.cal
        if not cal.busy:
            return
        if cal.feed(kind, message, stamp, self._clock()):
            self.dirty = True
        if cal.phase == calibration.UNKNOWN and not cal.completing:
            if cal.finished and cal.saving_seen:
                # "saving": SAVE_CONFIG restarts Klipper now; judge the run after that, like a request that
                # died with the restart
                cal.phase = RESTARTING
                cal.restart_started = self._clock()
                cal.restart_seen = self.state.klippy != "ready" and self.state.connected
                self.dirty = True
            elif cal.finished:
                run_id = cal.run_id
                self.run_async(lambda: self._cal_complete(cal, run_id))
            elif cal.error_line:
                self._cal_fail(cal, cal.error_line)

    def cal_recover(self, entries):
        """The screen app (re)started: if the console shows a calibration that never printed its end, take the
        lock back so a print cannot start on top of it.  A heuristic: needs the last OK_* line not to be old and
        the printer to look busy (idle_timeout Printing, or a heater on)."""
        if self.cal.busy or self.cal.phase != SELECT:
            return
        last = None  # (stamp, body) of the newest calibration line of a run that has not ended
        full = all_steps = False
        for item in entries:
            if not isinstance(item, dict) or item.get("type") != "response":
                continue
            raw = str(item.get("message") or "").strip()
            body = raw.split(None, 1)[1].strip() if raw.startswith("echo:") else raw.lstrip("/! ").strip()
            stamp = float(item.get("time") or 0.0)
            if raw.startswith("!!") and calibration.is_calibration_error(body):
                last = None  # the run ended with an error
                full = all_steps = False
            elif calibration.is_finish_line(body) or "no step chosen" in body:
                last = None  # the run reached its end
                full = all_steps = False
            elif body.startswith("OK_CAL") or body.startswith("OK_FULL_CALIBRATION"):
                last = (stamp, body)
                full = full or body.startswith("OK_FULL_CALIBRATION")
                all_steps = all_steps or calibration.is_all_steps_line(body)
        if last is None:
            return
        stamp, body = last
        if stamp and self._wall_clock() - stamp > RECOVER_MAX_AGE_SEC:
            return
        busy = (self.get("idle_timeout", "state", "") == "Printing"
                or (self.get("extruder", "target") or 0) > 0 or (self.get("heater_bed", "target") or 0) > 0)
        if not busy or self.printing:
            return
        stage = calibration.parse_stage(body)
        keys = calibration.DEFAULT_SELECTION if full or not stage else (stage,)
        with self._lock:
            cal = self.cal
            cal.begin(keys, "", self._clock(), self._wall_clock() - 1.0)
            cal.phase = calibration.UNKNOWN
            cal.unknown_reason = "recovered"
            cal.all_steps = all_steps
            if stage in keys:
                cal.note_stage(stage, self._clock())
            cal.last_message = body
            self._cal_shown_sec = -1
            self.dirty = True
        self.log_event(self.tr("Kalibrasyon sürüyor olabilir"), severity="warn", source="notify")

    # ---- stopping ----

    def cal_request_cancel(self):
        if not self.cal.busy:
            return
        self.confirm(
            self.tr("Kalibrasyon durdurulsun mu?\n\nAcil durdurma yapılır; Klipper sonra yeniden başlatılmalı."),
            self.cal_cancel, "danger", yes_label="Evet, durdur", no_label="Devam")

    def cal_cancel(self):
        """Stop a running calibration: only the emergency stop works while the macro holds the G-code queue.

        The run is only shown as stopped once the printer took the emergency stop; if the request fails the lock
        stays, the error is shown and the stop can be tried again."""
        with self._lock:
            cal = self.cal
            if not cal.busy:
                return
            run_id = cal.run_id

        def stop():
            self.client.emergency_stop()
            with self._lock:
                if not self._cal_current(cal, run_id) or not cal.busy:
                    return
                cal.cancelled = True
                cal.phase = CANCELLED
                cal.ended = self._clock()
                self.dirty = True
            self.log_event(self.tr("Kalibrasyon durduruldu"), severity="warn", source="notify")

        def failed(message):
            self.notify(self.tr("Acil durdurma gönderilemedi: %s") % self.tr_error(message))

        self.do(stop, self.tr("Acil durdurma gönderildi"), on_error=failed, urgent=True)

    def cal_request_release(self):
        """Unknown outcome: only the user may say the macro is no longer running."""
        if self.cal.phase != calibration.UNKNOWN:
            return
        self.confirm(
            self.tr("Yazıcıdaki iş bittiyse kilit bırakılır. Makro sürüyorsa önce durdurun. Kilit bırakılsın mı?"),
            self.cal_release, "danger", yes_label="Kilidi bırak", no_label="Vazgeç")

    def cal_release(self):
        self._cal_fail(self.cal, self.tr("Sonuç doğrulanamadı"))

    def cal_heaters_off(self):
        """After a failed run the heaters can stay on until the idle timeout."""
        return self.gcode("M104 S0\nM140 S0", self.tr("Isıtıcılar kapatıldı"))

    def cal_flow_restore_available(self):
        return "OK_CAL_FLOW_RESTORE" in self._cal_macro_names()

    def cal_flow_restore(self):
        """After a failed PA tower: OK_CAL_FLOW_RESTORE puts pressure advance, acceleration and corner velocity back."""
        return self.gcode("OK_CAL_FLOW_RESTORE", self.tr("Ayarlar geri alındı"))

    def cal_finish(self):
        """Leave the result / failure / stopped screen."""
        with self._lock:
            self.cal.reset()
            self.dirty = True
        self.back()

    def cal_save_config(self):
        """SAVE_CONFIG for results a macro left pending; Klipper restarts."""
        if self.gcode("SAVE_CONFIG", self.tr("Kaydedildi, Klipper yeniden başlıyor")):
            self.cal_finish()

    # ---- results ----

    def _cal_snapshot(self):
        """Calibration-related values Moonraker can tell: z_offset, mesh range, shaper, PID, pending SAVE_CONFIG."""
        try:
            res = self.client.query(dict(SNAPSHOT_QUERY))
        except (MoonrakerError, AttributeError, TypeError):
            return {}
        if not isinstance(res, dict):
            return {}
        snap = {}
        conf = res.get("configfile") or {}
        settings = conf.get("settings") or {}
        pending_items = conf.get("save_config_pending_items") or {}
        snap["pending"] = bool(conf.get("save_config_pending"))

        def option(section, name):
            raw = (pending_items.get(section) or {}).get(name)
            if raw is None:
                raw = (settings.get(section) or {}).get(name)
            return raw

        z_offset = _float((res.get("leviq3") or {}).get("z_offset"))
        if z_offset is not None:
            snap["z_offset"] = z_offset
        values = self._cal_mesh_values(res.get("bed_mesh") or {})
        if values:
            snap["mesh_points"] = len(values)
            snap["mesh_min"], snap["mesh_max"] = min(values), max(values)
        for key, section in (("pid_nozzle", "extruder"), ("pid_bed", "heater_bed")):
            pid = tuple(_float(option(section, name)) for name in ("pid_kp", "pid_ki", "pid_kd"))
            if None not in pid:
                snap[key] = pid
        shaper = res.get("input_shaper") or {}
        axes = {}
        for axis in ("x", "y"):
            kind = option("input_shaper", "shaper_type_" + axis) or shaper.get("shaper_type_" + axis)
            freq = _float(option("input_shaper", "shaper_freq_" + axis))
            if freq is None:
                freq = _float(shaper.get("shaper_freq_" + axis))
            if kind and freq:
                axes[axis] = (str(kind), freq)
        if axes:
            snap["shaper"] = axes
        return snap

    @staticmethod
    def _cal_mesh_values(bed_mesh):
        """Mesh heights: the live probed matrix, or - after a restart, when only the saved profile is left - the
        points of the active (else the "default") profile."""
        def flat(matrix):
            return [float(v) for row in (matrix or []) if isinstance(row, (list, tuple)) for v in row
                    if _float(v) is not None]
        values = flat(bed_mesh.get("probed_matrix"))
        if values:
            return values
        profiles = bed_mesh.get("profiles") or {}
        for name in (bed_mesh.get("profile_name"), "default"):
            profile = profiles.get(name) if name else None
            if isinstance(profile, dict):
                values = flat(profile.get("points"))
                if values:
                    return values
        return []

    def cal_result_lines(self, key):
        """Translated summary lines of one finished step (only what Moonraker can tell), possibly empty."""
        cal = self.cal
        after, before = cal.after or {}, cal.before or {}
        lines = []
        if key == "zoffset" and "z_offset" in after:
            lines.append("%.3f mm" % after["z_offset"])
            if "z_offset" in before and abs(before["z_offset"] - after["z_offset"]) >= 0.0005:
                lines.append("%s %.3f mm" % (self.tr("önce"), before["z_offset"]))
        elif key == "mesh" and "mesh_min" in after:
            span = after["mesh_max"] - after["mesh_min"]
            lines.append(self.tr("fark %.2f mm") % span)
            lines.append("%+.2f … %+.2f mm" % (after["mesh_min"], after["mesh_max"]))
        elif key == "shaper" and after.get("shaper"):
            for axis in ("x", "y"):
                if axis in after["shaper"]:
                    kind, freq = after["shaper"][axis]
                    lines.append("%s: %s %.1f Hz" % (axis.upper(), kind.upper(), freq))
        elif key in ("pid_nozzle", "pid_bed") and key in after:
            kp, ki, kd = after[key]
            lines.append("Kp %.1f · Ki %.2f" % (kp, ki))
            lines.append("Kd %.1f" % kd)
        elif key == "flow":
            lines.append(self.tr("Kuleyi inceleyip PA değerini elle girin"))
        return lines

    def cal_elapsed(self):
        cal = self.cal
        end = cal.ended if cal.ended and not cal.busy else self._clock()
        return max(0.0, end - cal.started)
