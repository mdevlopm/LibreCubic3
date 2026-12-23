"""Plotter mode state machine, persistence, Klipper sync and subprocess converter mixin."""

import hashlib
import json
import math
import os
import re
import subprocess
import sys

from . import usb_files
from .moonraker import MoonrakerError

PLOT_MEASURE_STEPS = ("mark", "unpen", "lower", "align")  # optional, after the pen zero
PLOT_STEPS = ("prep", "home", "pen", "zero", "area") + PLOT_MEASURE_STEPS + ("file", "frame", "run", "done")
PLOT_NUDGE_STEPS = (5, 1, 0.1)
PLOT_CORNER_STEPS = (50, 10, 1)
PLOT_JOG_STEPS = (10, 1, 0.1, 0.05)
PLOT_DIR = "plotter-hazir"
PLOT_CACHE_LIMIT = 5
PLOT_CONVERT_TIMEOUT_SEC = 300.0
PLOT_HOME_TIMEOUT_SEC = 1800
PLOT_START_TIMEOUT_SEC = 10.0
PLOT_FILES_PER_PAGE = 4
PLOT_DEFAULTS = {
    "lift": 3.0,
    "draw_speed": 50.0,
    "travel_speed": 150.0,
    "placement": "center",
    # kobra3-toolhead-mod pen holder, taken from its model: the pen sits right of and in front of the nozzle. The
    # nozzle is not in that model, so this is good to about 6 mm until "Kalem yerini ölç" was done.
    "offset_x": 48.0,
    "offset_y": -56.0,
}
PLOT_OFFSET_LIMIT = 90.0
PLOT_UNMEASURED_MARGIN = 8.0
PLOT_PAPER_INSET = 5.0  # first guess for the corners: this far inside an A4 sheet at the front right corner
_DEFAULT_AXIS_MIN = (-19.5, -6.0)
_DEFAULT_AXIS_MAX = (278.5, 260.0)
_PRINTER_PLOT_EXTS = (".gcode", ".g", ".gco", ".nc")
_SAFE_STEM_RE = re.compile(r"[^A-Za-z0-9_-]+")


def is_plotter_output(path):
    norm = str(path or "").replace("\\", "/").lstrip("/").lower()
    return norm == PLOT_DIR or norm.startswith(PLOT_DIR + "/")


def _safe_stem(path):
    base = os.path.splitext(os.path.basename(str(path or "")))[0]
    cleaned = _SAFE_STEM_RE.sub("_", base).strip("_")[:32]
    return cleaned or "plot"


def _compute_plot_area(axis_min, axis_max, offset_x, offset_y):
    from . import plot_convert
    return tuple(float(v) for v in plot_convert.plot_area(axis_min, axis_max, offset_x, offset_y))


def _job_mark(print_stats):
    """What tells one print job from the next in print_stats."""
    ps = print_stats or {}
    return (str(ps.get("filename") or ""), str(ps.get("state") or "standby"), float(ps.get("total_duration") or 0.0))


class _AppPlotterMixin:
    @property
    def plot_pen_fitted(self):
        return self._plot_pen_fitted

    @plot_pen_fitted.setter
    def plot_pen_fitted(self, value):
        self._plot_pen_fitted = bool(value)
        self._plot_pen_gen += 1  # a poll that started before this change must not undo it

    def _init_plotter_state(self):
        self.plot_active = False
        self._plot_pen_gen = 0
        self.plot_pen_fitted = False
        self.plot_offset_x = float(PLOT_DEFAULTS["offset_x"])
        self.plot_offset_y = float(PLOT_DEFAULTS["offset_y"])
        self.plot_lift = float(PLOT_DEFAULTS["lift"])
        self.plot_draw_speed = float(PLOT_DEFAULTS["draw_speed"])
        self.plot_travel_speed = float(PLOT_DEFAULTS["travel_speed"])
        self.plot_placement = str(PLOT_DEFAULTS["placement"])
        self.plot_step = "prep"
        self.plot_jog_step = 1
        self.plot_file_page = 0
        self.plot_file_source = "printer"
        self.plot_usb_files = []
        self.plot_homing = False
        self.plot_converting = False
        self.plot_framing = False
        self.plot_paused_change = False
        self.plot_zero_lost = False
        self.plot_offset_changed = False
        self.plot_offset_measured = False
        self.plot_offset_note = None  # (x, y) just measured, shown while the pen goes back on
        self.plot_mark_skipped = False  # "Atla": not asked again until the screen restarts
        self.plot_measure_wanted = False  # asked for in the settings: offer it after the next pen zero
        self.plot_nudge_step = 1
        # Writable area, set once: "points" = the four corners shown with the pen (nozzle X/Y, front left, front
        # right, rear right, rear left), "corner" = skipped, paper at the front right corner, "" = never asked.
        self.plot_area_mode = ""
        self.plot_area_points = []
        self.plot_corner_step = 10
        self._plot_corners = []  # shown so far in this round
        self.plot_area_wanted = False  # asked for in the settings: after the next pen zero
        self._plot_measure_saved = False
        self._plot_nudge_inflight = False
        self._plot_nudge_pending = None
        self.plot_error = ""
        self.plot_src_path = ""
        self.plot_src_is_usb = False
        self.plot_dst_rel = ""
        self.plot_result = None
        self.plot_last_state = ""
        self.plot_last_error = ""
        self.plot_last_duration = 0.0
        self._plot_watch = None
        self._plot_convert_seq = 0
        self.plot_convert_timeout = PLOT_CONVERT_TIMEOUT_SEC
        self._plot_synced = False
        self._plot_was_homed = False
        self._plot_convert_cmd = None
        self._plot_cmd_busy = False
        self._plot_jog_inflight = False
        self._plot_jog_pending = None

    @property
    def plot_busy(self):
        return bool(self._plot_cmd_busy or self.plot_homing or self.plot_framing)

    def _save_plotter_settings(self):
        self._save_persistent_config({
            "plot_active": bool(self.plot_active),
            "plot_pen_fitted": bool(self.plot_pen_fitted),
            "plot_offset_x": float(self.plot_offset_x),
            "plot_offset_y": float(self.plot_offset_y),
            "plot_offset_measured": bool(self.plot_offset_measured),
            "plot_lift": float(self.plot_lift),
            "plot_draw_speed": float(self.plot_draw_speed),
            "plot_travel_speed": float(self.plot_travel_speed),
            "plot_placement": str(self.plot_placement),
            "plot_area_mode": str(self.plot_area_mode),
            "plot_area_points": [list(p) for p in self.plot_area_points],
        })

    def _plot_macro_state(self):
        with self._lock:
            return dict((self.state.status or {}).get("gcode_macro _OK_PLOT") or {})

    def _plot_zero_invalid(self):
        st = self._plot_macro_state()
        if not st:
            return False
        return int(st.get("zero_valid", 0) or 0) == 0

    def plot_mode_cmd(self, enable=None, pen=None):
        en = int(bool(self.plot_active if enable is None else enable))
        fitted = self.plot_pen_fitted if pen is None else pen
        # "Pen is gone" is only said on purpose (pen=0): otherwise Klipper keeps what it remembers.
        pen_arg = " PEN=%d" % int(bool(fitted)) if (pen is not None or fitted) else ""
        return "OK_PLOT_MODE ENABLE=%d%s OFFSET_X=%.2f OFFSET_Y=%.2f LIFT=%.2f" % (
            en, pen_arg, float(self.plot_offset_x), float(self.plot_offset_y), float(self.plot_lift)
        )

    def plot_sync(self):
        """Re-send persistent plotter state to Klipper whenever Klipper becomes ready."""
        with self._lock:
            active = bool(self.plot_active)
            pen = bool(self.plot_pen_fitted)
            if not self.ready or (not active and not pen):
                return False
            if self.printing or self.plot_homing or self.plot_step in PLOT_MEASURE_STEPS:
                # later, once the printer is free; a measurement in progress owns the offsets
                self._plot_synced = False
                return True
            cmd = self.plot_mode_cmd(enable=1)
            homed = str(self.get("toolhead", "homed_axes", "") or "").lower()
            is_homed = all(a in homed for a in ("x", "y", "z"))
            zero_valid = int(self._plot_macro_state().get("zero_valid", 0) or 0)
            if not is_homed or (pen and not zero_valid):
                self._plot_was_homed = is_homed
                if pen:
                    self.plot_zero_lost = True
                self.plot_step = "prep"
                self.dirty = True

        def work():
            try:
                self.client.gcode(cmd, timeout=15)
            except MoonrakerError:
                with self._lock:
                    self._plot_synced = False

        self.run_async(work)
        return True

    def _plot_adopt_pen_locked(self, new_status, pen_gen):
        """Klipper remembers the pen across restarts: when it says fitted and we do not, believe it."""
        macro = (new_status or {}).get("gcode_macro _OK_PLOT") or {}
        if pen_gen != self._plot_pen_gen or self.plot_pen_fitted or not int(macro.get("pen_fitted", 0) or 0):
            return False
        self.plot_pen_fitted = True
        self.plot_active = True
        self._plot_synced = False
        if _job_mark(new_status.get("print_stats"))[1] not in ("printing", "paused"):
            self.plot_step = "prep"
            self.plot_paused_change = False
            if not any(p[0] == "plotter" for p in self.pages):
                self.pages.append(("plotter", None))
        self.dirty = True
        return True

    def _plot_finish_locked(self, state, message, homed, duration):
        self.plot_last_state = state
        self.plot_last_error = message
        self.plot_last_duration = duration
        self.plot_paused_change = False
        if "z" in homed or state == "error":
            self.plot_step = "done"
        else:
            self.plot_zero_lost = True
            self.plot_step = "prep"
        self.dirty = True

    def _plot_poll_update_locked(self, new_status, prev_pstate=None):
        ps = new_status.get("print_stats") or {}
        cur_pstate = str(ps.get("state") or "standby")
        cur_msg = str(ps.get("message") or "")
        duration = float(ps.get("print_duration") or 0.0)
        if prev_pstate is None:
            prev_pstate = self._prev_print_state
        th = new_status.get("toolhead") or {}
        homed = str(th.get("homed_axes") or "").lower()
        is_homed = all(a in homed for a in ("x", "y", "z"))
        if is_homed:
            self._plot_was_homed = True
        if not self.plot_active or self.plot_step != "run":
            self._plot_watch = None
        if not self.plot_active:
            return
        if cur_pstate == "printing":
            self.plot_last_error = ""
        watch = self._plot_watch
        if watch:
            # The job may end (or fail) before any poll sees it printing.
            mark = _job_mark(ps)
            if mark[0] == watch["file"] and mark != watch["before"] and cur_pstate != "standby":
                self._plot_watch = None
                if cur_pstate not in ("printing", "paused"):
                    self._plot_finish_locked(cur_pstate, cur_msg, homed, duration)
                    return
            elif self._clock() - watch["since"] >= PLOT_START_TIMEOUT_SEC:
                self._plot_watch = None
                self._plot_finish_locked("error", self.tr("Çizim başlamadı"), homed, 0.0)
                return
        if prev_pstate in ("printing", "paused") and cur_pstate in ("complete", "cancelled", "error"):
            self._plot_finish_locked(cur_pstate, cur_msg, homed, duration)
            return
        if self._plot_was_homed and not is_homed and not self.plot_homing:
            self._plot_was_homed = False
            if self.plot_step in ("pen", "zero", "area", "file", "frame", "done") + PLOT_MEASURE_STEPS or (
                self.plot_step == "run" and cur_pstate not in ("printing", "paused")
            ):
                self.plot_zero_lost = bool(self.plot_pen_fitted)
                self.plot_step = "prep"
                self.dirty = True

    def plot_focus(self):
        return bool(self.plot_homing)

    def _run_plot_cmd(self, fn, done=None):
        with self._lock:
            if self._plot_cmd_busy:
                return False
            self._plot_cmd_busy = True
            self.dirty = True

        def work():
            try:
                fn()
            finally:
                with self._lock:
                    self._plot_cmd_busy = False
                    self.dirty = True

        self.do(work, done)
        return True

    def plot_open(self):
        if not self.ready:
            self.notify(self.tr("Klipper hazır değil"))
            return False
        if self.printing and not self.plot_active:
            self.notify(self.tr("Baskı sürerken başlatılamaz"))
            return False
        if self.cal.busy or (self.wizard is not None and self.wizard.running):
            self.notify(self.tr("Yazıcı meşgul"))
            return False
        with self._lock:
            if self.plot_active and self.printing:
                if not self.plot_paused_change:
                    self.plot_step = "run"
            elif not self.plot_active:
                self.plot_step = "prep"
                self.plot_error = ""
            elif self.plot_zero_lost:
                self.plot_step = "prep"
            already = bool(self.pages) and self.pages[-1][0] == "plotter"
            self.dirty = True
        if not already:
            self.open("plotter")
        if self.plot_step == "file":
            self.run_async(self.refresh_files)
        return True

    def plot_confirm_pen_removed(self):
        if self.plot_active and not self.ready:
            self.notify(self.tr("Klipper hazır değil"))
            return False

        def fn():
            if self.ready:
                self.client.gcode("OK_PLOT_PEN FITTED=0", timeout=15)
            with self._lock:
                self.plot_pen_fitted = False
                self.plot_zero_lost = False
                self.plot_error = ""
                self.dirty = True
            try:
                self._save_plotter_settings()
            except OSError as exc:
                self.notify(self.tr("Ayar kaydedilemedi: %s") % exc)

        return self._run_plot_cmd(fn, self.tr("Kalem çıkarıldı"))

    def plot_begin_home(self):
        if self.plot_pen_fitted:
            self.notify(self.tr("Önce kalemi çıkarın"))
            return False
        if not self.ready:
            self.notify(self.tr("Klipper hazır değil"))
            return False
        if self.printing or self.cal.busy or (self.wizard is not None and self.wizard.running):
            self.notify(self.tr("Yazıcı meşgul"))
            return False
        with self._lock:
            if self._plot_cmd_busy or self.plot_homing:
                return False
            prev_active = self.plot_active
            prev_pen = self.plot_pen_fitted
            prev_step = self.plot_step
            self.plot_active = True
            self.plot_pen_fitted = False
        try:
            self._save_plotter_settings()
        except OSError as exc:
            with self._lock:
                self.plot_active = prev_active
                self.plot_pen_fitted = prev_pen
                self.plot_step = prev_step
                self.plot_homing = False
                self.dirty = True
            self.notify(self.tr("Ayar kaydedilemedi: %s") % exc)
            return False
        with self._lock:
            self.plot_step = "home"
            self.plot_homing = True
            self._plot_cmd_busy = True
            self.plot_zero_lost = False
            self.plot_offset_note = None
            self.plot_error = ""
            self._plot_synced = True  # this run sends the mode itself
            self._plot_drop_result_locked()
            self.dirty = True
        mode_cmd = self.plot_mode_cmd(enable=1, pen=0)

        def work():
            with self._lock:
                self.busy += 1
                self.dirty = True
            try:
                self.client.gcode(mode_cmd, timeout=30)
                self.client.gcode("OK_PLOT_HOME", timeout=PLOT_HOME_TIMEOUT_SEC)
                with self._lock:
                    self.plot_pen_fitted = True
                    self._plot_was_homed = True
                    self._plot_synced = True
                    self.dirty = True
                self._save_plotter_settings()
                self.client.gcode("OK_PLOT_PEN FITTED=1", timeout=15)
                self.refresh()
                with self._lock:
                    self.plot_homing = False
                    self.plot_step = "pen"
                    self.dirty = True
            except (MoonrakerError, OSError) as exc:
                with self._lock:
                    self.plot_homing = False
                    self.plot_error = str(exc)
                    self.dirty = True
                self.notify(self.tr_error(str(exc)))
            finally:
                with self._lock:
                    self.busy -= 1
                    self.plot_homing = False
                    self._plot_cmd_busy = False
                    self.dirty = True

        self.run_async(work)
        return True

    def plot_pen_ready(self):
        if not self.ready:
            self.notify(self.tr("Klipper hazır değil"))
            return False
        with self._lock:
            if self._plot_cmd_busy:
                return False
            self.plot_pen_fitted = True
            self.plot_error = ""
            self.dirty = True
        try:
            self._save_plotter_settings()
        except OSError as exc:
            self.notify(self.tr("Ayar kaydedilemedi: %s") % exc)
            return False

        self.plot_offset_changed = False
        self.plot_offset_note = None
        return self._goto_pen_zero(fit=True)

    def _goto_pen_zero(self, fit=False):
        def fn():
            if fit:  # Klipper may not know yet (a refused command earlier): always say it here
                self.client.gcode("OK_PLOT_PEN FITTED=1", timeout=15)
            self.client.gcode(self._goto_zero_cmd(), timeout=60)
            with self._lock:
                self.plot_step = "zero"
                self.dirty = True

        return self._run_plot_cmd(fn)

    def _goto_zero_cmd(self):
        """The pen zero is taken on the paper: in the middle of the area that was shown, else of the table."""
        rect = self.plot_area_rect()
        return "OK_PLOT_GOTO_ZERO" + (" X=%.1f Y=%.1f" % rect[:2] if rect else "")

    def _plot_homed(self):
        homed = str(self.get("toolhead", "homed_axes", "") or "").lower()
        return all(a in homed for a in ("x", "y", "z"))

    def plot_rezero(self):
        """Take the pen zero again without removing the pen or homing."""
        if not self.ready or self.printing or not self.plot_pen_fitted or not self._plot_homed():
            return False
        return self._goto_pen_zero()

    def plot_jog(self, delta):
        if not self.ready:
            return False
        val = float(delta)
        with self._lock:
            if self._plot_cmd_busy:
                return False
            if self._plot_jog_inflight:
                self._plot_jog_pending = val
                return True
            self._plot_jog_inflight = True
            self.busy += 1
            self.dirty = True

        def work():
            cur = val
            try:
                while True:
                    try:
                        self.client.gcode("OK_PLOT_JOG Z=%g" % cur, timeout=30)
                        self.refresh()
                    except MoonrakerError as exc:
                        with self._lock:
                            self._plot_jog_pending = None
                        self.notify(self.tr_error(str(exc)))
                        return
                    with self._lock:
                        nxt = self._plot_jog_pending
                        self._plot_jog_pending = None
                        if nxt is None or self.plot_step != "zero":
                            return
                        cur = nxt
            finally:
                with self._lock:
                    self._plot_jog_inflight = False
                    self._plot_jog_pending = None
                    self.busy -= 1
                    self.dirty = True

        self.run_async(work)
        return True

    def plot_set_zero(self):
        if not self.ready:
            return False
        with self._lock:
            self._plot_jog_pending = None
            if self._plot_jog_inflight or self._plot_cmd_busy:
                return False

        def fn():
            self.client.gcode("OK_PLOT_ZERO", timeout=30)
            with self._lock:
                self.plot_offset_changed = False
                self.plot_zero_lost = False
                if self.plot_paused_change:
                    self.plot_paused_change = False
                    self.plot_step = "run"
                elif self.plot_measure_wanted:
                    self.plot_step = "mark"
                elif self.plot_area_wanted or not self.plot_area_mode:
                    self.plot_step = "area"
                    self._plot_corners = []
                else:
                    self.plot_step = self._plot_step_after_area()
                self.plot_error = ""
                self.dirty = True
            if self.plot_step == "file":
                self.refresh_files()
            elif self.plot_step == "area":
                self._plot_corner_goto(0)

        return self._run_plot_cmd(fn, self.tr("Kalem sıfırı kaydedildi"))

    def plot_cancel_pen_change(self):
        with self._lock:
            self._plot_jog_pending = None
            self.plot_paused_change = False
            self.plot_step = "run"
            self.plot_error = ""
            self.dirty = True
        return True

    # ---- writable area: the pen is moved to its four corners, once ----

    def _plot_step_after_area(self):
        # Shown corners are where the pen really is; only the paper-at-the-corner way needs the pen position.
        if self.plot_area_mode != "points" and not (self.plot_offset_measured or self.plot_mark_skipped):
            return "mark"
        return "file"

    def plot_area_rect(self):
        """(center x, center y, width, height, angle) of the shown area for the pen, or None."""
        if self.plot_area_mode != "points":
            return None
        from . import plot_convert
        # a pen offset changed later may move a corner off the table: cut the area there, never refuse the files
        x0, y0, x1, y1 = self.plot_reach()
        return plot_convert.rect_from_points([
            (min(x1, max(x0, x + self.plot_offset_x)), min(y1, max(y0, y + self.plot_offset_y)))
            for x, y in self.plot_area_points
        ])

    def plot_area_label(self):
        rect = self.plot_area_rect()
        if rect:
            return "%.0f x %.0f mm" % rect[2:4]
        return self.tr("Sağ ön köşe" if self.plot_area_mode == "corner" else "Ayarlanmadı")

    @property
    def plot_corner_index(self):
        return min(3, len(self._plot_corners))

    def _plot_corner_guess(self, i):
        """Nozzle X/Y where corner i probably is, from the corners shown so far and the last area."""
        old = self.plot_area_points
        if len(old) != 4:
            x0, y0, x1, y1 = self.plot_reach()
            x0 = max(x0, 40.0 + PLOT_PAPER_INSET, self.plot_offset_x)  # the nozzle's X0: right of the cutter lever
            x1 = min(x1, 250.0 - PLOT_PAPER_INSET)
            y0, y1 = max(y0, PLOT_PAPER_INSET), y1 - 1.0
            old = [(x - self.plot_offset_x, y - self.plot_offset_y)
                   for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]
        new = self._plot_corners
        if i == 0:
            return old[0]
        if i == 1:
            return (new[0][0] + old[1][0] - old[0][0], new[0][1] + old[1][1] - old[0][1])
        if i == 3:
            return (new[0][0] + new[2][0] - new[1][0], new[0][1] + new[2][1] - new[1][1])
        dx, dy = new[1][0] - new[0][0], new[1][1] - new[0][1]
        k = math.hypot(old[2][0] - old[1][0], old[2][1] - old[1][1]) / max(1.0, math.hypot(dx, dy))
        return (new[1][0] - dy * k, new[1][1] + dx * k)

    def _plot_corner_goto(self, i):
        self.client.gcode("OK_PLOT_HOVER X=%.2f Y=%.2f" % tuple(self._plot_corner_guess(i)), timeout=60)

    def _plot_pen_xy(self):
        pos = (self.client.query({"gcode_move": ["position"]}).get("gcode_move") or {}).get("position")
        try:
            return round(float(pos[0]), 2), round(float(pos[1]), 2)
        except (IndexError, TypeError, ValueError):
            raise MoonrakerError(self.tr("Kalem yeri okunamadı"))

    def plot_start_area(self):
        """Settings row "Yazı alanı"; takes the pen zero first when there is none."""
        if self.printing:
            self.notify(self.tr("Önce çizimi durdurun"))
            return False
        with self._lock:
            self.plot_area_wanted = True
            if self.pages and self.pages[-1][0] == "plot_settings":
                self.pages.pop()
            self.dirty = True
        if not (self.ready and self.plot_active and self.plot_pen_fitted and self._plot_homed()):
            self.notify(self.tr("Önce kalem sıfırı alın"))
            return True
        if self._plot_zero_invalid():
            return self.plot_rezero()

        def fn():
            with self._lock:
                self._plot_corners = []
                self.plot_step = "area"
                self.plot_error = ""
                self.dirty = True
            self._plot_corner_goto(0)

        return self._run_plot_cmd(fn)

    def plot_corner_move(self, axis, sign):
        if not self._plot_corner_ready():
            return False
        move = (axis, sign * self.plot_corner_step)

        def fn():
            before = self._plot_pen_xy()
            self.client.gcode("OK_PLOT_HOVER D%s=%g" % move, timeout=60)
            after = self._plot_pen_xy()
            k = 0 if axis == "X" else 1
            if abs(after[k] - before[k] - move[1]) > 0.05:
                self.notify(self.tr("Kalem bu yönde daha ileri gidemez"))

        return self._run_plot_cmd(fn)

    def _plot_corner_ready(self):
        return bool(self._plot_measure_allowed() and self.plot_step == "area" and self.plot_pen_fitted
                    and not self._plot_zero_invalid())

    def plot_corner_set(self):
        if not self._plot_corner_ready():
            return False

        def fn():
            point = self._plot_pen_xy()
            with self._lock:
                if self.plot_step != "area":
                    return
                self._plot_corners.append(point)
                self.dirty = True
            if len(self._plot_corners) < 4:
                self._plot_corner_goto(len(self._plot_corners))
                return
            from . import plot_convert
            if plot_convert.rect_from_points(self._plot_corners) is None:
                with self._lock:
                    self._plot_corners = []
                    self.dirty = True
                self.notify(self.tr("Noktalar bir alan oluşturmuyor, baştan gösterin"))
                self._plot_corner_goto(0)
                return
            self._plot_area_done("points", self._plot_corners)

        return self._run_plot_cmd(fn)

    def plot_corner_back(self):
        """One corner back; at the first one leave the area as it was."""
        if not self._plot_corner_ready():
            return False
        if not self._plot_corners:
            if not self.plot_area_mode:
                return False
            return self._run_plot_cmd(lambda: self._plot_area_done(self.plot_area_mode, self.plot_area_points))

        def fn():
            with self._lock:
                last = self._plot_corners.pop()
                self.dirty = True
            self.client.gcode("OK_PLOT_HOVER X=%.2f Y=%.2f" % last, timeout=60)

        return self._run_plot_cmd(fn)

    def plot_area_skip(self):
        if self._plot_cmd_busy or self.plot_step != "area":
            return False
        return self._run_plot_cmd(lambda: self._plot_area_done("corner", []),
                                  self.tr("Kâğıt sağ ön köşeye yaslı sayılacak"))

    def _plot_area_done(self, mode, points):
        with self._lock:
            if [tuple(p) for p in points] != self.plot_area_points or mode != self.plot_area_mode:
                self.plot_placement = "center"  # a new area is there to be used: "Dosyadaki yer" would ignore it
            self.plot_area_mode = mode
            self.plot_area_points = [tuple(p) for p in points]
            self.plot_area_wanted = False
            self._plot_corners = []
            self._plot_drop_result_locked()  # made for the old area
            if self.plot_step == "area":
                self.plot_step = self._plot_step_after_area()
            self.plot_error = ""
            self.dirty = True
        self._save_plot_or_notify()
        self.refresh_files()

    # ---- where is the pen? draw a +, take the pen off, put the nozzle on it ----

    def _plot_advance(self, from_step, to_step):
        with self._lock:
            if self.plot_step == from_step:  # a restart or motors-off meanwhile wins
                self.plot_step = to_step
            self.dirty = True

    def _plot_measure_allowed(self):
        return self.ready and not self.printing and not self._plot_cmd_busy

    def _save_plot_or_notify(self):
        try:
            self._save_plotter_settings()
        except OSError as exc:
            self.notify(self.tr("Ayar kaydedilemedi: %s") % exc)

    def plot_start_measure(self):
        """Settings row "Kalem yerini ölç"; takes the pen zero first when there is none."""
        if self.printing:
            self.notify(self.tr("Önce çizimi durdurun"))
            return False
        with self._lock:
            self.plot_measure_wanted = True
            if self.pages and self.pages[-1][0] == "plot_settings":
                self.pages.pop()
            self.dirty = True
        if not (self.ready and self.plot_active and self.plot_pen_fitted and self._plot_homed()):
            self.notify(self.tr("Önce kalem sıfırı alın"))
            return True
        if self._plot_zero_invalid():
            return self.plot_rezero()
        with self._lock:
            self.plot_step = "mark"
            self.dirty = True
        return True

    def plot_measure_skip(self):
        with self._lock:
            self.plot_mark_skipped = True
            self.plot_measure_wanted = False
            self.plot_step = "file"
            self.plot_error = ""
            self.dirty = True
        self.run_async(self.refresh_files)
        return True

    def plot_measure_mark(self):
        if not self._plot_measure_allowed() or not self.plot_pen_fitted or self._plot_zero_invalid():
            return False

        def fn():
            self.client.gcode("OK_PLOT_MARK", timeout=120)
            self._plot_measure_saved = False
            self._plot_advance("mark", "unpen")

        return self._run_plot_cmd(fn)

    def plot_ask_pen_removed(self):
        self.confirm(
            self.tr("Kalem takılı kalırsa tablaya çarpar. Kalemi çıkardınız mı?"),
            self.plot_measure_pen_removed,
            "danger",
            yes_label="Çıkardım",
            no_label="Vazgeç",
        )

    def plot_measure_pen_removed(self):
        if not self._plot_measure_allowed():
            return False

        def fn():
            self.client.gcode("OK_PLOT_PEN FITTED=0", timeout=15)
            with self._lock:
                self.plot_pen_fitted = False
            self._save_plot_or_notify()
            self.client.gcode("OK_PLOT_MEASURE_GOTO", timeout=60)
            self._plot_advance("unpen", "lower")

        return self._run_plot_cmd(fn)

    def plot_measure_down(self):
        if not self._plot_measure_allowed() or self.plot_pen_fitted:
            return False

        def fn():
            self.client.gcode("OK_PLOT_MEASURE_DOWN", timeout=60)
            self._plot_advance("lower", "align")

        return self._run_plot_cmd(fn)

    def plot_nudge(self, axis, sign):
        if not self.ready or self.printing or self.plot_pen_fitted:
            return False
        delta = sign * self.plot_nudge_step
        move = (delta, 0) if axis == "X" else (0, delta)
        with self._lock:
            if self._plot_cmd_busy:
                return False
            if self._plot_nudge_inflight:
                self._plot_nudge_pending = move
                return True
            self._plot_nudge_inflight = True
            self.busy += 1
            self.dirty = True

        def work():
            cur = move
            try:
                while cur is not None:
                    try:
                        self.client.gcode("OK_PLOT_NUDGE X=%g Y=%g" % cur, timeout=30)
                        self.refresh()
                    except MoonrakerError as exc:
                        self.notify(self.tr_error(str(exc)))
                        return
                    with self._lock:
                        cur = self._plot_nudge_pending if self.plot_step == "align" else None
                        self._plot_nudge_pending = None
            finally:
                with self._lock:
                    self._plot_nudge_inflight = False
                    self._plot_nudge_pending = None
                    self.busy -= 1
                    self.dirty = True

        self.run_async(work)
        return True

    def _plot_refit_pen(self, from_step):
        """Lift first, then record the pen as fitted (disk before Klipper) and ask for it."""
        self.client.gcode("OK_PLOT_PRESENT", timeout=60)
        with self._lock:
            self.plot_pen_fitted = True
        self._save_plot_or_notify()
        try:
            self.client.gcode("OK_PLOT_PEN FITTED=1", timeout=15)
        finally:
            self._plot_advance(from_step, "pen")

    def plot_measure_save(self):
        with self._lock:
            if self._plot_nudge_inflight or self._plot_cmd_busy:
                return False
        if not self._plot_measure_allowed() or self.plot_pen_fitted:
            return False

        def fn():
            if not self._plot_measure_saved:
                self.client.gcode("OK_PLOT_MEASURE_SAVE", timeout=60)
                self._plot_measure_saved = True
            macro = self.client.query({"gcode_macro _OK_PLOT": None}).get("gcode_macro _OK_PLOT") or {}
            try:
                x, y = round(float(macro["offset_x"]), 2), round(float(macro["offset_y"]), 2)
            except (KeyError, TypeError, ValueError):
                raise MoonrakerError(self.tr("Kalem yeri okunamadı"))
            with self._lock:
                self.plot_offset_x, self.plot_offset_y = x, y
                self.plot_offset_measured = True
                self.plot_offset_note = (x, y)
                self.plot_measure_wanted = False
                self.plot_zero_lost = False
                self._plot_drop_result_locked()
            self._save_plot_or_notify()
            self._plot_refit_pen("align")

        return self._run_plot_cmd(fn)

    def plot_measure_cancel(self):
        if not self._plot_measure_allowed():
            return False
        step = self.plot_step
        with self._lock:
            self.plot_mark_skipped = True
            self.plot_measure_wanted = False
            self.plot_offset_note = None
            self._plot_nudge_pending = None
        return self._run_plot_cmd(lambda: self._plot_refit_pen(step))

    def plot_reach(self):
        """Table area (x0, y0, x1, y1) the pen gets to, if its stored position is right."""
        amin = self.get("toolhead", "axis_minimum", None)
        amax = self.get("toolhead", "axis_maximum", None)
        if not (isinstance(amin, (list, tuple)) and len(amin) >= 2):
            ax0 = self.setting("stepper_x", "position_min", _DEFAULT_AXIS_MIN[0])
            ay0 = self.setting("stepper_y", "position_min", _DEFAULT_AXIS_MIN[1])
            amin = (ax0, ay0)
        if not (isinstance(amax, (list, tuple)) and len(amax) >= 2):
            ax1 = self.setting("stepper_x", "position_max", _DEFAULT_AXIS_MAX[0])
            ay1 = self.setting("stepper_y", "position_max", _DEFAULT_AXIS_MAX[1])
            amax = (ax1, ay1)
        return _compute_plot_area(amin, amax, self.plot_offset_x, self.plot_offset_y)

    def plot_area(self):
        x0, y0, x1, y1 = self.plot_reach()
        # corners shown with the pen itself are right even when its stored position is not
        exact = self.plot_offset_measured or self.plot_area_rect() is not None
        m = 0.0 if exact else PLOT_UNMEASURED_MARGIN
        return (x0 + m, y0 + m, x1 - m, y1 - m)

    def plot_settings_dict(self):
        return {
            "lift": float(self.plot_lift),
            "draw_speed": float(self.plot_draw_speed),
            "travel_speed": float(self.plot_travel_speed),
            "placement": str(self.plot_placement),
            "offset_x": float(self.plot_offset_x),
            "offset_y": float(self.plot_offset_y),
        }

    def plot_error_message(self, code, info=None):
        info = info if isinstance(info, dict) else {}
        if code == "too_big":
            w, h = info.get("width"), info.get("height")
            mw, mh = info.get("max_width"), info.get("max_height")
            if None not in (w, h, mw, mh):
                try:
                    return self.tr("Çizim alana sığmıyor (%.0fx%.0f > %.0fx%.0f mm)") % (
                        float(w), float(h), float(mw), float(mh)
                    )
                except (TypeError, ValueError):
                    pass
            return self.tr("Çizim alana sığmıyor")
        table = {
            "print_file": "Bu bir 3B baskı dosyası",
            "no_pen": "Dosyada kalem kaldırma komutu yok",
            "empty": "Dosyada çizgi bulunamadı",
            "servo": "Servo komutu (M280) desteklenmiyor",
            "bad_file": "Dosya okunamadı veya bozuk",
            "relative_arc": "Göreli yay komutu desteklenmiyor",
        }
        return self.tr(table.get(str(code or ""), "Dosya çevrilemedi"))

    def _plot_gcodes_dir(self):
        raw = self.setting("virtual_sdcard", "path", "")
        if not raw:
            return ""
        return os.path.abspath(os.path.expanduser(str(raw)))

    def _resolve_plot_source(self, path, is_usb=False):
        if is_usb:
            mount = self.usb_mount or usb_files.detect_usb_mount(usb_root=self.usb_root)
            return usb_files.resolve_usb_file(mount, path, extensions=usb_files.PLOT_EXTENSIONS) if mount else None
        gdir = self._plot_gcodes_dir()
        if not gdir or not path:
            return None
        norm = str(path).replace("\\", "/").lstrip("/")
        parts = [p for p in norm.split("/") if p]
        if not parts or any(p in (".", "..") for p in parts):
            return None
        root_real = os.path.realpath(gdir)
        cand = os.path.realpath(os.path.join(root_real, *parts))
        try:
            if os.path.commonpath([root_real, cand]) != root_real or cand == root_real:
                return None
        except ValueError:
            return None
        return cand if os.path.isfile(cand) else None

    def _prune_plot_outputs(self, out_dir, keep_name=""):
        active_rel = str(self.get("print_stats", "filename", "") or "")
        active_base = os.path.basename(active_rel) if is_plotter_output(active_rel) else ""
        protected = {keep_name, active_base}
        protected.discard("")
        try:
            entries = [
                os.path.join(out_dir, name)
                for name in os.listdir(out_dir)
                if name.endswith(".gcode")
            ]
        except OSError:
            return
        if len(entries) <= PLOT_CACHE_LIMIT:
            return
        entries.sort(key=lambda p: (os.path.basename(p) in protected, os.path.getmtime(p)), reverse=True)
        for victim in entries[PLOT_CACHE_LIMIT:]:
            if os.path.basename(victim) in protected:
                continue
            try:
                os.remove(victim)
            except OSError:
                pass

    def _plot_converter_cmd(self, src_path, dst_path, payload_json):
        if callable(self._plot_convert_cmd):
            return list(self._plot_convert_cmd(src_path, dst_path, payload_json))
        return ["nice", "-n", "19", sys.executable, "-m", "kobra_screen.plot_convert", src_path, dst_path, payload_json]

    def _plot_drop_result_locked(self):
        self._plot_convert_seq += 1
        self.plot_result = None
        self.plot_dst_rel = ""

    def plot_convert_file(self, path, is_usb=False):
        with self._lock:
            if self.plot_converting:
                return False
        if self.printing:
            self.notify(self.tr("Yazıcı meşgul"))
            return False
        gdir = self._plot_gcodes_dir()
        src_path = self._resolve_plot_source(path, is_usb=is_usb)
        if not gdir or not src_path:
            msg = self.tr("Dosya bulunamadı")
            with self._lock:
                self.plot_error = msg
                self.dirty = True
            self.notify(msg)
            return False
        try:
            st = os.stat(src_path)
        except OSError:
            msg = self.tr("Dosya okunamadı veya bozuk")
            with self._lock:
                self.plot_error = msg
                self.dirty = True
            self.notify(msg)
            return False

        settings = self.plot_settings_dict()
        area = [round(v, 3) for v in self.plot_area()]
        rect = self.plot_area_rect()
        rect = [round(v, 3) for v in rect] if rect else None
        key_src = json.dumps({
            "src": str(path), "usb": bool(is_usb), "converter": 2,  # raise it when the same input gives another file
            "size": int(st.st_size), "mtime": round(float(st.st_mtime), 3),
            "settings": settings, "area": area, "rect": rect,
        }, sort_keys=True)
        key = hashlib.sha1(key_src.encode("utf-8")).hexdigest()[:10]
        out_name = "%s_%s.gcode" % (_safe_stem(path), key)
        out_dir = os.path.join(gdir, PLOT_DIR)
        dst_path = os.path.join(out_dir, out_name)
        dst_rel = PLOT_DIR + "/" + out_name
        meta_path = os.path.join(self.cache_dir, "plot-meta-%s.json" % key)
        payload_json = json.dumps({"settings": settings, "area": area, "rect": rect})
        pkg_parent = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

        with self._lock:
            if self.plot_converting:
                return False
            self.plot_converting = True
            self.plot_src_path = str(path)
            self.plot_src_is_usb = bool(is_usb)
            self.plot_error = ""
            self._plot_drop_result_locked()
            seq, start_step, start_active = self._plot_convert_seq, self.plot_step, self.plot_active
            self.dirty = True

        outcome = [False]

        def finish(result=None, error=""):
            with self._lock:
                if (seq != self._plot_convert_seq or self.plot_step != start_step
                        or self.plot_active != start_active or self.plot_zero_lost or self.printing):
                    return  # the screen has moved on: this answer is for nobody
                if error:
                    self.plot_error = error
                    if start_step == "frame":
                        self.plot_step = "file"
                else:
                    self.plot_result = result
                    self.plot_dst_rel = dst_rel
                    self.plot_step = "frame"
                    self.plot_error = ""
                    outcome[0] = True
                self.dirty = True
            if error:
                self.notify(error)
            elif settings["placement"] != "center" and (result or {}).get("placed") == "center":
                self.notify(self.tr("Dosyadaki yer alanın dışında, ortalandı"))

        def work():
            try:
                try:
                    os.makedirs(out_dir, exist_ok=True)
                    os.makedirs(self.cache_dir, exist_ok=True)
                except OSError:
                    finish(error=self.tr("Dosya çevrilemedi"))
                    return

                if os.path.isfile(dst_path) and os.path.isfile(meta_path):
                    try:
                        with open(meta_path, "r", encoding="utf-8") as fh:
                            cached = json.load(fh)
                        if isinstance(cached, dict) and "min" in cached and "max" in cached:
                            os.utime(dst_path, None)
                            finish(cached)
                            return
                    except (OSError, ValueError):
                        pass

                cmd = self._plot_converter_cmd(src_path, dst_path, payload_json)
                try:
                    proc = subprocess.run(
                        cmd,
                        capture_output=True,
                        text=True,
                        timeout=float(self.plot_convert_timeout),
                        cwd=pkg_parent,
                    )
                except subprocess.TimeoutExpired:
                    self._remove_if_exists(dst_path)
                    finish(error=self.tr("Çevirme zaman aşımına uğradı"))
                    return
                except OSError:
                    self._remove_if_exists(dst_path)
                    finish(error=self.tr("Dosya çevrilemedi"))
                    return

                lines = [ln.strip() for ln in (proc.stdout or "").splitlines() if ln.strip()]
                last_line = lines[-1] if lines else ""
                parsed = None
                if last_line:
                    try:
                        parsed = json.loads(last_line)
                    except ValueError:
                        parsed = None

                if proc.returncode == 2 and isinstance(parsed, dict) and parsed.get("error"):
                    self._remove_if_exists(dst_path)
                    finish(error=self.plot_error_message(parsed.get("error"), parsed.get("info")))
                    return

                if proc.returncode != 0 or not isinstance(parsed, dict) or "min" not in parsed or "max" not in parsed:
                    self._remove_if_exists(dst_path)
                    finish(error=self.tr("Dosya çevrilemedi"))
                    return

                try:
                    with open(meta_path, "w", encoding="utf-8") as fh:
                        json.dump(parsed, fh)
                except OSError:
                    pass
                self._prune_plot_outputs(out_dir, keep_name=out_name)
                finish(parsed)
            finally:
                with self._lock:
                    self.plot_converting = False
                    self.dirty = True

        self.run_async(work)
        return outcome[0]

    @staticmethod
    def _remove_if_exists(path):
        try:
            if path and os.path.exists(path):
                os.remove(path)
        except OSError:
            pass

    def plot_show_frame(self):
        res = self.plot_result
        if (not self.ready or not isinstance(res, dict) or self.plot_converting
                or self.plot_framing or self._plot_cmd_busy or self._plot_zero_invalid()):
            return False
        pmin = res.get("min") or (0.0, 0.0)
        pmax = res.get("max") or (0.0, 0.0)
        cmd = "OK_PLOT_FRAME XMIN=%.2f YMIN=%.2f XMAX=%.2f YMAX=%.2f" % (
            float(pmin[0]), float(pmin[1]), float(pmax[0]), float(pmax[1])
        )
        corners = res.get("corners")
        if res.get("angle") and isinstance(corners, list) and len(corners) == 4:
            cmd = "OK_PLOT_FRAME " + " ".join(
                "X%d=%.2f Y%d=%.2f" % (i, float(c[0]), i, float(c[1])) for i, c in enumerate(corners, 1))
        with self._lock:
            if self.plot_framing or self._plot_cmd_busy:
                return False
            self.plot_framing = True
            self.dirty = True

        def fn():
            try:
                self.client.gcode(cmd, timeout=120)
            finally:
                with self._lock:
                    self.plot_framing = False
                    self.dirty = True

        if not self._run_plot_cmd(fn, self.tr("Çerçeve gösterildi")):
            with self._lock:
                self.plot_framing = False
                self.dirty = True
            return False
        return True

    def plot_start(self):
        if not self.ready:
            self.notify(self.tr("Klipper hazır değil"))
            return False
        if (not self.plot_active or not self.plot_dst_rel or self.plot_converting
                or self._plot_cmd_busy or self.plot_framing):
            return False
        if self.printing or self.cal.busy:
            self.notify(self.tr("Yazıcı meşgul"))
            return False
        if self._plot_zero_invalid():
            self.notify(self.tr("Önce kalem sıfırı alın"))
            return False
        rel = self.plot_dst_rel

        def fn():
            with self._lock:
                before = _job_mark(self.state.status.get("print_stats"))
            self.client.print_start(rel)
            with self._lock:
                self._plot_watch = {"file": rel, "before": before, "since": self._clock()}
                self.plot_step = "run"
                self.plot_last_state = ""
                self.plot_last_error = ""
                self.dirty = True

        return self._run_plot_cmd(fn, self.tr("Çizim başlatıldı"))

    def plot_resume(self):
        if not self.ready:
            return False
        if self._plot_zero_invalid():
            self.notify(self.tr("Devam için kalem sıfırı alın"))
            return False
        return self._run_plot_cmd(self.client.print_resume)

    def plot_new_sheet(self):
        with self._lock:
            self.plot_step = "file"
            self.plot_error = ""
            self.dirty = True
        self.run_async(self.refresh_files)
        return True

    def plot_change_pen(self):
        if not self.ready or self._plot_cmd_busy:
            return False
        with self._lock:
            self.plot_pen_fitted = True
            self.plot_paused_change = False
            self.plot_error = ""
            self.dirty = True
        try:
            self._save_plotter_settings()
        except OSError as exc:
            self.notify(self.tr("Ayar kaydedilemedi: %s") % exc)
            return False

        def fn():
            self.client.gcode("OK_PLOT_PRESENT", timeout=60)
            self.client.gcode("OK_PLOT_PEN FITTED=1", timeout=15)
            with self._lock:
                self.plot_step = "pen"
                self.dirty = True

        return self._run_plot_cmd(fn)

    def plot_change_pen_paused(self):
        if not self.ready or self.print_state != "paused" or self._plot_cmd_busy:
            return False
        with self._lock:
            self.plot_pen_fitted = True
            self.plot_paused_change = True
            self.plot_error = ""
            self.dirty = True
        try:
            self._save_plotter_settings()
        except OSError as exc:
            self.notify(self.tr("Ayar kaydedilemedi: %s") % exc)
            return False

        def fn():
            self.client.gcode("OK_PLOT_PEN FITTED=1", timeout=15)
            with self._lock:
                self.plot_step = "pen"
                already = bool(self.pages) and self.pages[-1][0] == "plotter"
                self.dirty = True
            if not already:
                self.open("plotter")

        return self._run_plot_cmd(fn)

    def plot_request_exit(self):
        if self.printing:
            self.notify(self.tr("Önce çizimi durdurun"))
            return False
        if self.plot_pen_fitted:
            self.confirm(
                self.tr("Kalemi çıkardınız mı?\n\nOnaylayınca plotter modu kapanır."),
                self.plot_exit,
                "danger",
                yes_label="Kalem çıkarıldı",
                no_label="Vazgeç",
            )
            return True
        return self.plot_exit()

    def plot_exit(self):
        if not self.ready:
            self.notify(self.tr("Klipper hazır değil"))
            return False
        if self.printing:
            self.notify(self.tr("Önce çizimi durdurun"))
            return False

        def fn():
            self.client.gcode("OK_PLOT_PEN FITTED=0", timeout=15)
            self.client.gcode("OK_PLOT_MODE ENABLE=0", timeout=15)
            with self._lock:
                self.plot_active = False
                self.plot_pen_fitted = False
                self.plot_zero_lost = False
                self.plot_paused_change = False
                self.plot_measure_wanted = False
                self.plot_area_wanted = False
                self.plot_offset_note = None
                self.plot_offset_changed = False
                self.plot_step = "prep"
                self._plot_drop_result_locked()
                self.plot_error = ""
                self.plot_last_state = ""
                self.plot_last_error = ""
                self.pages = []
                self.tab = "home"
                self.dirty = True
            try:
                self._save_plotter_settings()
            except OSError as exc:
                self.notify(self.tr("Ayar kaydedilemedi: %s") % exc)

        return self._run_plot_cmd(fn, self.tr("Plotter modu kapatıldı"))

    def set_plot_setting(self, field_name, value):
        if self.plot_converting:
            return False
        bounds = {
            "plot_lift": (0.5, 30.0),
            "plot_draw_speed": (5.0, 200.0),
            "plot_travel_speed": (10.0, 300.0),
            "plot_offset_x": (-PLOT_OFFSET_LIMIT, PLOT_OFFSET_LIMIT),
            "plot_offset_y": (-PLOT_OFFSET_LIMIT, PLOT_OFFSET_LIMIT),
        }
        if field_name == "plot_placement":
            val = "keep" if str(value) == "keep" else "center"
        elif field_name in bounds:
            lo, hi = bounds[field_name]
            val = max(lo, min(hi, round(float(value), 2)))
        else:
            return False
        rezero = False
        with self._lock:
            # A moved pen moves the drawable area (old file is stale) and voids the pen zero in Klipper.
            moved = (field_name in ("plot_offset_x", "plot_offset_y")
                     and abs(val - getattr(self, field_name)) > 0.01 and not self.printing)
            setattr(self, field_name, val)
            if field_name in ("plot_offset_x", "plot_offset_y"):
                self.plot_offset_measured = True
                self.plot_offset_note = None
            if moved:
                self._plot_drop_result_locked()
                rezero = (self.plot_active and self.plot_pen_fitted and self.ready and self._plot_homed()
                          and self.plot_step in ("zero", "area", "file", "frame", "run", "done"))
                if rezero:
                    self.plot_step = "zero"
                    self.plot_offset_changed = True
                    self.plot_paused_change = False
                elif self.plot_step == "frame":
                    self.plot_step = "file"
            self.dirty = True
        try:
            self._save_plotter_settings()
        except OSError as exc:
            self.notify(self.tr("Ayar kaydedilemedi: %s") % exc)
            return False
        if self.plot_active and self.ready and not self.printing and field_name in ("plot_lift", "plot_offset_x", "plot_offset_y"):
            cmd = self.plot_mode_cmd()
            if rezero:
                cmd += "\n" + self._goto_zero_cmd()  # same script: the new offset is set before the move
            self.do(lambda: self.client.gcode(cmd, timeout=60 if rezero else 15))
        return True

    def plot_toggle_placement(self):
        if self.plot_converting:
            return
        new_mode = "keep" if self.plot_placement == "center" else "center"
        self.set_plot_setting("plot_placement", new_mode)
        if self.plot_step == "frame" and self.plot_src_path:
            with self._lock:
                self._plot_drop_result_locked()  # made for the old placement
            self.plot_convert_file(self.plot_src_path, is_usb=self.plot_src_is_usb)
            with self._lock:
                if self.plot_step == "frame" and not self.plot_converting and not self.plot_dst_rel:
                    self.plot_step = "file"
                    self.dirty = True

    def refresh_plot_usb_files(self):
        with self._lock:
            self.usb_scanning = True
            self.dirty = True
        mount = None
        items = []
        try:
            mount = usb_files.detect_usb_mount(usb_root=self.usb_root)
            items = usb_files.list_usb_files(mount, extensions=usb_files.PLOT_EXTENSIONS) if mount else []
        finally:
            with self._lock:
                self.usb_mount = mount
                self.plot_usb_files = items
                self.usb_scanning = False
                self.dirty = True
        return items

    def plot_printer_files(self):
        items = []
        for f in (self.state.files or ()):
            p = str(f.get("path") or "")
            if not p or is_plotter_output(p):
                continue
            if p.lower().endswith(_PRINTER_PLOT_EXTS):
                items.append(f)
        return items
