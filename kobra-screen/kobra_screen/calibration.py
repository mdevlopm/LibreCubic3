"""Printer calibration (Settings > Calibration): the step table, the G-code to send and the run state.

The printer side is the open-kobra macro set:

    OK_FULL_CALIBRATION [PID_NOZZLE=0|1] [PID_BED=0|1] [ZOFFSET=0|1] [MESH=0|1] [SHAPER=0|1]
        runs the chosen steps one after another and ends with a single SAVE_CONFIG
    OK_CAL_PID_NOZZLE, OK_CAL_PID_BED, OK_CAL_ZOFFSET, OK_CAL_MESH, OK_CAL_SHAPER, OK_CAL_FLOW
        one step each

Klipper cannot interrupt a G-code macro that is already running (a second script only queues behind it), so a
running calibration is stopped with the emergency stop; see App.cal_cancel.  No UI here, only data and rules.
"""

import re
from dataclasses import dataclass, field

FULL_MACRO = "OK_FULL_CALIBRATION"

# phases of one calibration session
# UNKNOWN: the request that carried the macro ended without an answer (timeout, lost connection) or the screen
# restarted while a macro seemed to be running: the macro may still be running, so the lock is only released by
# the printer's own "finished" line, an error line, or the user.
# INTERRUPTED: Klipper was seen going down and coming back while the outcome was unknown: the macro is dead, the
# lock is released, but nobody knows how far it got.
SELECT, RUNNING, RESTARTING, UNKNOWN, DONE, FAILED, CANCELLED, INTERRUPTED = (
    "select", "running", "restarting", "unknown", "done", "failed", "cancelled", "interrupted")
BUSY_PHASES = (RUNNING, RESTARTING, UNKNOWN)


@dataclass(frozen=True)
class CalStep:
    key: str
    param: str  # OK_FULL_CALIBRATION flag; None when the step has no flag (flow)
    macro: str  # the macro that runs just this step
    name: str  # Turkish source text (translated with tr)
    minutes: int  # rough duration; an assumption until measured on the printer
    icon: str
    needs_extrusion: bool = False


STEPS = (
    CalStep("pid_nozzle", "PID_NOZZLE", "OK_CAL_PID_NOZZLE", "Nozul PID", 5, "nozzle"),
    CalStep("pid_bed", "PID_BED", "OK_CAL_PID_BED", "Tabla PID", 8, "bed"),
    CalStep("zoffset", "ZOFFSET", "OK_CAL_ZOFFSET", "Z-offset", 4, "zoffset"),
    CalStep("mesh", "MESH", "OK_CAL_MESH", "Tabla ağı", 6, "level"),
    CalStep("shaper", "SHAPER", "OK_CAL_SHAPER", "Titreşim ayarı", 15, "vibration"),
)
# Not part of OK_FULL_CALIBRATION. The macro does not measure the flow itself: it prints a pressure advance (PA)
# test tower that a person reads.
FLOW_STEP = CalStep("flow", None, "OK_CAL_FLOW", "Akış / PA testi", 8, "drop", needs_extrusion=True)
BY_KEY = {step.key: step for step in STEPS + (FLOW_STEP,)}
DEFAULT_SELECTION = tuple(step.key for step in STEPS)
ALL_MACROS = (FULL_MACRO,) + tuple(step.macro for step in STEPS + (FLOW_STEP,))

_MACRO_PREFIX = re.compile(r"^\s*OK_CAL_([A-Z_]+)\b")
_PREFIX_KEYS = {"PID_NOZZLE": "pid_nozzle", "PID_BED": "pid_bed", "ZOFFSET": "zoffset", "MESH": "mesh",
                "SHAPER": "shaper", "FLOW": "flow"}
_STAGE_PATTERNS = (  # most specific first; matched against the printer's console lines
    ("pid_nozzle", re.compile(r"PID[_ ]NOZZLE|PID_CALIBRATE\s+HEATER=EXTRUDER", re.I)),
    ("pid_bed", re.compile(r"PID[_ ]BED|PID_CALIBRATE\s+HEATER=HEATER_BED", re.I)),
    ("zoffset", re.compile(r"Z[-_ ]?OFFSET", re.I)),
    ("mesh", re.compile(r"CAL_MESH|BED[_ ]MESH|LEVIQ\b", re.I)),
    ("shaper", re.compile(r"SHAPER", re.I)),
    ("flow", re.compile(r"CAL_FLOW|\bFLOW\b", re.I)),
)
# Moonraker answers a request with this while Klipper is down (SAVE_CONFIG / FIRMWARE_RESTART): nothing looser
# counts as a restart ("connection problems" in an accelerometer error is a failure, not a restart).
_RESTART_HINTS = ("klippy disconnected", "klippy host")
# The client could not get an answer at all: the macro may still be running on the printer.
_LOST_HINTS = ("moonraker'a ulaşılamıyor", "moonraker geçersiz yanıt")
# Lines that prove the WHOLE run is over.  _OK_CAL_FINISH prints one of three "OK_CAL: ..." lines, and only the
# first two end a run: every step of OK_FULL_CALIBRATION is called with SAVE=0 and prints "... SAVE_CONFIG was left
# to the caller" when IT finishes, which must never count.
_FINISH_LINE = re.compile(r"^\s*(OK_CAL:\s+(saving the new values|nothing to save)|OK_CAL_FLOW:\s+tower done)", re.I)
_SAVING_LINE = re.compile(r"^\s*OK_CAL:\s+saving the new values", re.I)  # SAVE_CONFIG follows: Klipper restarts
_ALL_STEPS_LINE = re.compile(r"^\s*OK_FULL_CALIBRATION:\s+all chosen steps finished", re.I)
# "!!" lines that are about a calibration (others, e.g. "!! ACE[0]: ...", are shown but never end a run)
_CAL_ERROR = re.compile(
    r"OK_CAL|OK_FULL|calibration refused|PID_CALIBRATE|SHAPER|resonance|adxl|probe|leviq|bed_mesh|must home|"
    r"heater (extruder|heater_bed)|heater .* not heating|z.?offset|move out of range|extrude below minimum", re.I)


def macros_present(macros):
    """The OK_CAL_* / OK_FULL_CALIBRATION macros found among the printer's gcode_macro names."""
    return frozenset(name for name in ALL_MACROS if name in macros)


def step_available(key, macros):
    return BY_KEY[key].macro in macros


def ordered(keys):
    """Selected step keys in the order the printer runs them (flow, if chosen, goes last)."""
    chosen = set(keys)
    return tuple(key for key in [step.key for step in STEPS] + [FLOW_STEP.key] if key in chosen)


def command_for(keys):
    """G-code for these steps: one step -> its own macro, several -> OK_FULL_CALIBRATION with explicit 0/1 flags."""
    keys = ordered(keys)
    if not keys:
        raise ValueError("no calibration step chosen")
    if len(keys) == 1:
        return BY_KEY[keys[0]].macro
    if FLOW_STEP.key in keys:
        raise ValueError("flow calibration is not part of OK_FULL_CALIBRATION")
    return FULL_MACRO + "".join(" %s=%d" % (step.param, 1 if step.key in keys else 0) for step in STEPS)


def macro_ok(keys, macros):
    """Whether the printer has the macro that command_for(keys) calls."""
    keys = ordered(keys)
    if not keys:
        return False
    return (BY_KEY[keys[0]].macro if len(keys) == 1 else FULL_MACRO) in macros


def total_minutes(keys):
    return sum(BY_KEY[key].minutes for key in keys)


def parse_stage(message):
    """Step key a console line is about (an OK_CAL_* name, PID_CALIBRATE, SHAPER ...), or None."""
    text = str(message or "")
    prefix = _MACRO_PREFIX.match(text)  # "OK_CAL_MESH: ..." names its own step, whatever else the line mentions
    if prefix:
        return _PREFIX_KEYS.get(prefix.group(1))
    for key, pattern in _STAGE_PATTERNS:
        if pattern.search(text):
            return key
    return None


def looks_like_restart(error):
    """A request that fails because Klipper restarted (SAVE_CONFIG at the end of the macro does that)."""
    low = str(error or "").lower()
    return any(hint in low for hint in _RESTART_HINTS)


def lost_connection(error):
    """No answer from Moonraker at all (timeout, Wi-Fi drop): says nothing about whether the macro ended."""
    low = str(error or "").lower()
    return any(hint in low for hint in _LOST_HINTS)


def is_finish_line(message):
    """A console line proving the macro reached its very end (never an intermediate step's line)."""
    return bool(_FINISH_LINE.match(str(message or "")))


def is_saving_line(message):
    """The final line that says SAVE_CONFIG (and with it a Klipper restart) comes next."""
    return bool(_SAVING_LINE.match(str(message or "")))


def is_all_steps_line(message):
    return bool(_ALL_STEPS_LINE.match(str(message or "")))


def is_calibration_error(message):
    """Whether a "!!" console line belongs to a calibration (and may therefore fail the run)."""
    return bool(_CAL_ERROR.search(str(message or "")))


@dataclass
class Calibration:
    """One calibration session: what is chosen, what is running and what came out."""
    phase: str = SELECT
    selected: set = field(default_factory=lambda: set(DEFAULT_SELECTION))
    keys: tuple = ()
    command: str = ""
    started: float = 0.0
    started_wall: float = 0.0  # wall clock of begin(): console lines carry wall-clock stamps
    ended: float = 0.0
    stage: str = None  # step the printer reported last (None: it reported none)
    stage_started: float = 0.0
    done_keys: set = field(default_factory=set)  # steps the printer has moved past
    last_message: str = ""
    seen: set = field(default_factory=set)
    error: str = ""
    before: dict = field(default_factory=dict)
    after: dict = field(default_factory=dict)
    save_pending: bool = False
    restart_started: float = 0.0
    restart_seen: bool = False
    cancelled: bool = False
    run_id: int = 0  # grows with every begin(): a thread of an older run must not touch a newer one
    unknown_reason: str = ""  # lost | restart | recovered
    completing: bool = False  # the summary is being read (after a restart)
    all_steps: bool = False  # OK_FULL_CALIBRATION printed "all chosen steps finished"
    finished: bool = False  # the run's final line was seen
    saving_seen: bool = False  # ... and it was the "saving" one: Klipper restarts right after it
    error_line: str = ""  # first "!!" line seen while the outcome was unknown

    @property
    def busy(self):
        return self.phase in BUSY_PHASES

    def toggle(self, key):
        if key in self.selected:
            self.selected.discard(key)
        else:
            self.selected.add(key)

    def begin(self, keys, command, now, wall=0.0):
        self.phase = RUNNING
        self.keys = ordered(keys)
        self.command = command
        self.started = now
        self.started_wall = wall
        self.ended = 0.0
        self.stage = None
        self.stage_started = now
        self.done_keys = set()
        self.last_message = ""
        self.seen = set()
        self.error = ""
        self.before = {}
        self.after = {}
        self.save_pending = False
        self.restart_started = 0.0
        self.restart_seen = False
        self.cancelled = False
        self.run_id += 1
        self.unknown_reason = ""
        self.finished = False
        self.saving_seen = False
        self.all_steps = False
        self.completing = False
        self.error_line = ""
        return self.run_id

    def reset(self):
        """Back to the selection list; the chosen steps stay chosen."""
        if not self.busy:
            self.phase = SELECT
            self.error = ""
            self.cancelled = False

    def note_stage(self, key, now):
        """The printer reports it is working on `key`: every earlier step of this run is finished."""
        if key not in self.keys:
            return False
        index = self.keys.index(key)
        if self.stage is not None and index < self.keys.index(self.stage):
            return False  # a late line about a step that is already behind us
        changed = key != self.stage
        if changed:
            self.done_keys.update(self.keys[:index])
            self.stage = key
            self.stage_started = now
        return changed

    def feed(self, kind, message, stamp, now):
        """Take a console line (kind: command | response).  Returns True when the screen should redraw."""
        text = str(message or "").strip()
        if not text or not self.busy or kind != "response":
            return False
        if stamp and stamp < self.started_wall - 1.0:
            return False
        marker = (round(float(stamp or 0.0), 3), text)
        if marker in self.seen:
            return False
        self.seen.add(marker)
        if len(self.seen) > 200:
            self.seen = set(sorted(self.seen)[-100:])
        body = re.sub(r"^(//|!!|echo:)\s*", "", text).strip()
        changed = False
        if is_all_steps_line(body):
            self.all_steps = True
        if is_finish_line(body) and (self.all_steps or len(self.keys) <= 1):
            self.finished = True  # a multi-step run must also have printed its own "all steps finished"
            self.saving_seen = self.saving_seen or is_saving_line(body)
        if text.startswith("!!") and not self.error_line and is_calibration_error(body):
            self.error_line = body
        key = parse_stage(body)
        if key is not None:
            changed = self.note_stage(key, now)
        if body and body != self.last_message:
            self.last_message = body
            changed = True
        return changed

    def fraction(self, now):
        """Rough progress 0..0.95 from the time estimates (never 1.0 before the printer is really done)."""
        total = total_minutes(self.keys) * 60.0
        if total <= 0:
            return 0.0
        elapsed = max(0.0, now - self.started)
        if self.stage is None:
            return min(0.95, elapsed / total)
        finished = sum(BY_KEY[key].minutes for key in self.done_keys) * 60.0
        current = min(max(0.0, now - self.stage_started), BY_KEY[self.stage].minutes * 60.0)
        return min(0.95, (finished + current) / total)
