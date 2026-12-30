"""Plotter mode state machine, persistence, Klipper sync and subprocess converter mixin."""

import hashlib
import json
import math
import os
import re
import subprocess
import sys

from . import plot_convert, usb_files
from .moonraker import MoonrakerError

PLOT_MEASURE_STEPS = ("mark", "unpen", "lower", "align")  # optional, after the pen zero
PLOT_STEPS = ("prep", "home", "pen", "zero", "area") + PLOT_MEASURE_STEPS + ("file", "frame", "run", "done")
PLOT_NUDGE_STEPS = (5, 1, 0.1)
PLOT_PAPER_STEPS = (50, 10, 1)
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
    "placement": "page",
    # kobra3-toolhead-mod pen holder, taken from its model: the pen sits right of and in front of the nozzle. The
    # nozzle is not in that model, so this is good to about 6 mm until "Kalem yerini ölç" was done.
    "offset_x": 48.0,
    "offset_y": -56.0,
}
PLOT_OFFSET_LIMIT = 90.0
PLOT_FRONT_MM = 60.0  # OK_PLOT_MODE FRONT= with hardware/plotter-front-shelf on the table: only says that it is there
PLOT_FRONT_PAPER_Y = -76.5  # front edge of that shelf, where the A4 sheet begins
_DEFAULT_AXIS_MIN = (-19.5, -6.0)
_DEFAULT_AXIS_MAX = (278.5, 260.0)
_PRINTER_PLOT_EXTS = (".gcode", ".g", ".gco", ".nc")
_SAFE_STEM_RE = re.compile(r"[^A-Za-z0-9_-]+")


def plot_elapsed(print_stats):
    """Klipper counts print_duration from the first extrusion: with a pen it stays 0 for the whole drawing."""
    ps = print_stats or {}
    return float(ps.get("print_duration") or ps.get("total_duration") or 0.0)


def is_plotter_output(path):
    norm = str(path or "").replace("\\", "/").lstrip("/").lower()
    return norm == PLOT_DIR or norm.startswith(PLOT_DIR + "/")


def _safe_stem(path):
    base = os.path.splitext(os.path.basename(str(path or "")))[0]
    cleaned = _SAFE_STEM_RE.sub("_", base).strip("_")[:32]
    return cleaned or "plot"


def _frame_cmd(corners):
    return "OK_PLOT_FRAME " + " ".join(
        "X%d=%.2f Y%d=%.2f" % (i, float(c[0]), i, float(c[1])) for i, c in enumerate(corners, 1))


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
        self.plot_front = False  # shelf in front of the table fitted while drawing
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
        self._plot_offset_first = False  # first entry still going on: X and Y are typed one by one, up to the pen zero
        self.plot_offset_note = None  # (x, y) just measured, shown while the pen goes back on
        self.plot_mark_skipped = False  # "Atla": not asked again until the screen restarts
        self.plot_measure_wanted = False  # asked for in the settings: offer it after the next pen zero
        self.plot_nudge_step = 1
        # A4 sheet: "shown" = its right edge was shown with the pen, "corner" = skipped, "" = never asked.
        self.plot_paper_mode = ""
        self.plot_paper = None  # shown: (x, y, angle) of its left front corner in nozzle X/Y
        self.plot_paper_edge = False  # shown without the front corner: that one is where the default sheet has it
        self.plot_paper_wanted = False  # asked for in the settings: after the next pen zero
        self.plot_paper_page = 1  # of the "area" step: 1 right front corner, 2 rear end of the right edge, 3 result
        self.plot_paper_step = 10
        self._plot_paper_front = None  # shown on page 1: (nozzle X/Y, only the edge)
        self._plot_paper_new = None  # shown in this round: (paper, only the edge); "Tamam" on page 3 keeps it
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
            "plot_front": bool(self.plot_front),
            "plot_paper_mode": str(self.plot_paper_mode),
            "plot_paper": list(self.plot_paper) if self.plot_paper else None,
            "plot_paper_edge": bool(self.plot_paper_edge),
        })

    def _plot_macro_state(self):
        with self._lock:
            return dict((self.state.status or {}).get("gcode_macro _OK_PLOT") or {})

    def _plot_zero_invalid(self):
        st = self._plot_macro_state()
        if not st:
            return False
        return int(st.get("zero_valid", 0) or 0) == 0

    def _plot_macros_old(self):
        """An update leaves the old macros in Klipper until it restarts, and for good when the cfg was edited."""
        if "zero_z" in self._plot_macro_state():
            return False
        self.notify(self.tr("Makrolar eski, yazıcıyı yeniden başlatın"))
        return True

    def _plot_needs_zero(self):
        # In these steps a pen position may just have been typed, and the last poll still knows the old pen zero.
        return self.plot_step in ("prep", "zero") or self._plot_zero_invalid()

    def plot_mode_cmd(self, enable=None, pen=None):
        en = int(bool(self.plot_active if enable is None else enable))
        fitted = self.plot_pen_fitted if pen is None else pen
        # "Pen is gone" is only said on purpose (pen=0): otherwise Klipper keeps what it remembers.
        pen_arg = " PEN=%d" % int(bool(fitted)) if (pen is not None or fitted) else ""
        return "OK_PLOT_MODE ENABLE=%d%s OFFSET_X=%.2f OFFSET_Y=%.2f LIFT=%.2f FRONT=%g" % (
            en, pen_arg, float(self.plot_offset_x), float(self.plot_offset_y), float(self.plot_lift),
            PLOT_FRONT_MM if self.plot_front else 0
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
                self.refresh()  # another pen position has just voided the pen zero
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
        duration = plot_elapsed(ps)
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
                self.refresh()  # the buttons come back with the new state, not with the one of the last poll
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
        if self._plot_macros_old():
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
            self.plot_paused_change = False  # that job is gone: nothing is homed while one is paused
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
        """The pen zero is taken on the paper: in the middle of what is reached of a shown sheet, else of the table."""
        if self.plot_paper_mode != "shown":
            return "OK_PLOT_GOTO_ZERO"
        corners = self._plot_paper_corners(self.plot_paper_pose())
        return "OK_PLOT_GOTO_ZERO X=%.1f Y=%.1f" % tuple(sum(c) / 4.0 for c in zip(*corners))

    def _plot_homed(self):
        homed = str(self.get("toolhead", "homed_axes", "") or "").lower()
        return all(a in homed for a in ("x", "y", "z"))

    def plot_rezero(self):
        """Take the pen zero again without removing the pen or homing."""
        if not self.ready or self.printing or not self.plot_pen_fitted or not self._plot_homed():
            return False
        return not self._plot_macros_old() and self._goto_pen_zero()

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
                self.plot_offset_changed = self._plot_offset_first = False
                self.plot_zero_lost = False
                if self.plot_paused_change:
                    self.plot_paused_change = False
                    self.plot_step = "run"
                elif self.plot_measure_wanted:
                    self.plot_step = "mark"
                else:
                    self._plot_paper_step_locked()
                self.plot_error = ""
                self.dirty = True
            self._plot_paper_step_begin()

        return self._run_plot_cmd(fn, self.tr("Kalem sıfırı kaydedildi"))

    def plot_cancel_pen_change(self):
        with self._lock:
            self._plot_jog_pending = None
            self.plot_paused_change = False
            self.plot_step = "run"
            self.plot_error = ""
            self.dirty = True
        return True

    # ---- A4 sheet: the pen shows two points of its right long edge ----

    def _plot_step_after_paper(self):
        # A shown sheet is where the pen really is; only the default place needs the pen position.
        # Never with the shelf: the nozzle would come down to 2 mm above the table, into the board.
        if self.plot_paper_mode != "shown" and not (self.plot_offset_measured or self.plot_mark_skipped or self.plot_front):
            return "mark"
        return "file"

    def _plot_paper_step_locked(self):
        """With a pen zero: show the sheet, say whether a shown one still lies there, or go on without when skipped."""
        if self.plot_paper_wanted or self.plot_paper_mode != "corner":
            self.plot_step = "area"
            self._plot_paper_page_locked(1 if self.plot_paper_wanted or not self.plot_paper_mode else 3)
        else:
            self.plot_step = self._plot_step_after_paper()

    def _plot_paper_step_begin(self):
        if self.plot_step == "file":
            self.refresh_files()
        elif self.plot_step == "area" and self.plot_paper_page == 1:
            self._plot_paper_goto()

    def _plot_default_paper(self):
        """Sheet at the right front corner of the table, or at the front edge of the shelf, for the pen."""
        return (plot_convert.BED_RIGHT - plot_convert.PAPER_W, PLOT_FRONT_PAPER_Y if self.plot_front else 0.0, 0.0)

    def _plot_paper_for_pen(self, paper, edge):
        """Place of a shown sheet (nozzle X/Y) for the pen."""
        x, y, angle = paper
        x, y = x + self.plot_offset_x, y + self.plot_offset_y
        if edge:
            # along the shown edge until the right front corner lies as far in front as the one of the default sheet
            c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
            k = (self._plot_default_paper()[1] - y - plot_convert.PAPER_W * s) / c
            x, y = x - k * s, y + k * c
        return x, y, angle

    def plot_paper_pose(self):
        """Place (x, y, angle) of the left front corner of the A4 sheet for the pen."""
        if self.plot_paper_mode != "shown":
            return self._plot_default_paper()
        return self._plot_paper_for_pen(self.plot_paper, self.plot_paper_edge)

    def _plot_paper_corners(self, pose):
        """Right front, right rear, left rear and left front corner of what the pen reaches of the sheet."""
        return plot_convert.paper_reach_corners(pose, self.plot_reach())

    def _plot_paper_result(self):
        """Page 3: (pose, only the edge) of the sheet that was just shown, else of the saved one."""
        paper, edge = self._plot_paper_new or (self.plot_paper, self.plot_paper_edge)
        return self._plot_paper_for_pen(paper, edge), edge

    def plot_paper_info(self):
        pose, edge = self._plot_paper_result()
        corners = self._plot_paper_corners(pose)
        (x0, y0), (x1, y1), _, (x3, y3) = corners
        tilt = math.radians(pose[2])
        xs, ys = zip(*corners)
        return {
            "new": bool(self._plot_paper_new),
            "angle": pose[2],
            "width": (x0 - x3) * math.cos(tilt) + (y0 - y3) * math.sin(tilt),
            "height": math.hypot(x1 - x0, y1 - y0),
            "edge": edge,
            # beside the table, or in front of it without the shelf: nothing carries the paper there
            "over": max(0.0, max(xs) - plot_convert.BED_RIGHT, 0.0 if self.plot_front else -min(ys)),
        }

    def plot_paper_label(self):
        if self.plot_paper_mode == "shown":
            return self.tr("A4, gösterildi")
        if self.plot_paper_mode == "corner":
            return self.tr("A4, raf kenarı") if self.plot_front else self.tr("A4, sağ ön köşe")
        return self.tr("Ayarlanmadı")

    def _plot_paper_page_locked(self, page):
        self.plot_paper_page = page
        self._plot_paper_front = self._plot_paper_new = None

    def _plot_forget_paper_locked(self):
        self.plot_paper_mode, self.plot_paper, self.plot_paper_edge = "", None, False
        self._plot_paper_page_locked(1)

    def _plot_hover(self, x, y):
        self.client.gcode("OK_PLOT_HOVER X=%.2f Y=%.2f" % (x, y), timeout=60)

    def _plot_paper_goto(self):
        """Page 1: the pen waits where the right front corner should be, or where its edge comes into reach."""
        x, y = self._plot_paper_corners(self.plot_paper_pose())[0]
        self._plot_hover(x - self.plot_offset_x, y - self.plot_offset_y)

    def _plot_pen_xy(self):
        pos = (self.client.query({"gcode_move": ["position"]}).get("gcode_move") or {}).get("position")
        try:
            return round(float(pos[0]), 2), round(float(pos[1]), 2)
        except (IndexError, TypeError, ValueError):
            raise MoonrakerError(self.tr("Kalem yeri okunamadı"))

    def plot_start_paper(self):
        """Settings row "Kâğıt yeri"; takes the pen zero first when there is none."""
        if self.printing:
            self.notify(self.tr("Önce çizimi durdurun"))
            return False
        with self._lock:
            self.plot_paper_wanted = True
            if self.pages and self.pages[-1][0] == "plot_settings":
                self.pages.pop()
            self.dirty = True
        if not (self.ready and self.plot_active and self.plot_pen_fitted and self._plot_homed()):
            self.notify(self.tr("Önce kalem sıfırı alın"))
            return True
        if self._plot_needs_zero():
            return self.plot_rezero()
        return self._run_plot_cmd(self._plot_paper_restart)

    def _plot_paper_restart(self, error=""):
        with self._lock:
            self.plot_step = "area"
            self._plot_paper_page_locked(1)
            self.plot_error = error
            self.dirty = True
        self._plot_paper_goto()

    def _plot_paper_ready(self, *pages):
        return bool(self._plot_measure_allowed() and self.plot_step == "area" and self.plot_paper_page in pages
                    and self.plot_pen_fitted and not self._plot_zero_invalid())

    def plot_paper_move(self, axis, sign):
        if not self._plot_paper_ready(1, 2):
            return False
        move = (axis, sign * self.plot_paper_step)

        def fn():
            before = self._plot_pen_xy()
            self.client.gcode("OK_PLOT_HOVER D%s=%g" % move, timeout=60)
            after = self._plot_pen_xy()
            k = 0 if axis == "X" else 1
            if abs(after[k] - before[k] - move[1]) > 0.05:
                self.notify(self.tr("Kalem bu yönde daha ileri gidemez"))

        return self._run_plot_cmd(fn)

    def plot_paper_front(self, edge=False):
        """Page 1: the pen is at the right front corner of the sheet, or (edge) only somewhere on its right edge."""
        if not self._plot_paper_ready(1):
            return False

        def fn():
            x, y = point = self._plot_pen_xy()
            with self._lock:
                if self.plot_step != "area":
                    return
                self._plot_paper_front, self.plot_paper_page = (point, edge), 2
                self.plot_error = ""
                self.dirty = True
            rear = self.plot_reach()[3] - self.plot_offset_y
            self._plot_hover(x - (rear - y) * math.tan(math.radians(self.plot_paper_pose()[2])), rear)

        return self._run_plot_cmd(fn)

    def plot_paper_rear(self):
        """Page 2: the pen is at the rear end of the right edge."""
        if not self._plot_paper_ready(2):
            return False
        front, edge = self._plot_paper_front

        def fn():
            rear = self._plot_pen_xy()
            ox, oy = self.plot_offset_x, self.plot_offset_y
            paper = plot_convert.paper_from_points(
                (front[0] + ox, front[1] + oy), (rear[0] + ox, rear[1] + oy),
                self.plot_reach(), not edge, self._plot_default_paper())
            if paper is None:
                self._plot_paper_restart(self.tr("Noktalar A4 kâğıda uymuyor. Kâğıdın SAĞ kenarını gösterin"))
                return
            with self._lock:
                self._plot_paper_new = (paper[0] - ox, paper[1] - oy, paper[2]), edge
                self.plot_paper_page = 3
                self.dirty = True

        return self._run_plot_cmd(fn)

    def plot_paper_back(self):
        """Page 2: back to the first point. Page 1: leave the sheet as it was."""
        if not self._plot_paper_ready(1, 2):
            return False
        if self.plot_paper_page == 1:
            return bool(self.plot_paper_mode) and self._run_plot_cmd(self._plot_paper_done)
        point = self._plot_paper_front[0]

        def fn():
            with self._lock:
                self._plot_paper_page_locked(1)
                self.dirty = True
            self._plot_hover(*point)

        return self._run_plot_cmd(fn)

    def plot_paper_again(self):
        return self._plot_paper_ready(3) and self._run_plot_cmd(self._plot_paper_restart)

    def plot_paper_show(self):
        """Page 3: the pen goes round the part of the sheet it reaches."""
        if not self._plot_paper_ready(3):
            return False
        cmd = _frame_cmd(self._plot_paper_corners(self._plot_paper_result()[0]))
        return self._run_plot_cmd(lambda: self.client.gcode(cmd, timeout=120))

    def plot_paper_accept(self):
        """Page 3 "Tamam": only here a newly shown sheet replaces the saved one."""
        if self._plot_cmd_busy or self.plot_step != "area" or self.plot_paper_page != 3:
            return False
        new = self._plot_paper_new
        return self._run_plot_cmd(lambda: self._plot_paper_done("shown", *new) if new else self._plot_paper_done())

    def plot_paper_skip(self):
        if self._plot_cmd_busy or self.plot_step != "area":
            return False
        return self._run_plot_cmd(
            lambda: self._plot_paper_done("corner"),
            self.tr("Kâğıt rafın ön kenarına yaslı sayılacak") if self.plot_front
            else self.tr("Kâğıt sağ ön köşeye yaslı sayılacak"))

    def _plot_paper_done(self, mode="", paper=None, edge=False):
        """Go on to the file; without a mode the sheet stays as it was."""
        with self._lock:
            if mode:
                self.plot_paper_mode, self.plot_paper, self.plot_paper_edge = mode, paper, edge
                self._plot_drop_result_locked()  # made for the old place
            self._plot_paper_page_locked(1)
            self.plot_paper_wanted = False
            if self.plot_step == "area":
                self.plot_step = self._plot_step_after_paper()
            self.plot_error = ""
            self.dirty = True
        if mode:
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
        if self.plot_front:
            self.notify(self.tr("Ölçmek için ön rafı kaldırın"))
            return False
        with self._lock:
            self.plot_measure_wanted = True
            if self.pages and self.pages[-1][0] == "plot_settings":
                self.pages.pop()
            self.dirty = True
        if not (self.ready and self.plot_active and self.plot_pen_fitted and self._plot_homed()):
            self.notify(self.tr("Önce kalem sıfırı alın"))
            return True
        if self._plot_needs_zero():
            return self.plot_rezero()
        with self._lock:
            self.plot_step = "mark"
            self.dirty = True
        return True

    def plot_measure_skip(self):
        with self._lock:
            self.plot_mark_skipped = True
            self.plot_measure_wanted = False
        if self._plot_zero_invalid():
            return self.plot_rezero()

        def fn():
            with self._lock:
                self._plot_paper_step_locked()
                self.plot_error = ""
                self.dirty = True
            self._plot_paper_step_begin()

        return self._run_plot_cmd(fn)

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
                self._plot_set_offset_locked(x, y)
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
        return plot_convert.plot_area(amin, amax, self.plot_offset_x, self.plot_offset_y)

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
        area = [round(v, 3) for v in self.plot_reach()]
        paper = [round(v, 4) for v in self.plot_paper_pose()]
        key_src = json.dumps({
            "src": str(path), "usb": bool(is_usb), "converter": 3,  # raise it when the same input gives another file
            "size": int(st.st_size), "mtime": round(float(st.st_mtime), 3),
            "settings": settings, "area": area, "paper": paper,
        }, sort_keys=True)
        key = hashlib.sha1(key_src.encode("utf-8")).hexdigest()[:10]
        out_name = "%s_%s.gcode" % (_safe_stem(path), key)
        out_dir = os.path.join(gdir, PLOT_DIR)
        dst_path = os.path.join(out_dir, out_name)
        dst_rel = PLOT_DIR + "/" + out_name
        meta_path = os.path.join(self.cache_dir, "plot-meta-%s.json" % key)
        payload_json = json.dumps({"settings": settings, "area": area, "paper": paper})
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
            elif result.get("off_page"):
                self.notify(self.tr("Dosya A4 sayfasına göre değil, ortalandı"))

        def work():
            try:
                try:
                    os.makedirs(out_dir, exist_ok=True)
                    os.makedirs(self.cache_dir, exist_ok=True)
                    for name in os.listdir(out_dir):  # left by a converter that was killed (timeout, restart)
                        if name.startswith(".plot_tmp_"):
                            self._remove_if_exists(os.path.join(out_dir, name))
                except OSError:
                    finish(error=self.tr("Dosya çevrilemedi"))
                    return

                if os.path.isfile(dst_path) and os.path.isfile(meta_path):
                    try:
                        with open(meta_path, "r", encoding="utf-8") as fh:
                            cached = json.load(fh)
                        if isinstance(cached, dict) and "corners" in cached:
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

                if proc.returncode != 0 or not isinstance(parsed, dict) or "corners" not in parsed:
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
        cmd = _frame_cmd(res["corners"])  # held inside the reach, unlike min/max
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
        if self._plot_macros_old():  # updated since the homing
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
        if not self.plot_paper_mode:  # the pen position was changed during the drawing
            return self.plot_start_paper()
        if self._plot_zero_invalid():
            return self.plot_rezero()
        with self._lock:
            self.plot_step = "area" if self.plot_paper_mode == "shown" else "file"
            self._plot_paper_page_locked(3)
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
        if self.plot_pen_fitted or self.plot_front:
            self.confirm(
                self.tr("Kalemi, rafı, arka takozu ve altlığı çıkardınız mı?\n\nOnaylayınca plotter modu kapanır." if self.plot_front
                        else "Kalemi çıkardınız mı?\n\nOnaylayınca plotter modu kapanır."),
                self.plot_exit,
                "danger",
                yes_label="Çıkardım" if self.plot_front else "Kalem çıkarıldı",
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
                self.plot_paper_wanted = False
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
            val = "center" if str(value) == "center" else "page"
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
            if field_name == "plot_offset_x":
                self._plot_set_offset_locked(val, self.plot_offset_y)
            elif field_name == "plot_offset_y":
                self._plot_set_offset_locked(self.plot_offset_x, val)
            else:
                setattr(self, field_name, val)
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
        if self.plot_active and self.printing:
            self._plot_synced = False  # Klipper gets it when the drawing is over
        elif self.plot_active and self.ready and field_name in ("plot_lift", "plot_offset_x", "plot_offset_y"):
            cmd = self.plot_mode_cmd()
            if rezero:
                cmd += "\n" + self._goto_zero_cmd()  # same script: the new offset is set before the move
            self.do(lambda: self.client.gcode(cmd, timeout=60 if rezero else 15))
        return True

    def _plot_set_offset_locked(self, x, y):
        """Pen position measured or typed in. After the first time another one means a pen that sits elsewhere: the
        sheet that was shown with the old pen is asked for again."""
        moved = round(max(abs(x - self.plot_offset_x), abs(y - self.plot_offset_y)), 2) > 0.1
        if not self.plot_offset_measured:
            self._plot_offset_first = True
        elif moved and self.plot_paper_mode == "shown" and not self._plot_offset_first:
            self._plot_forget_paper_locked()
        self.plot_offset_x, self.plot_offset_y = x, y
        self.plot_offset_measured = True
        self.plot_offset_note = None

    def plot_toggle_front(self):
        """Settings row "Ön raf": the paper lies higher and elsewhere, so pen zero and paper place start again."""
        if self.plot_converting or self.plot_busy:
            return False
        if self.printing:
            self.notify(self.tr("Önce çizimi durdurun"))
            return False
        if self.plot_front:  # from here on nothing on the screen speaks of the shelf any more
            self.confirm(
                self.tr("Rafı, arka takozu ve altlığı tabladan kaldırdınız mı?"),
                lambda: self._plot_set_front(False),
                "danger",
                yes_label="Çıkardım",
                no_label="Vazgeç",
            )
            return True
        return self._plot_set_front(True)

    def _plot_set_front(self, fitted):
        if self.plot_converting or self.plot_busy or self.printing:
            return False
        with self._lock:
            self.plot_front = fitted
            self._plot_forget_paper_locked()
            self.plot_measure_wanted = self.plot_paused_change = False
            self.plot_offset_note = None
            self._plot_drop_result_locked()
            again = self.plot_active and self.plot_step not in ("prep", "home")
            if again:
                self.plot_step = "pen"  # says what to put on the table; the pen zero follows
            self.dirty = True
        self._save_plot_or_notify()
        self.notify(self.tr("Kâğıt yüksekliği değişti, sıfırı yeniden alın"))
        if self.plot_active and self.ready:
            cmd = self.plot_mode_cmd()
            if again and self._plot_homed():
                cmd += "\nOK_PLOT_PRESENT"  # head up, room for the shelf and the board
            self._run_plot_cmd(lambda: self.client.gcode(cmd, timeout=60))
        return True

    def plot_toggle_placement(self):
        if self.plot_converting:
            return
        new_mode = "page" if self.plot_placement == "center" else "center"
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
