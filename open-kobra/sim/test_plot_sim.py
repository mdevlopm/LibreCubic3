#!/usr/bin/env python3
"""Runs plotter-mode, runout, ACE-guard, E2E plot_convert and pause-timeout scenarios on the virtual Kobra 3.

    python3 open-kobra/sim/test_plot_sim.py [--tree DIR] [--keep DIR] [--mutate] [scenario ...]

Exit code 0: all passed, 1: a check failed, 77: printer files missing.
"""
import argparse, json, math, os, re, shutil, subprocess, sys, tempfile
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import test_start_sim as ts

# ------------------------------------------------------------------ helpers
def plot_gcode(strokes, lift=3.0, draw_f=3000, travel_f=9000, pause_mid=None, z_adjust_mid=None):
    """Build clean plotter G-code in Task A's exact output format."""
    lines = ["_OK_PLOT_START LIFT=%.3f" % lift, "G0 Z%.3f" % lift]
    for si, pts in enumerate(strokes):
        x0, y0 = pts[0]
        lines.append("G0 X%.3f Y%.3f F%d" % (x0, y0, travel_f))
        lines.append("G1 Z0 F1200")
        for pi, (x, y) in enumerate(pts[1:], 1):
            if z_adjust_mid and z_adjust_mid[:2] == (si, pi):
                lines.append("SET_GCODE_OFFSET Z_ADJUST=%.3f MOVE=1" % z_adjust_mid[2])
            lines.append("G1 X%.3f Y%.3f F%d" % (x, y, draw_f))
            if pause_mid == (si, pi):
                lines.append("PAUSE")
        lines.append("G0 Z%.3f" % lift)
    lines.append("_OK_PLOT_END")
    return "\n".join(lines) + "\n"

def expected_segments(strokes):
    segs = []
    for pts in strokes:
        for a, b in zip(pts, pts[1:]):
            segs.append((a, b))
    return segs

def pt_seg_dist(px, py, a, b):
    ax, ay = a; bx, by = b
    dx, dy = bx - ax, by - ay
    l2 = dx * dx + dy * dy
    if l2 < 1e-12:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / l2))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))

def bed_fn(sc):
    bz = sc.get("bed_z", 0.0)
    sx = sc.get("bed_sx", 0.0004)
    sy = sc.get("bed_sy", -0.0003)
    h = sc.get("bed_dome", 0.0)
    return lambda x, y: (bz + sx * (x - 127.0) + sy * (y - 127.0)
                         + h * math.cos(math.pi * (x - 127.0) / 250.0) * math.cos(math.pi * (y - 127.0) / 250.0))

def setup_script(ox=0.0, oy=0.0, lift=3.0, pen_z=25.0):
    """Exact command order of kobra-screen app_plotter.py."""
    dz = pen_z - 80.0
    jogs = []
    rem = dz
    while abs(rem) > 0.001:
        step = max(-10.0, min(10.0, rem))
        jogs.append("OK_PLOT_JOG Z=%g" % round(step, 3))
        rem -= step
    return [
        "OK_PLOT_MODE ENABLE=1 PEN=0 OFFSET_X=%.2f OFFSET_Y=%.2f LIFT=%.2f" % (ox, oy, lift),
        "OK_PLOT_HOME",
        "OK_PLOT_PEN FITTED=1",
        "OK_PLOT_GOTO_ZERO",
    ] + jogs + ["OK_PLOT_ZERO"]

# ------------------------------------------------------------------ geometry & E2E sources
SQ = [[(60.0, 60.0), (190.0, 60.0), (190.0, 190.0), (60.0, 190.0), (60.0, 60.0)],
      [(80.0, 80.0), (170.0, 170.0)]]
WIDE = [[(45.0, 45.0), (205.0, 45.0), (205.0, 205.0), (45.0, 205.0), (45.0, 45.0)],
        [(50.0, 125.0), (200.0, 125.0)]]
TWO_A = [[(70.0, 70.0), (180.0, 70.0), (180.0, 180.0)]]
TWO_B = [[(90.0, 90.0), (160.0, 160.0), (90.0, 160.0)]]

GCODETOOLS_SRC = """(Inkscape Gcodetools sample)
G21
G90
M3
G00 Z5.0
G00 X0.0 Y0.0
G01 Z-0.125 F600
G01 X40.0 Y0.0 F1500
G01 X40.0 Y30.0
G01 X0.0 Y30.0
G01 X0.0 Y0.0
G00 Z5.0
G00 X50.0 Y15.0
G01 Z-0.125 F600
G02 X80.0 Y15.0 I15.0 J0.0 F1500
G00 Z5.0
G00 X50.0 Y15.0
G01 Z-0.125 F600
G03 X80.0 Y15.0 I15.0 J0.0 F1500
G00 Z5.0
M5
M2
"""

LIGHTBURN_SRC = """G00 G17 G40 G21 G54
M4
G0 X10 Y10
G1 X70 Y10 S300 F3000
X70 Y50
X10 Y50
X10 Y10
S0
G0 X20 Y20
G1 X60 Y40 S300
S0
M5
"""

PAUSE_3D = """G28
M104 S210
TEMPERATURE_WAIT SENSOR=extruder MINIMUM=205
G1 X100 Y100 Z10 F6000
PAUSE
G1 X120 Y120 F3000
"""

def _convert_e2e(tree, base, tag, src_text, ox=20.0, oy=-15.0, lift=3.0, placement="center", rect=None):
    ks_dir = os.path.join(tree, "kobra-screen")
    if ks_dir not in sys.path:
        sys.path.insert(0, ks_dir)
    from kobra_screen import plot_convert
    src_p = os.path.join(base, tag + "_src.gcode")
    dst_p = os.path.join(base, tag + "_out.gcode")
    open(src_p, "w", encoding="utf8").write(src_text)
    area = plot_convert.plot_area((-19.5, -6.0), (278.5, 260.0), ox, oy)
    settings = {"lift": lift, "draw_speed": 50.0, "travel_speed": 150.0,
                "placement": placement, "offset_x": ox, "offset_y": oy}
    res = plot_convert.convert(src_p, dst_p, settings, area, rect)
    return open(dst_p, encoding="utf8").read(), res

SCENARIOS = {
    "plot_ok": dict(
        kind="plot", ox=0.0, oy=0.0, lift=3.0, pen_z=25.0, t_ext=180.0,
        strokes=SQ,
        files={"plotter-hazir/çizim 1.gcode": plot_gcode(SQ, lift=3.0)},
        script=setup_script(0.0, 0.0, 3.0, 25.0) + [
            "@TRY OK_PLOT_JOG Z=-30",
            "OK_PLOT_FRAME XMIN=60 YMIN=60 XMAX=190 YMAX=190",
            'SDCARD_PRINT_FILE FILENAME="plotter-hazir/çizim 1.gcode"',
        ],
    ),
    "plot_offset": dict(
        kind="plot", ox=20.0, oy=-15.0, lift=3.0, pen_z=22.0,
        bed_sx=0.002, bed_sy=-0.0015,
        strokes=WIDE,
        files={"plotter-hazir/off.gcode": plot_gcode(WIDE, lift=3.0)},
        script=setup_script(20.0, -15.0, 3.0, 22.0) + [
            "SDCARD_PRINT_FILE FILENAME=plotter-hazir/off.gcode",
        ],
    ),
    "plot_steep_bed": dict(
        kind="plot", ox=20.0, oy=-15.0, lift=3.0, pen_z=30.0,
        bed_sx=0.004, bed_sy=-0.003,
        strokes=WIDE,
        files={"plotter-hazir/steep.gcode": plot_gcode(WIDE, lift=3.0)},
        script=setup_script(20.0, -15.0, 3.0, 30.0) + [
            "SDCARD_PRINT_FILE FILENAME=plotter-hazir/steep.gcode",
        ],
    ),
    "plot_pause_down": dict(
        kind="plot_pause", ox=15.0, oy=-10.0, lift=3.0, pen_z=25.0,
        bed_sx=0.002, bed_sy=-0.0015,
        strokes=SQ,
        files={"plotter-hazir/pdown.gcode": plot_gcode(SQ, lift=3.0, pause_mid=(0, 2))},
        script=setup_script(15.0, -10.0, 3.0, 25.0) + [
            "SDCARD_PRINT_FILE FILENAME=plotter-hazir/pdown.gcode",
            "@SLEEP 700",
            "RESUME",
        ],
    ),
    "plot_pen_change": dict(
        kind="plot_pen_change", ox=20.0, oy=-15.0, lift=3.0, pen_z=25.0, pen_z_new=32.0,
        bed_sx=0.003, bed_sy=-0.002,
        strokes=SQ,
        files={"plotter-hazir/pchange.gcode": plot_gcode(SQ, lift=3.0, pause_mid=(0, 2))},
        script=setup_script(20.0, -15.0, 3.0, 25.0) + [
            "SDCARD_PRINT_FILE FILENAME=plotter-hazir/pchange.gcode",
            "OK_PLOT_PEN FITTED=1",
            "@TRY RESUME",
            "OK_PLOT_GOTO_ZERO",
            "OK_PLOT_JOG Z=-40",             # a pause parks the head at Z80
            "OK_PLOT_JOG Z=-8",
            "OK_PLOT_ZERO",
            "RESUME",
        ],
    ),
    "plot_cancel": dict(
        kind="plot_cancel", ox=10.0, oy=-10.0, lift=3.0, pen_z=25.0,
        strokes=SQ,
        files={"plotter-hazir/pcancel.gcode": plot_gcode(SQ, lift=3.0, pause_mid=(0, 1))},
        script=setup_script(10.0, -10.0, 3.0, 25.0) + [
            "SDCARD_PRINT_FILE FILENAME=plotter-hazir/pcancel.gcode",
            "CANCEL_PRINT",
        ],
    ),
    "plot_runout": dict(
        kind="plot_runout", ox=15.0, oy=-10.0, lift=3.0, pen_z=25.0,
        bed_sx=0.002, bed_sy=-0.0015, trigger_runout=0.6,
        strokes=SQ,
        files={"plotter-hazir/runout.gcode": plot_gcode(SQ, lift=3.0)},
        script=setup_script(15.0, -10.0, 3.0, 25.0) + [
            "@FILAMENT 1",
            "SDCARD_PRINT_FILE FILENAME=plotter-hazir/runout.gcode",
            "RESUME",
        ],
    ),
    "two_sheets": dict(
        kind="two_sheets", ox=15.0, oy=-10.0, lift=3.0, pen_z=26.0, z_adjust=-0.20,
        bed_sx=0.002, bed_sy=-0.0015,
        strokes_list=[TWO_A, TWO_B],
        files={
            "plotter-hazir/sheet1.gcode": plot_gcode(TWO_A, lift=3.0, z_adjust_mid=(0, 1, -0.20)),
            "plotter-hazir/sheet2.gcode": plot_gcode(TWO_B, lift=3.0),
        },
        script=setup_script(15.0, -10.0, 3.0, 26.0) + [
            "SDCARD_PRINT_FILE FILENAME=plotter-hazir/sheet1.gcode",
            "SDCARD_PRINT_FILE FILENAME=plotter-hazir/sheet2.gcode",
        ],
    ),
    "print_file_refused": dict(
        kind="print_file_refused",
        files={
            "a.gcode": ts.G(),
            "plotter-hazir/s.gcode": plot_gcode(TWO_A, lift=3.0),
        },
        script=[
            "@TRY SDCARD_PRINT_FILE FILENAME=plotter-hazir/s.gcode",
            "OK_PLOT_MODE ENABLE=1",
            "@TRY SDCARD_PRINT_FILE FILENAME=a.gcode",
            '@TRY SDCARD_PRINT_FILE FILENAME="plotter-hazir/../a.gcode"',
            "OK_PLOT_MODE ENABLE=0",
        ],
    ),
    "gnn_refused_with_pen": dict(
        kind="gnn_refused_with_pen",
        files={},
        script=[
            "OK_PLOT_MODE ENABLE=1",
            "OK_PLOT_HOME",
            "OK_PLOT_PEN FITTED=1",
            "@TRY G28",
            "@TRY G28 Z",
            "@TRY G28 FORCE=1",
            "@TRY LEVIQ",
            "@TRY LEVIQ_PREHEATING",
            "@TRY LEVIQ_WIPING",
            "@TRY LEVIQ_PROBE",
            "@TRY LEVIQ_AUTO_ZOFFSET",
            "@TRY G9111 bedTemp=60 extruderTemp=200",
            "@TRY BED_MESH_CALIBRATE",
            "@TRY OK_CAL_MESH",
            "@TRY OK_PLOT_HOME",
        ],
    ),
    "ace_refused_with_pen": dict(
        kind="ace_refused_with_pen",
        files={},
        script=[
            "OK_PLOT_MODE ENABLE=1",
            "G28",
            "OK_PLOT_JOG Z=60",
            "OK_PLOT_PEN FITTED=1",
            "@TRY T1",
            "@TRY ACE_CHANGE_TOOL TOOL=1",
            "@TRY ACE_CHANGE_TOOL TOOL=-1",
            "@TRY MOVE_HEAT_POS",
            "@TRY _OK_MOVE_HEAT_POS_EXEC",
            "@TRY MOVE_FLUSH_POS",
            "@TRY TO_THROW_POSITION",
            "@TRY _OK_TO_THROW_EXEC",
            "@TRY FLUSH_POOP",
            "@TRY CUT_TIP",
            "@TRY _OK_CUT_TIP_EXEC",
            "@TRY NOZZLE_WIPE_SEQUENCE",
            "@TRY LOAD_FILAMENT",
            "@TRY MOVE_END_POS",
            "@TRY PURGE_IN_CHUNKS PURGELENGTH=20",
            "@TRY PURGE_AND_POOP PURGELENGTH=20",
        ],
        **ts.ACE(0),
    ),
    "no_leviq_boot": dict(
        kind="no_leviq_boot",
        leviq=False,
        files={},
        script=[
            "OK_PLOT_MODE ENABLE=1 PEN=1",
            "@TRY G28",
            "OK_PLOT_MODE ENABLE=0 PEN=0",
        ],
    ),
    "unzeroed_refused": dict(
        kind="unzeroed_refused",
        files={"plotter-hazir/u.gcode": plot_gcode(TWO_A, lift=3.0)},
        script=[
            "OK_PLOT_MODE ENABLE=1",
            "OK_PLOT_HOME",
            "OK_PLOT_PEN FITTED=1",
            "SDCARD_PRINT_FILE FILENAME=plotter-hazir/u.gcode",
        ],
    ),
    "exit_then_print": dict(
        kind="exit_then_print", ox=15.0, oy=-10.0, lift=3.0, pen_z=24.0, z_adjust=-0.25,
        bed_sx=0.002, bed_sy=-0.0015,
        strokes=TWO_A,
        files={
            "plotter-hazir/d.gcode": plot_gcode(TWO_A, lift=3.0, z_adjust_mid=(0, 1, -0.25)),
            "a.gcode": ts.G(),
        },
        script=setup_script(15.0, -10.0, 3.0, 24.0) + [
            "SDCARD_PRINT_FILE FILENAME=plotter-hazir/d.gcode",
            "OK_PLOT_PEN FITTED=0",
            "OK_PLOT_MODE ENABLE=0",
            "@FILAMENT 1",
            "SDCARD_PRINT_FILE FILENAME=a.gcode",
        ],
    ),
    "e2e_gcodetools": dict(
        kind="e2e", e2e_tag="gcodetools", src=GCODETOOLS_SRC,
        ox=20.0, oy=-15.0, lift=3.0, pen_z=25.0,
        bed_sx=0.002, bed_sy=-0.0015,
        files={},
        script=[],
    ),
    "e2e_lightburn": dict(
        kind="e2e", e2e_tag="lightburn", src=LIGHTBURN_SRC,
        ox=20.0, oy=-15.0, lift=3.0, pen_z=25.0,
        bed_sx=0.002, bed_sy=-0.0015,
        files={},
        script=[],
    ),
    "pause_heater_off": dict(
        kind="pause_heater_off",
        files={"p3d.gcode": PAUSE_3D},
        script=[
            "SDCARD_PRINT_FILE FILENAME=p3d.gcode",
            "M104 S0",
            "@SLEEP 700",
            "CANCEL_PRINT",
        ],
    ),
    "pause_heater_hot": dict(
        kind="pause_heater_hot",
        files={"p3d.gcode": PAUSE_3D},
        script=[
            "SDCARD_PRINT_FILE FILENAME=p3d.gcode",
            "@SLEEP 700",
            "CANCEL_PRINT",
        ],
    ),
}

# -- persisted pen flag: every entry of "restarts" is a further klippy run on the same state file
PEN_ON = ["OK_PLOT_MODE ENABLE=1 PEN=0", "OK_PLOT_HOME", "OK_PLOT_PEN FITTED=1"]
NO_SCREEN = ["@TRY G28", "@TRY G28 Z", "@TRY G28.1", "@TRY _OK_PLOT_START", "@TRY LEVIQ",
             "@TRY SDCARD_PRINT_FILE FILENAME=a.gcode", "@TRY G9111 bedTemp=60 extruderTemp=200",
             "@TRY OK_PLOT_MODE ENABLE=0", "@TRY M104 S200"]
SCENARIOS.update({
    "restart_pen": dict(
        kind="restart_pen", filament=True, files={"a.gcode": ts.G()},
        script=PEN_ON,
        restarts=[NO_SCREEN + ["OK_PLOT_PEN FITTED=0", "G28"],
                  ["SDCARD_PRINT_FILE FILENAME=a.gcode"]],
    ),
    "restart_mode_pen": dict(
        kind="restart_mode_pen", files={},
        script=["OK_PLOT_MODE ENABLE=1 PEN=1"],
        restarts=[["@TRY G28", "OK_PLOT_MODE ENABLE=0 PEN=0"], ["G28"]],
    ),
    "state_corrupt_print": dict(
        kind="state_corrupt_print", filament=True, files={"a.gcode": ts.G()}, state_init='{"z_offset": ',
        script=["SDCARD_PRINT_FILE FILENAME=a.gcode"],
    ),
    "pen_file_corrupt": dict(
        kind="pen_file_corrupt", files={}, pen_init='{"plot_pen": 0, ',
        script=["@TRY G28", "OK_PLOT_PEN FITTED=0", "G28"],
        restarts=[["G28"]],
    ),
    "pen_file_empty": dict(
        kind="pen_file_corrupt", files={}, pen_init='',
        script=["@TRY G28", "OK_PLOT_PEN FITTED=0", "G28"],
        restarts=[["G28"]],
    ),
    "pen_state_unwritable": dict(
        kind="pen_state_unwritable", files={}, pen_blocked="write", why="could not be written",
        script=["@TRY OK_PLOT_PEN FITTED=1", "@TRY G28"],
    ),
    "pen_state_undeletable": dict(
        kind="pen_state_unwritable", files={}, pen_blocked="delete", why="could not be deleted",
        script=["@TRY G28", "@TRY OK_PLOT_PEN FITTED=0", "@TRY G28",
                "@TRY OK_PLOT_MODE ENABLE=0 PEN=0", "@TRY G28"],
    ),
    "exit_refused_with_pen": dict(
        kind="exit_refused_with_pen", files={},
        script=["OK_PLOT_MODE ENABLE=1 PEN=1", "@TRY OK_PLOT_MODE ENABLE=0", "@TRY G28",
                "OK_PLOT_PEN FITTED=0", "OK_PLOT_MODE ENABLE=0", "G28"],
    ),
    "probe_cmds_refused": dict(
        kind="probe_cmds_refused", files={},
        script=PEN_ON + [
            "@TRY PROBE_ACCURACY", "@TRY PROBE_CALIBRATE", "@TRY SHAPER_CALIBRATE",
            "@TRY TEST_RESONANCES AXIS=X", "@TRY G28.1", "@TRY G28.1 Z",
            "@TRY BASE_PROBE", "@TRY BASE_BED_MESH_CALIBRATE",
            "OK_PLOT_PEN FITTED=0", "PROBE_ACCURACY SAMPLES=2", "G28.1 Z",
        ],
    ),
    "heat_refused_in_mode": dict(
        kind="heat_refused_in_mode", files={},
        script=["OK_PLOT_MODE ENABLE=1"]
        + ["@TRY " + c for c in (
            "M104 S200", "M109 S200", "M140 S60", "M190 S60",
            "SET_HEATER_TEMPERATURE HEATER=extruder TARGET=200",
            "SET_HEATER_TEMPERATURE HEATER=heater_bed TARGET=60",
            "PID_CALIBRATE HEATER=extruder TARGET=200")]
        + ["M104 S0", "M109 S0", "M140 S0", "M190 S0",
           "SET_HEATER_TEMPERATURE HEATER=extruder TARGET=0",
           "SET_HEATER_TEMPERATURE HEATER=heater_bed",
           "OK_PLOT_MODE ENABLE=0",
           "M104 S200", "M140 S60", "@SLEEP 2",
           "SET_HEATER_TEMPERATURE HEATER=extruder TARGET=210", "@SLEEP 2", "M104 S0", "M140 S0"],
    ),
})

def _paused_plot(name, after, **k):
    f = "plotter-hazir/%s.gcode" % name
    return dict(dict(ox=15.0, oy=-10.0, lift=3.0, pen_z=25.0, bed_sx=0.002, bed_sy=-0.0015, strokes=SQ,
                     files={f: plot_gcode(SQ, lift=3.0, pause_mid=(0, 2))},
                     script=setup_script(15.0, -10.0, 3.0, 25.0) + ["SDCARD_PRINT_FILE FILENAME=" + f] + after), **k)

SCENARIOS.update({
    "pause_z_adjust": _paused_plot("adj", ["SET_GCODE_OFFSET Z_ADJUST=-0.2 MOVE=1", "RESUME"],
                                   kind="plot_adjust", delta=-0.2),
    "pause_offset_reset": _paused_plot("rst", ["SET_GCODE_OFFSET Z=0 MOVE=0", "RESUME"],
                                       kind="plot_adjust", delta=0.0),
    "pause_new_zero": _paused_plot("nz", [
        "OK_PLOT_PEN FITTED=1", "OK_PLOT_GOTO_ZERO", "OK_PLOT_JOG Z=-40", "OK_PLOT_JOG Z=-10",
        "OK_PLOT_JOG Z=-4", "OK_PLOT_ZERO", "SET_GCODE_OFFSET Z_ADJUST=-0.1 MOVE=1", "RESUME"],
        kind="plot_adjust", delta=-0.1, pen_z_new=26.0),
    "pause_adjust_cancel": _paused_plot("adjc", ["SET_GCODE_OFFSET Z_ADJUST=-0.2 MOVE=1", "CANCEL_PRINT"],
                                        kind="plot_adjust_cancel", delta=-0.2),
})

# -- pen offset measurement: ox/oy are the REAL pen offset, Klipper starts with 0/0 stored
REAL_OX, REAL_OY = 52.4, -61.8
ZERO_AGAIN = setup_script()[3:]                     # GOTO_ZERO, jogs from Z80, OK_PLOT_ZERO
MEASURE_FIRST = ["OK_PLOT_MARK", "@VARS", "OK_PLOT_PEN FITTED=0", "OK_PLOT_MEASURE_GOTO", "OK_PLOT_MEASURE_DOWN",
                 ] + ["OK_PLOT_NUDGE X=10 Y=-10"] * 5 + ["OK_PLOT_NUDGE X=2.4 Y=-10", "OK_PLOT_NUDGE Y=-1.8",
                 "OK_PLOT_MEASURE_SAVE", "@VARS"]
MEASURE_AGAIN = ["OK_PLOT_MARK", "OK_PLOT_PEN FITTED=0", "OK_PLOT_MEASURE_GOTO", "OK_PLOT_MEASURE_DOWN",
                 "OK_PLOT_MEASURE_SAVE", "@VARS"]
NEW_MARK = ["OK_PLOT_PEN FITTED=1"] + ZERO_AGAIN + ["OK_PLOT_MARK", "OK_PLOT_PEN FITTED=0"]
MEASURE_CMDS = ["OK_PLOT_MEASURE_GOTO", "OK_PLOT_MEASURE_DOWN", "OK_PLOT_NUDGE X=1", "OK_PLOT_MEASURE_SAVE"]

# every edge, a diagonal, and strokes that start, stay and end where the head presses the cutter lever (pen X < 48)
REACH = [[(33.0, 0.0), (250.0, 0.0), (250.0, 204.0), (33.0, 204.0), (33.0, 0.0)], [(250.0, 0.0), (33.0, 204.0)],
         [(35.0, 60.0), (45.0, 80.0), (34.0, 100.0)], [(120.0, 90.0), (40.0, 95.0)], [(36.0, 150.0), (60.0, 150.0)]]
REACH_SRC = "G21\nG90\nG0 Z5\n" + "".join(
    "G0 X%g Y%g\nG1 Z-1 F600\n" % s[0] + "".join("G1 X%g Y%g F3000\n" % p for p in s[1:]) + "G0 Z5\n" + ("M0\n" if i == 2 else "")
    for i, s in enumerate(REACH))
LEVER = [[(40.0, 40.0), (120.0, 40.0), (120.0, 90.0), (40.0, 90.0), (40.0, 40.0)]]
LEVER_SRC = "G21\nG90\nG0 Z5\nG0 X40 Y40\nG1 Z-1 F600\nG1 X120 F3000\nG1 Y90\nG1 X40\nG1 Y40\nG0 Z5\n"
# writable area 100 x 60 mm turned by 9 degrees around X95 Y80, its left corners in the cutter lever zone
AREA_RECT = (95.0, 80.0, 100.0, 60.0, 9.0)
AREA_SRC = [[(0.0, 0.0), (200.0, 0.0), (200.0, 100.0), (0.0, 100.0), (0.0, 0.0)], [(200.0, 0.0), (0.0, 100.0)]]
def _area_pt(x, y):          # 200 x 100 source -> scale 0.5, middle on the middle, turned
    u, v, c, s = (x - 100.0) * 0.5, (y - 50.0) * 0.5, math.cos(math.radians(9)), math.sin(math.radians(9))
    return 95.0 + c * u - s * v, 80.0 + s * u + c * v
# (parameters, nozzle X/Y it must end at)
AREA_HOVERS = [("X=-3 Y=61", (-3.0, 61.0)), ("DX=-50", (-15.0, 61.0)), ("DY=-50", (-15.0, 56.0)), ("DX=10", (-5.0, 56.0)),
               ("X=400 Y=400", (202.0, 260.0)), ("X=-400", (-15.0, 260.0)), ("X=100 Y=100", (100.0, 100.0))]
def _cut(name, **k):
    f = "plotter-hazir/%s.gcode" % name
    return dict(dict(kind="cut", ox=48.0, oy=-56.0, lift=3.0, pen_z=40.0, strokes=LEVER, convert={f: LEVER_SRC},
                     script=["OK_PLOT_MODE ENABLE=1 PEN=0 OFFSET_X=48 OFFSET_Y=-56 LIFT=3", "OK_PLOT_HOME",
                             "@TRY M104 S200", "@TRY M109 S200"]
                     + setup_script(48.0, -56.0, 3.0, 40.0)[2:] + ["SDCARD_PRINT_FILE FILENAME=" + f]), **k)

SCENARIOS.update({
    "offset_measure": dict(
        kind="offset_measure", ox=REAL_OX, oy=REAL_OY, lift=3.0, pen_z=25.0,
        bed_sx=0.002, bed_sy=-0.0015, strokes=SQ,
        files={"plotter-hazir/m.gcode": plot_gcode(SQ, lift=3.0)},
        script=setup_script() + MEASURE_FIRST + ["OK_PLOT_PEN FITTED=1"] + ZERO_AGAIN
        + ["SDCARD_PRINT_FILE FILENAME=plotter-hazir/m.gcode"] + MEASURE_AGAIN,
    ),
    # the pen holder of kobra3-toolhead-mod drawn to every edge it may reach, then one step past each edge
    "reach_limits": dict(
        kind="reach_limits", ox=48.0, oy=-56.0, lift=3.0, pen_z=40.0, bed_sx=0.003, bed_sy=0.003,
        strokes=REACH, convert={"plotter-hazir/r.gcode": REACH_SRC},
        script=setup_script(48.0, -56.0, 3.0, 40.0) + [
            "OK_PLOT_FRAME XMIN=33 YMIN=0 XMAX=250 YMAX=204", "SDCARD_PRINT_FILE FILENAME=plotter-hazir/r.gcode", "RESUME"]
        + ["@TRY %s XMIN=%s YMIN=%s XMAX=%s YMAX=%s" % (c, x0, y0, x1, y1) for c in ("OK_PLOT_FRAME", "_OK_PLOT_START LIFT=3")
           for x0, y0, x1, y1 in ((32, 0, 250, 204), (33, -1, 250, 204), (33, 0, 251, 204), (33, 0, 250, 205))],
    ),
    # the four corners shown with the pen, then a drawing too big for them: fitted, turned, framed and drawn there
    "area_fit": dict(
        kind="area_fit", ox=48.0, oy=-56.0, lift=3.0, pen_z=40.0, bed_sx=0.003, bed_sy=0.003, hovers=AREA_HOVERS,
        strokes=[[_area_pt(x, y) for x, y in s] for s in AREA_SRC],
        convert={"plotter-hazir/ar.gcode": "G21\nG90\nG0 Z5\n" + "".join(
            "G0 X%g Y%g\nG1 Z-1 F600\n" % s[0] + "".join("G1 X%g Y%g F3000\n" % p for p in s[1:]) + "G0 Z5\n"
            for s in AREA_SRC)},
        rect=AREA_RECT,
        script=setup_script(48.0, -56.0, 3.0, 40.0) + ["OK_PLOT_HOVER " + h[0] for h in AREA_HOVERS]
        + ["OK_PLOT_FRAME " + " ".join("X%d=%.2f Y%d=%.2f" % (i, p[0], i, p[1]) for i, p in enumerate(
            (_area_pt(0, 0), _area_pt(200, 0), _area_pt(200, 100), _area_pt(0, 100)), 1)),
           "SDCARD_PRINT_FILE FILENAME=plotter-hazir/ar.gcode",
           "@TRY OK_PLOT_FRAME X1=60 Y1=20 X2=251 Y2=20 X3=200 Y3=90 X4=60 Y4=90", "@TRY OK_PLOT_HOVER X=nan",
           "OK_PLOT_PEN FITTED=0", "@TRY OK_PLOT_HOVER DX=1", "OK_PLOT_PEN FITTED=1", "@TRY OK_PLOT_HOVER DX=1"],
    ),
    # PAUSE in the middle of a line with the cutter lever pressed, then RESUME back into it
    "lever_pause": dict(
        kind="reach_limits", ox=48.0, oy=-56.0, lift=3.0, pen_z=40.0, tries=0,
        strokes=LEVER, convert={"plotter-hazir/lp.gcode": LEVER_SRC}, pause_after="G1 X40.000 Y90.000",
        script=setup_script(48.0, -56.0, 3.0, 40.0) + ["SDCARD_PRINT_FILE FILENAME=plotter-hazir/lp.gcode", "RESUME"],
    ),
    # filament in the head: OK_PLOT_HOME cuts it cold, moves it nowhere, and the pen may press the lever afterwards
    "cut_ace": _cut("ua", **ts.ACE(2)),
    "cut_ace_off": _cut("uo", **dict(ts.ACE(2), ace_off=True)),
    "cut_external": _cut("ue", filament=True),
    "cut_hot_start": _cut("uh", filament=True, t_ext=215.0),
    "cut_then_print": dict(kind="cut_then_print", files={"a.gcode": ts.G()}, script=[
        "OK_PLOT_MODE ENABLE=1 PEN=0", "OK_PLOT_HOME", "OK_PLOT_MODE ENABLE=0",
        "SDCARD_PRINT_FILE FILENAME=a.gcode"], **ts.ACE(0)),
    "lever_refused_filament": dict(
        kind="lever_refused_filament",
        script=setup_script(48.0, -56.0, 3.0, 40.0)[:1] + ["G28", "BED_MESH_CALIBRATE PROFILE=plotter", "OK_PLOT_JOG Z=60"]
        + setup_script(48.0, -56.0, 3.0, 40.0)[2:] + [
            "@FILAMENT 1", "@TRY OK_PLOT_FRAME XMIN=47 YMIN=20 XMAX=200 YMAX=200",
            "@TRY _OK_PLOT_START LIFT=3 XMIN=47 YMIN=20 XMAX=200 YMAX=200",
            "OK_PLOT_FRAME XMIN=48 YMIN=20 XMAX=200 YMAX=200"],
    ),
    "measure_refused_with_pen": dict(
        kind="measure_refused_with_pen", files={},
        script=setup_script() + ["OK_PLOT_MARK"] + ["@TRY " + c for c in MEASURE_CMDS] + ["@VARS"],
    ),
    "measure_refit_low": dict(
        kind="measure_refit_low", files={},
        # measurement abandoned with the nozzle 2 mm over the table, then a pen is fitted again
        script=setup_script() + ["OK_PLOT_MARK", "OK_PLOT_PEN FITTED=0", "OK_PLOT_MEASURE_GOTO",
                                 "OK_PLOT_MEASURE_DOWN", "OK_PLOT_NUDGE X=10 Y=10",
                                 "OK_PLOT_PEN FITTED=1", "OK_PLOT_GOTO_ZERO"],
    ),
    "measure_invalid": dict(
        kind="measure_invalid", files={},
        script=["OK_PLOT_MODE ENABLE=1 PEN=0", "OK_PLOT_HOME", "@TRY OK_PLOT_MEASURE_GOTO", "@TRY OK_PLOT_MARK",
                "OK_PLOT_PEN FITTED=1", "@TRY OK_PLOT_MARK"] + ZERO_AGAIN
        + ["OK_PLOT_MARK", "@VARS", "OK_PLOT_PEN FITTED=0",
           "@TRY OK_PLOT_MEASURE_DOWN", "@TRY OK_PLOT_NUDGE X=10.5", "@TRY OK_PLOT_NUDGE Y=-11",
           "@TRY OK_PLOT_NUDGE X=nan", "OK_PLOT_MEASURE_GOTO"] + ["OK_PLOT_NUDGE X=10"] * 10
        + ["@TRY OK_PLOT_NUDGE X=0.1", "@TRY OK_PLOT_MEASURE_SAVE",
           "G28", "@VARS"] + ["@TRY " + c for c in MEASURE_CMDS]
        + ["OK_PLOT_HOME"] + NEW_MARK + ["M84", "@VARS"] + ["@TRY " + c for c in MEASURE_CMDS]
        + ["OK_PLOT_HOME"] + NEW_MARK + ["OK_PLOT_HOME", "@VARS"]
        + NEW_MARK + ["OK_PLOT_MODE ENABLE=0", "@VARS"],
    ),
})

# 5x5 mesh on a 0.3 mm dome. Klipper's own bicubic interpolation of 25 samples of this surface is off by
# 0.030 mm (peak to peak) over the drawn area, and Z only follows it in split_delta_z = 0.0125 mm steps.
CURVE_LIMIT = 0.045
CURVE = WIDE + [[(45.0, 45.0), (205.0, 205.0)]]
for _name, _patch in (("plot_curved_bed", None), ("plot_curved_bed_nomesh", ("ZFADE=-1000", "ZFADE=0"))):
    SCENARIOS[_name] = dict(
        kind="plot_curved", ox=20.0, oy=-15.0, lift=3.0, pen_z=25.0,
        bed_sx=0.001, bed_sy=-0.001, bed_dome=0.3, strokes=CURVE, cfg_patch=_patch,
        files={"plotter-hazir/curve.gcode": plot_gcode(CURVE, lift=3.0)},
        script=setup_script(20.0, -15.0) + ["SDCARD_PRINT_FILE FILENAME=plotter-hazir/curve.gcode"],
    )

# ------------------------------------------------------------------ runner
def run_one(name, sc, tree, base, K, cfg_override=None):
    W = os.path.join(base, name); os.makedirs(W + "/gcodes", exist_ok=True)
    sc = dict(sc)
    sc_patch = sc.get("cfg_patch")
    files = dict(sc.get("files", {}))
    script = list(sc.get("script", []))
    if sc["kind"] == "e2e":
        gcode_txt, res = _convert_e2e(tree, W, sc["e2e_tag"], sc["src"], sc["ox"], sc["oy"], sc["lift"])
        rel = "plotter-hazir/%s.gcode" % sc["e2e_tag"]
        files[rel] = gcode_txt
        pmin, pmax = res["min"], res["max"]
        script = setup_script(sc["ox"], sc["oy"], sc["lift"], sc["pen_z"]) + [
            "OK_PLOT_FRAME XMIN=%.2f YMIN=%.2f XMAX=%.2f YMAX=%.2f" % (pmin[0], pmin[1], pmax[0], pmax[1]),
            'SDCARD_PRINT_FILE FILENAME="%s"' % rel,
        ]
    for rel, src in sc.get("convert", {}).items():
        text, _ = _convert_e2e(tree, W, "conv", src, sc["ox"], sc["oy"], sc["lift"], placement="center" if sc.get("rect") else "file", rect=sc.get("rect"))
        if sc.get("pause_after"):
            i = text.index("\n", text.index(sc["pause_after"])) + 1
            text = text[:i] + "PAUSE\n" + text[i:]
        files[rel] = text
    skip = ("rect", "hovers", "convert", "pause_after", "tries", "ace_off", "kind", "files", "ox", "oy", "lift", "pen_z", "pen_z_new", "z_adjust",
            "strokes", "strokes_list", "ace", "sv", "leviq", "e2e_tag", "src",
            "restarts", "state_init", "pen_init", "pen_blocked", "why", "delta", "cfg_patch")
    job = {k: v for k, v in sc.items() if k not in skip}
    job["script"] = script = (["SET_PIN PIN=ACE_Pro VALUE=0"] if sc.get("ace_off") else []) + script
    job.setdefault("filament", False)               # OK_PLOT_HOME would cut it: only where that is the point
    def cp(src, dst=None):
        s = open(src, encoding="utf8").read()
        for a, b in (("/useremain/app/gk/gcodes/", W + "/gcodes"), ("~/printer_data/config", W), ("/useremain/home/rinkhals/printer_data/config", W)):
            s = s.replace(a, b)
        open(os.path.join(W, dst or os.path.basename(src)), "w", encoding="utf8").write(s)
    for f in ("mainsail.cfg", "printer_generic_macros.cfg", "ace_macros_generic.cfg", "ace_K3.cfg"):
        cp(ts.REF + "/" + f)
    if sc.get("leviq", True):
        cp(tree + "/leviq3-klipper/leviq3.cfg")
    homing_src = cfg_override or (tree + "/open-kobra/config/open_kobra_homing.cfg")
    cp(homing_src, "open_kobra_homing.cfg")
    if sc_patch:
        p = W + "/open_kobra_homing.cfg"
        text = open(p, encoding="utf8").read()
        assert sc_patch[0] in text
        open(p, "w", encoding="utf8").write(text.replace(*sc_patch))
    cp(ts.REF + "/printer.klipper_K3.cfg", "printer.cfg")
    s = open(W + "/printer.cfg", encoding="utf8").read(); m = re.search(r"(?m)^#\*#", s); cut = m.start() if m else len(s)
    inc = "\n" + ("[include ace_K3.cfg]\n" if sc.get("ace") else "") + ("[include leviq3.cfg]\n" if sc.get("leviq", True) else "") + "[include open_kobra_homing.cfg]\n"
    open(W + "/printer.cfg", "w", encoding="utf8").write(s[:cut] + inc + s[cut:])
    open(W + "/saved_variables.cfg", "w").write(sc.get("sv", "[Variables]\n"))
    for n, t in files.items():
        p = os.path.join(W, "gcodes", n)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        open(p, "w", encoding="utf8").write(t)
    state, pen = W + "/leviq3_state.json", W + "/leviq3_plot_pen.json"
    for p in (state, pen, pen + ".tmp"):
        if os.path.isdir(p):
            shutil.rmtree(p)
        elif os.path.exists(p):
            os.remove(p)
    if "state_init" in sc:
        open(state, "w").write(sc["state_init"])
    if "pen_init" in sc:
        open(pen, "w").write(sc["pen_init"])
    if sc.get("pen_blocked") == "write":
        os.makedirs(pen + ".tmp")               # the atomic write cannot create its file
    elif sc.get("pen_blocked") == "delete":
        os.makedirs(pen + "/x")                 # exists, and unlink fails
    job.update(work=W, cfg=W + "/printer.cfg", klippy=K, dict=HERE + "/k3.dict")
    cmd = [ts.QEMU, "-L", ts.PYROOT, "-E", "LD_LIBRARY_PATH=%s/lib:%s/usr/lib" % (ts.PYROOT, ts.PYROOT),
           "-E", "PYTHONHOME=" + ts.PYROOT + "/usr", "-E", "PYTHONPYCACHEPREFIX=" + base + "/_pyc",
           "-E", "PYTHONPATH=" + ts.VK + "/lib/python3.11/site-packages:" + HERE,
           ts.PYROOT + "/usr/bin/python3.11", HERE + "/sim_klippy.py", W + "/job.json"]
    events = []
    for run, lines in enumerate([script] + sc.get("restarts", [])):
        if run:
            events.append(dict(k="restart", t=0, m=[]))
        job["script"] = lines
        json.dump(job, open(W + "/job.json", "w"))
        if os.path.exists(W + "/events.json"):
            os.remove(W + "/events.json")
        r = subprocess.run(cmd, env={k: v for k, v in os.environ.items() if not k.startswith("PYTHON")},
                           capture_output=True, text=True, timeout=240)
        if not os.path.exists(W + "/events.json"):
            raise RuntimeError("klippy did not finish: " + r.stderr[-800:])
        events += json.load(open(W + "/events.json"))
        events.append(dict(k="penfile", t=0, m=[], exists=os.path.lexists(pen)))
    return events

# ------------------------------------------------------------------ behavioral checks
def check_no_heat_no_e(ev, bad, start_idx=0, end_idx=None):
    sub = ev[start_idx:end_idx]
    for x in sub:
        if x["k"] == "T":
            if x.get("et_", 0) > 0:
                bad.append("extruder target nonzero in plotter mode: %.1f" % x["et_"])
            if x.get("bt_", 0) > 0:
                bad.append("bed target nonzero in plotter mode: %.1f" % x["bt_"])
        elif x["k"] == "mv":
            if abs(x["b"][3] - x["a"][3]) > 1e-6:
                bad.append("extruder moved in plotter mode: dE=%.4f" % (x["b"][3] - x["a"][3]))
            if x["b"][0] > 278.51 or x["b"][0] < -19.51 or x["b"][1] > 260.01 or x["b"][1] < -6.01:
                bad.append("move outside physical axes: %s" % x["b"][:2])

def check_draw_phase(mvs, ox, oy, lift, pen_z, bfn, strokes, bad, N, tag="", allow_z_shift=0.0, max_spread=0.03):
    """Measure physical pen-tip kinematics for every motion segment during a plot."""
    draw_clear = []
    travel_clear = []
    drawn_len = 0.0
    segs = expected_segments(strokes)
    reached = [False] * len(segs)
    for m in mvs:
        ax, ay, az = m["a"][:3]; bx, by, bz = m["b"][:3]
        if max(ax, bx) > 250.01 and max(ax + ox, bx + ox) <= 250.01:
            bad.append("%smove entered chute side X=%.2f" % (tag, max(ax, bx)))
        if min(ax, bx) < -15.01:
            bad.append("%smove past the cutter position X=%.2f" % (tag, min(ax, bx)))
        xy = math.hypot(bx - ax, by - ay)
        if xy < 1e-4:
            continue
        pa = (ax + ox, ay + oy); pb = (bx + ox, by + oy)
        ca = (az - pen_z) - bfn(*pa)
        cb = (bz - pen_z) - bfn(*pb)
        cmin = min(ca, cb); cmax = max(ca, cb)
        if cmax <= 0.15 + abs(allow_z_shift):
            draw_clear.extend([ca, cb])
            if not allow_z_shift:
                if cmin < -0.03:
                    bad.append("%spen dug into bed: %.4f mm at %s" % (tag, cmin, pb))
                if cmax > 0.03:
                    bad.append("%spen too high while drawing: %.4f mm at %s" % (tag, cmax, pb))
            drawn_len += xy
            best_i = min(range(len(segs)), key=lambda i: max(pt_seg_dist(pa[0], pa[1], *segs[i]),
                                                              pt_seg_dist(pb[0], pb[1], *segs[i])))
            err = max(pt_seg_dist(pa[0], pa[1], *segs[best_i]), pt_seg_dist(pb[0], pb[1], *segs[best_i]))
            if err > 0.015:
                bad.append("%spen drew off expected path by %.3f mm at %s->%s" % (tag, err, pa, pb))
            else:
                reached[best_i] = True
        else:
            travel_clear.extend([ca, cb])
            if cmin < lift - 0.05 - abs(allow_z_shift):
                bad.append("%stravel move too low: clearance=%.3f mm (want >= %.2f)" % (tag, cmin, lift - 0.05))
    if not draw_clear:
        bad.append("%sno pen-down drawing moves recorded" % tag)
    elif not allow_z_shift:
        spread = max(draw_clear) - min(draw_clear)
        N[tag + "spread"] = round(spread, 4)
        if spread > max_spread:
            bad.append("%spen Z spread over sloped bed %.4f mm > %.2f mm" % (tag, spread, max_spread))
    if not travel_clear:
        bad.append("%sno pen-up travel moves recorded" % tag)
    else:
        N[tag + "min_travel"] = round(min(travel_clear), 3)
    exp_len = sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in segs)
    N[tag + "draw_mm"] = round(drawn_len, 2)
    if abs(drawn_len - exp_len) > 0.05:
        bad.append("%sdrawn length %.2f mm != expected %.2f mm" % (tag, drawn_len, exp_len))
    if not all(reached):
        bad.append("%snot all expected segments were drawn: %s" % (tag, reached))

def check_e2e_geometry(tag, mvs, ox, oy, lift, pen_z, bfn, bad, N):
    """Compare executed pen-tip path against geometry computed independently from source coordinates."""
    if tag == "gcodetools":
        # Source bbox [0..80] x [0..30] on X145 (A4 at the right edge), Y [0..235] -> shift (+105, +102.5)
        rect = [((105.0, 102.5), (145.0, 102.5)), ((145.0, 102.5), (145.0, 132.5)),
                ((145.0, 132.5), (105.0, 132.5)), ((105.0, 132.5), (105.0, 102.5))]
        cx, cy, rad = 170.0, 117.5, 15.0
        dist_fn = lambda x, y: min(min(pt_seg_dist(x, y, a, b) for a, b in rect),
                                   abs(math.hypot(x - cx, y - cy) - rad))
        exp_len = 2.0 * (40.0 + 30.0) + 2.0 * math.pi * rad
        len_tol = 1.0
    else:
        # Source bbox [10..70] x [10..50] on X145, Y [0..235] -> shift (+105, +87.5)
        segs = [((115.0, 97.5), (175.0, 97.5)), ((175.0, 97.5), (175.0, 137.5)),
                ((175.0, 137.5), (115.0, 137.5)), ((115.0, 137.5), (115.0, 97.5)),
                ((125.0, 107.5), (165.0, 127.5))]
        dist_fn = lambda x, y: min(pt_seg_dist(x, y, a, b) for a, b in segs)
        exp_len = 2.0 * (60.0 + 40.0) + math.hypot(40.0, 20.0)
        len_tol = 0.5
    draw_clear = []; travel_clear = []; max_err = 0.0; drawn_len = 0.0
    for m in mvs:
        ax, ay, az = m["a"][:3]; bx, by, bz = m["b"][:3]
        xy = math.hypot(bx - ax, by - ay)
        if xy < 1e-4:
            continue
        pa = (ax + ox, ay + oy); pb = (bx + ox, by + oy)
        ca = (az - pen_z) - bfn(*pa); cb = (bz - pen_z) - bfn(*pb)
        if max(ca, cb) <= 0.15:
            draw_clear.extend([ca, cb])
            drawn_len += xy
            for px, py in (pa, pb, ((pa[0] + pb[0]) / 2.0, (pa[1] + pb[1]) / 2.0)):
                e = dist_fn(px, py)
                if e > max_err:
                    max_err = e
                if e > 0.1:
                    bad.append("e2e_%s pen-down off analytical path by %.3f mm at (%.2f,%.2f)" % (tag, e, px, py))
        else:
            travel_clear.extend([ca, cb])
            if min(ca, cb) < lift - 0.05:
                bad.append("e2e_%s travel move too low: %.3f mm" % (tag, min(ca, cb)))
    if not draw_clear:
        bad.append("e2e_%s no drawing moves" % tag)
    else:
        spread = max(draw_clear) - min(draw_clear)
        N["spread"] = round(spread, 4)
        if spread > 0.03:
            bad.append("e2e_%s pen Z spread %.4f > 0.03" % (tag, spread))
    if not travel_clear:
        bad.append("e2e_%s no travel moves" % tag)
    N["max_err"] = round(max_err, 4)
    N["draw_mm"] = round(drawn_len, 2)
    if abs(drawn_len - exp_len) > len_tol:
        bad.append("e2e_%s drawn %.2f mm != expected %.2f mm" % (tag, drawn_len, exp_len))

def slice_plot_runs(ev):
    starts = [i for i, x in enumerate(ev) if x["k"] == "macro" and x["n"] == "_OK_PLOT_START"]
    ends = [i for i, x in enumerate(ev) if x["k"] == "macro" and x["n"] == "_OK_PLOT_END"]
    out = []
    for s in starts:
        e = next((j for j in ends if j > s), len(ev))
        pres = next((j for j in range(e, len(ev)) if ev[j]["k"] == "macro" and ev[j]["n"] == "OK_PLOT_PRESENT"), e)
        out.append((s, pres))
    return out

def pen_lengths_at_zero(ev, bfn, ox, oy):
    out = []
    for i, x in enumerate(ev):
        if x["k"] == "macro" and x["n"] == "OK_PLOT_ZERO":
            mv = next((ev[j] for j in range(i - 1, -1, -1) if ev[j]["k"] == "mv"), None)
            if mv is not None:
                bx, by, bz = mv["b"][:3]
                out.append(bz - bfn(bx + ox, by + oy))
    return out

def check_pause_lift_before_xy(ev, pause_idx, pen_z, bfn, ox, oy, bad):
    lifted = False
    for x in ev[pause_idx:]:
        if x["k"] == "macro" and x["n"] in ("RESUME", "_OK_PLOT_RESUME", "CANCEL_PRINT", "_OK_PLOT_CANCEL"):
            break
        if x["k"] != "mv":
            continue
        ax, ay, az = x["a"][:3]; bx, by, bz = x["b"][:3]
        xy = math.hypot(bx - ax, by - ay)
        if xy < 1e-4 and bz > az + 0.1:
            clr = (bz - pen_z) - bfn(bx + ox, by + oy)
            if clr >= 19.9:
                lifted = True
        elif xy >= 1e-4:
            clr = min((az - pen_z) - bfn(ax + ox, ay + oy), (bz - pen_z) - bfn(bx + ox, by + oy))
            if not lifted or clr < 19.9:
                bad.append("PAUSE moved XY before pen lifted >=20mm (clearance=%.2f)" % clr)
            if max(ax, bx) > 250.01:
                bad.append("PAUSE moved X toward chute: %.1f" % max(ax, bx))
            if min(ax, bx) < -19.5:
                bad.append("PAUSE moved X toward cutter: %.1f" % min(ax, bx))
    if not lifted:
        bad.append("PAUSE never lifted pen >= 20 mm")

def check(name, ev, sc):
    bad = []; N = {}
    end = [x for x in ev if x["k"] == "end"]
    errs = [x for x in ev if x["k"] == "error"]
    kind = sc["kind"]
    bfn = bed_fn(sc)

    if kind in ("plot", "plot_pause", "plot_runout"):
        if not end or not end[0]["ok"]:
            return ["simulation failed: " + str([x["s"] for x in errs])], N
        check_no_heat_no_e(ev, bad)
        Ls = pen_lengths_at_zero(ev, bfn, sc["ox"], sc["oy"])
        if not Ls:
            return ["OK_PLOT_ZERO never ran"], N
        L = Ls[0]
        if abs(end[0]["plot"]["pen_z"] - sc["pen_z"]) > 0.02:
            bad.append("pen_z=%.3f != expected %.3f" % (end[0]["plot"]["pen_z"], sc["pen_z"]))
        runs = slice_plot_runs(ev)
        if len(runs) != 1:
            bad.append("expected 1 plot run, got %d" % len(runs))
        else:
            s, e = runs[0]
            if kind in ("plot_pause", "plot_runout"):
                if kind == "plot_runout" and not any(x["k"] == "runout" for x in ev):
                    bad.append("runout sensor never triggered")
                p_idx = next((i for i in range(s, e) if ev[i]["k"] == "macro" and ev[i]["n"] == "PAUSE"), None)
                p_pres = next((i for i in range(p_idx, e) if ev[i]["k"] == "macro" and ev[i]["n"] == "OK_PLOT_PRESENT"), p_idx) if p_idx else None
                r_idx = next((i for i in range(s, e) if ev[i]["k"] == "macro" and ev[i]["n"] == "RESUME"), None)
                if p_idx is None or r_idx is None:
                    bad.append("missing PAUSE or RESUME macro")
                else:
                    check_pause_lift_before_xy(ev, p_pres, L, bfn, sc["ox"], sc["oy"], bad)
                    mvs_draw = [x for x in ev[s:p_pres] if x["k"] == "mv"] + [x for x in ev[r_idx:e] if x["k"] == "mv"]
                    check_draw_phase(mvs_draw, sc["ox"], sc["oy"], sc["lift"], L, bfn, sc["strokes"], bad, N)
            else:
                mvs_draw = [x for x in ev[s:e] if x["k"] == "mv"]
                check_draw_phase(mvs_draw, sc["ox"], sc["oy"], sc["lift"], L, bfn, sc["strokes"], bad, N)
        if name == "plot_ok":
            probes = [x for x in ev if x["k"] == "probe"]
            if not probes or max(x["T"] for x in probes) > 51.0:
                bad.append("probe ran above 50 C: %s" % ([x["T"] for x in probes[:3]]))
            tries = [x for x in ev if x["k"] == "try"]
            if not tries or tries[0]["ok"]:
                bad.append("OK_PLOT_JOG Z=-30 below 0.5 mm must be refused")
            fr_i = next((i for i, x in enumerate(ev) if x["k"] == "macro" and x["n"] == "OK_PLOT_FRAME"), None)
            if fr_i is None:
                bad.append("OK_PLOT_FRAME did not run")
            else:
                fr_mvs = [x for x in ev[fr_i:runs[0][0]] if x["k"] == "mv"]
                if len(fr_mvs) < 4:
                    bad.append("OK_PLOT_FRAME did not trace rectangle")
                for m in fr_mvs:
                    clr = min((m["a"][2] - L) - bfn(m["a"][0], m["a"][1]),
                              (m["b"][2] - L) - bfn(m["b"][0], m["b"][1]))
                    if clr < sc["lift"] - 0.05:
                        bad.append("OK_PLOT_FRAME lowered pen too close: %.2f" % clr)
        st = [x["s"] for x in ev if x["k"] == "state"]
        if kind == "plot_runout" and "paused" not in st:
            bad.append("plot did not pause on runout: %s" % st)
        if "complete" not in st:
            bad.append("plot did not complete: %s" % st)
        if end[0]["idle"] < 7000:
            bad.append("plotter idle timeout not 7200: %s" % end[0]["idle"])
        if end[0]["homed"] != "xyz":
            bad.append("axes lost homing after plot end (M84?): %s" % end[0]["homed"])

    elif kind == "e2e":
        if not end or not end[0]["ok"]:
            return ["simulation failed: " + str([x["s"] for x in errs])], N
        check_no_heat_no_e(ev, bad)
        Ls = pen_lengths_at_zero(ev, bfn, sc["ox"], sc["oy"])
        if not Ls:
            return ["OK_PLOT_ZERO never ran"], N
        L = Ls[0]
        runs = slice_plot_runs(ev)
        if len(runs) != 1:
            bad.append("expected 1 e2e plot run, got %d" % len(runs))
        else:
            s, e = runs[0]
            fr_i = next((i for i, x in enumerate(ev) if x["k"] == "macro" and x["n"] == "OK_PLOT_FRAME"), None)
            if fr_i is None or fr_i > s:
                bad.append("OK_PLOT_FRAME did not run before SDCARD_PRINT_FILE")
            check_e2e_geometry(sc["e2e_tag"], [x for x in ev[s:e] if x["k"] == "mv"],
                               sc["ox"], sc["oy"], sc["lift"], L, bfn, bad, N)
        if "complete" not in [x["s"] for x in ev if x["k"] == "state"]:
            bad.append("e2e plot did not complete")

    elif kind == "plot_pen_change":
        if not end or not end[0]["ok"]:
            return ["simulation failed: " + str([x["s"] for x in errs])], N
        check_no_heat_no_e(ev, bad)
        Ls = pen_lengths_at_zero(ev, bfn, sc["ox"], sc["oy"])
        if len(Ls) != 2:
            return ["expected 2 OK_PLOT_ZERO calls, got %d" % len(Ls)], N
        L1, L2 = Ls
        if abs((L2 - L1) - (sc["pen_z_new"] - sc["pen_z"])) > 0.02:
            bad.append("pen length change %.3f != expected %.3f" % (L2 - L1, sc["pen_z_new"] - sc["pen_z"]))
        runs = slice_plot_runs(ev)
        s, e = runs[0]
        p_idx = next(i for i in range(s, e) if ev[i]["k"] == "macro" and ev[i]["n"] == "PAUSE")
        p_pres = next(i for i in range(p_idx, e) if ev[i]["k"] == "macro" and ev[i]["n"] == "OK_PLOT_PRESENT")
        tries = [x for x in ev if x["k"] == "try" and x["cmd"] == "RESUME"]
        if not tries or tries[0]["ok"]:
            bad.append("RESUME while zero_valid=0 must be refused")
        z_new_idx = next(i for i in range(p_idx, e) if ev[i]["k"] == "macro" and ev[i]["n"] == "OK_PLOT_ZERO")
        r_idx = next(i for i in range(z_new_idx, e) if ev[i]["k"] == "macro" and ev[i]["n"] == "RESUME")
        check_pause_lift_before_xy(ev, p_pres, L1, bfn, sc["ox"], sc["oy"], bad)
        if abs(end[0]["plot"]["pen_z"] - sc["pen_z_new"]) > 0.02:
            bad.append("new pen_z=%.3f != expected %.3f" % (end[0]["plot"]["pen_z"], sc["pen_z_new"]))
        for m in [x for x in ev[z_new_idx:e] if x["k"] == "mv"]:
            for pt in (m["a"], m["b"]):
                clr_new = (pt[2] - L2) - bfn(pt[0] + sc["ox"], pt[1] + sc["oy"])
                if clr_new < -0.03:
                    bad.append("new longer pen crashed into bed: clearance=%.3f mm (old Z leak?)" % clr_new)
        pre_strokes = [sc["strokes"][0][:3]]
        post_strokes = [sc["strokes"][0][2:], sc["strokes"][1]]
        check_draw_phase([x for x in ev[s:p_pres] if x["k"] == "mv"],
                         sc["ox"], sc["oy"], sc["lift"], L1, bfn, pre_strokes, bad, N, tag="pre_")
        check_draw_phase([x for x in ev[r_idx:e] if x["k"] == "mv"],
                         sc["ox"], sc["oy"], sc["lift"], L2, bfn, post_strokes, bad, N, tag="post_")
        if "complete" not in [x["s"] for x in ev if x["k"] == "state"]:
            bad.append("pen-change plot did not complete")

    elif kind == "plot_cancel":
        if not end or not end[0]["ok"]:
            return ["simulation failed: " + str([x["s"] for x in errs])], N
        check_no_heat_no_e(ev, bad)
        L = pen_lengths_at_zero(ev, bfn, sc["ox"], sc["oy"])[0]
        p_idx = next(i for i, x in enumerate(ev) if x["k"] == "macro" and x["n"] == "PAUSE")
        p_pres = next(i for i in range(p_idx, len(ev)) if ev[i]["k"] == "macro" and ev[i]["n"] == "OK_PLOT_PRESENT")
        check_pause_lift_before_xy(ev, p_pres, L, bfn, sc["ox"], sc["oy"], bad)
        if end[0]["homed"] != "xyz":
            bad.append("CANCEL_PRINT in plotter mode disabled steppers (M84): homed=%s" % end[0]["homed"])
        if end[0]["plot"]["in_plot"] != 0:
            bad.append("in_plot left at %s after cancel" % end[0]["plot"]["in_plot"])
        if abs(end[0]["origin"][0]) > 0.01 or abs(end[0]["origin"][1]) > 0.01 or abs(end[0]["origin"][2]) > 0.01:
            bad.append("gcode offset not restored after cancel: %s" % end[0]["origin"])
        if end[0]["idle"] < 7000:
            bad.append("idle timeout not kept at 7200 after plotter cancel: %s" % end[0]["idle"])
        if end[0]["fan"] > 0:
            bad.append("fan left on after plotter cancel")

    elif kind == "two_sheets":
        if not end or not end[0]["ok"]:
            return ["simulation failed: " + str([x["s"] for x in errs])], N
        check_no_heat_no_e(ev, bad)
        L = pen_lengths_at_zero(ev, bfn, sc["ox"], sc["oy"])[0]
        z_adj = sc.get("z_adjust", 0.0)
        runs = slice_plot_runs(ev)
        if len(runs) != 2:
            bad.append("expected 2 plot runs, got %d" % len(runs))
        else:
            check_draw_phase([x for x in ev[runs[0][0]:runs[0][1]] if x["k"] == "mv"],
                             sc["ox"], sc["oy"], sc["lift"], L, bfn, sc["strokes_list"][0], bad, N, tag="s1_",
                             allow_z_shift=z_adj)
            # Sheet 2 must carry forward the live Z_ADJUST from Sheet 1!
            check_draw_phase([x for x in ev[runs[1][0]:runs[1][1]] if x["k"] == "mv"],
                             sc["ox"], sc["oy"], sc["lift"], L + z_adj, bfn, sc["strokes_list"][1], bad, N, tag="s2_")
        if abs(end[0]["plot"]["pen_z"] - (sc["pen_z"] + z_adj)) > 0.02:
            bad.append("pen_z=%.3f did not persist Z_ADJUST=%.2f (want %.3f)" % (end[0]["plot"]["pen_z"], z_adj, sc["pen_z"] + z_adj))
        if abs(end[0]["origin"][2]) > 0.01:
            bad.append("gcode Z offset leaked after plot end: %s" % end[0]["origin"])
        st = [x["s"] for x in ev if x["k"] == "state"]
        if st != ["complete", "complete"]:
            bad.append("two sheets states: %s" % st)

    elif kind == "print_file_refused":
        if not end or not end[0]["ok"]:
            return ["simulation failed: " + str([x["s"] for x in errs])], N
        check_no_heat_no_e(ev, bad)
        tries = [x for x in ev if x["k"] == "try"]
        if len(tries) != 3:
            bad.append("expected 3 @TRY commands, got %d" % len(tries))
        for t in tries:
            if t["ok"]:
                bad.append("command should have been refused: %s" % t["cmd"])
        if any(x["k"] == "mv" for x in ev):
            bad.append("refused SDCARD_PRINT_FILE must not cause any motion")

    elif kind in ("gnn_refused_with_pen", "ace_refused_with_pen"):
        if not end or not end[0]["ok"]:
            return ["simulation failed: " + str([x["s"] for x in errs])], N
        check_no_heat_no_e(ev, bad)
        pen_idx = next(i for i, x in enumerate(ev) if x["k"] == "macro" and x["n"] == "OK_PLOT_PEN")
        tries = [x for x in ev if x["k"] == "try"]
        want_n = len([l for l in sc["script"] if l.startswith("@TRY ")])
        if len(tries) != want_n:
            bad.append("expected %d refused commands, got %d" % (want_n, len(tries)))
        for t in tries:
            # ACE_CHANGE_TOOL catches errors internally and emits "!! ..."; accept either exception or error msg with 0 moves/heat
            if t["ok"]:
                if not t["cmd"].startswith(("T1", "ACE_CHANGE_TOOL")):
                    bad.append("command must be refused with pen fitted: %s" % t["cmd"])
                else:
                    # Verify an error message was emitted for this ACE command
                    s_i = next((i for i, x in enumerate(ev) if x["k"] == "script" and x["s"] == "@TRY " + t["cmd"]), pen_idx)
                    t_i = ev.index(t)
                    if not any(x["k"] == "msg" and x["s"].startswith("!!") for x in ev[s_i:t_i]):
                        bad.append("ACE command did not emit error when pen fitted: %s" % t["cmd"])
        after_pen_mvs = [x for x in ev[pen_idx:] if x["k"] == "mv"]
        if after_pen_mvs:
            bad.append("refused commands moved the axes after pen fitted (%d moves)" % len(after_pen_mvs))
        N["refused"] = want_n

    elif kind == "no_leviq_boot":
        if not end or not end[0]["ok"]:
            return ["Klipper failed to boot without leviq3.cfg: " + str([x["s"] for x in errs])], N
        tries = [x for x in ev if x["k"] == "try"]
        if len(tries) != 1 or tries[0]["ok"]:
            bad.append("G28 must still be refused without leviq3.cfg")

    elif kind == "unzeroed_refused":
        check_no_heat_no_e(ev, bad)
        pen_idx = next(i for i, x in enumerate(ev) if x["k"] == "macro" and x["n"] == "OK_PLOT_PEN")
        st = [x["s"] for x in ev if x["k"] == "state"]
        if "complete" in st:
            bad.append("unzeroed plot must not complete")
        if not any(x["k"] == "msg" and x["s"].startswith("!!") for x in ev[pen_idx:]):
            bad.append("unzeroed plot must emit an error message")
        after_pen_mvs = [x for x in ev[pen_idx:] if x["k"] == "mv"]
        if after_pen_mvs:
            bad.append("unzeroed plot moved axes (%d moves)" % len(after_pen_mvs))

    elif kind == "exit_then_print":
        if not end or not end[0]["ok"]:
            return ["simulation failed: " + str([x["s"] for x in errs])], N
        exit_idx = next(i for i, x in enumerate(ev) if x["k"] == "script" and x["s"] == "OK_PLOT_MODE ENABLE=0")
        sd3d_idx = next(i for i, x in enumerate(ev) if x["k"] == "script" and x["s"] == "SDCARD_PRINT_FILE FILENAME=a.gcode")
        check_no_heat_no_e(ev, bad, 0, exit_idx)
        runs = slice_plot_runs(ev[:exit_idx])
        if len(runs) != 1:
            bad.append("plotter phase did not run")
        else:
            L = pen_lengths_at_zero(ev[:exit_idx], bfn, sc["ox"], sc["oy"])[0]
            s, e = runs[0]
            check_draw_phase([x for x in ev[s:e] if x["k"] == "mv"],
                             sc["ox"], sc["oy"], sc["lift"], L, bfn, sc["strokes"], bad, N, tag="plot_",
                             allow_z_shift=sc.get("z_adjust", 0.0))
        b3d, n3d = ts.check_start(ev[sd3d_idx:], dict(expect="ok"))
        bad.extend(["3d_after_exit: " + x for x in b3d])
        N.update(n3d)
        if abs(end[0]["mesh_tf"]) > 1e-6:
            bad.append("bed_mesh tool_offset (ZFADE) leaked after exit: %s" % end[0]["mesh_tf"])
        if end[0]["idle"] >= 7000:
            bad.append("plotter idle timeout leaked after exit: %s" % end[0]["idle"])
        if abs(end[0]["origin"][0]) > 0.01 or abs(end[0]["origin"][1]) > 0.01 or abs(end[0]["origin"][2]) > 0.01:
            bad.append("gcode offset leaked into 3D print after plotter Z_ADJUST: %s" % end[0]["origin"])

    elif kind == "pause_heater_off":
        if not end or not end[0]["ok"]:
            return ["simulation failed: " + str([x["s"] for x in errs])], N
        m104_idx = next(i for i, x in enumerate(ev) if x["k"] == "script" and x["s"] == "M104 S0")
        sleep_idx = next(i for i, x in enumerate(ev) if x["k"] == "script" and x["s"].startswith("@SLEEP"))
        temps_after = [x["et_"] for x in ev[m104_idx:] if x["k"] == "T"]
        if not temps_after or max(temps_after) > 0:
            bad.append("PAUSE_NOZZLE_TIMEOUT reheated extruder after M104 S0: max target=%.1f" % (max(temps_after) if temps_after else -1))
        msgs_sleep = [x["s"] for x in ev[sleep_idx:] if x["k"] == "msg"]
        if not any("Pause timeout reached" in m for m in msgs_sleep):
            bad.append("PAUSE_NOZZLE_TIMEOUT did not fire during 700 s sleep")
        N["max_tgt_after_off"] = max(temps_after) if temps_after else -1

    elif kind == "pause_heater_hot":
        if not end or not end[0]["ok"]:
            return ["simulation failed: " + str([x["s"] for x in errs])], N
        sleep_idx = next(i for i, x in enumerate(ev) if x["k"] == "script" and x["s"].startswith("@SLEEP"))
        cancel_idx = next(i for i, x in enumerate(ev) if x["k"] == "script" and x["s"] == "CANCEL_PRINT")
        temps_sleep = [x["et_"] for x in ev[sleep_idx:cancel_idx] if x["k"] == "T"]
        if not temps_sleep or abs(temps_sleep[-1] - 150.0) > 0.1:
            bad.append("PAUSE_NOZZLE_TIMEOUT did not lower hot nozzle to 150 C: got %s" % (temps_sleep[-1] if temps_sleep else None))
        N["tgt_after_timeout"] = temps_sleep[-1] if temps_sleep else -1

    elif kind.startswith(("restart_", "pen_", "state_corrupt", "exit_refused", "probe_cmds", "heat_refused")):
        check_guards(kind, ev, sc, bad, N)

    elif kind in ("plot_adjust", "plot_adjust_cancel"):
        if not end or not end[0]["ok"]:
            return ["simulation failed: " + str([x["s"] for x in errs])], N
        check_no_heat_no_e(ev, bad)
        Ls = pen_lengths_at_zero(ev, bfn, sc["ox"], sc["oy"])
        L1, L2 = Ls[0], Ls[-1]
        want_pen_z = sc.get("pen_z_new", sc["pen_z"]) + sc["delta"]
        if abs(end[0]["plot"]["pen_z"] - want_pen_z) > 0.02:
            bad.append("pen_z=%.3f != expected %.3f after pause" % (end[0]["plot"]["pen_z"], want_pen_z))
        if abs(end[0]["origin"][2]) > 0.01:
            bad.append("gcode Z offset leaked: %s" % end[0]["origin"])
        if kind == "plot_adjust":
            s, e = slice_plot_runs(ev)[0]
            p_idx = next(i for i in range(s, e) if ev[i]["k"] == "macro" and ev[i]["n"] == "PAUSE")
            p_pres = next(i for i in range(p_idx, e) if ev[i]["k"] == "macro" and ev[i]["n"] == "OK_PLOT_PRESENT")
            r_idx = next(i for i in range(p_idx, e) if ev[i]["k"] == "macro" and ev[i]["n"] == "RESUME")
            check_draw_phase([x for x in ev[s:p_pres] if x["k"] == "mv"], sc["ox"], sc["oy"], sc["lift"], L1, bfn,
                             [sc["strokes"][0][:3]], bad, N, tag="pre_")
            check_draw_phase([x for x in ev[r_idx:e] if x["k"] == "mv"], sc["ox"], sc["oy"], sc["lift"],
                             L2 + sc["delta"], bfn, [sc["strokes"][0][2:], sc["strokes"][1]], bad, N, tag="post_")
            if "complete" not in [x["s"] for x in ev if x["k"] == "state"]:
                bad.append("plot did not complete")

    elif kind == "plot_curved":
        if not end or not end[0]["ok"]:
            return ["simulation failed: " + str([x["s"] for x in errs])], N
        check_no_heat_no_e(ev, bad)
        check_curved(ev, sc, bfn, bad, N)

    elif kind == "measure_refit_low":
        if not end or not end[0]["ok"]:
            return ["simulation failed: " + str([x["s"] for x in errs])], N
        mvs = [x for x in ev[script_at(ev, "OK_PLOT_PEN FITTED=1", script_at(ev, "OK_PLOT_MEASURE_DOWN")):] if x["k"] == "mv"]
        xy = [m for m in mvs if math.dist(m["a"][:2], m["b"][:2]) > 1e-4]
        N["low_xy_z"] = round(min([min(m["a"][2], m["b"][2]) for m in xy] or [0]), 2)
        if not xy or N["low_xy_z"] < 79.9:
            bad.append("a freshly fitted pen was moved with the nozzle at Z=%.1f" % N["low_xy_z"])

    elif kind == "reach_limits":
        if not end or not end[0]["ok"]:
            return ["simulation failed: " + str([x["s"] for x in errs])], N
        check_no_heat_no_e(ev, bad)
        fit = next(i for i, x in enumerate(ev) if x["k"] == "macro" and x["n"] == "OK_PLOT_PEN")
        pts = [m[p] for m in ev[fit:] if m["k"] == "mv" for p in "ab"]
        N["head"] = [round(f(p[k] for p in pts), 1) for k in (0, 1) for f in (min, max)]
        if N["head"][0] < -15.05 or N["head"][1] > 248.05 or N["head"][2] < -4.05 or N["head"][3] > 260.05:
            bad.append("head left its range with the pen fitted: %s" % N["head"])
        if max(p[0] for p in pts) + sc["ox"] > 250.05:
            bad.append("pen at X%.1f, right of the table" % (max(p[0] for p in pts) + sc["ox"]))
        L = pen_lengths_at_zero(ev, bfn, sc["ox"], sc["oy"])[0]
        s, e = slice_plot_runs(ev)[0]
        # the last 3 mm at the table edge are not measured: +/-0.03 mm still holds for every point, not for the spread
        check_draw_phase([x for x in ev[s:e] if x["k"] == "mv"], sc["ox"], sc["oy"], sc["lift"], L, bfn, sc["strokes"], bad, N,
                         max_spread=0.05)
        check_lever(ev, bad, N)
        for x, moved in tried(ev):
            if x["ok"] or moved:
                bad.append("must be refused without moving: %s" % x["cmd"])
        N["refused"] = len(tried(ev))
        if N["refused"] != sc.get("tries", 8):
            bad.append("expected %d refusals" % sc.get("tries", 8))
        pr = [x for x in ev if x["k"] == "probe"]
        if min(p["y"] for p in pr) > 3.01 or max(p["x"] for p in pr) < 246.99:
            bad.append("table not measured up to the front and right edges")

    elif kind == "area_fit":
        if not end or not end[0]["ok"]:
            return ["simulation failed: " + str([x["s"] for x in errs])], N
        check_no_heat_no_e(ev, bad)
        fit = next(i for i, x in enumerate(ev) if x["k"] == "macro" and x["n"] == "OK_PLOT_PEN")
        L = pen_lengths_at_zero(ev, bfn, sc["ox"], sc["oy"])[0]
        starts = [i for i, x in enumerate(ev) if x["k"] == "script" and x["s"].startswith("OK_PLOT_HOVER")]
        frame = next(i for i, x in enumerate(ev) if x["k"] == "script" and x["s"].startswith("OK_PLOT_FRAME"))
        s, e = slice_plot_runs(ev)[0]
        for a, b, (cmd, want) in zip(starts, starts[1:] + [frame], sc["hovers"]):
            mv = [x for x in ev[a:b] if x["k"] == "mv"]
            if math.hypot(mv[-1]["b"][0] - want[0], mv[-1]["b"][1] - want[1]) > 0.01:
                bad.append("OK_PLOT_HOVER %s ended at %s, not %s" % (cmd, mv[-1]["b"][:2], want))
        fr = [x for x in ev[frame:s] if x["k"] == "mv"]
        rect = [_area_pt(*p) for p in ((0, 0), (200, 0), (200, 100), (0, 100))]
        seen = set()
        for m in [x for i in starts[:1] for x in ev[i:s] if x["k"] == "mv"]:
            for p in "ab":
                clr = m[p][2] - L - bfn(m[p][0] + sc["ox"], m[p][1] + sc["oy"])
                if clr < sc["lift"] - 0.06:
                    bad.append("pen only %.2f mm over the paper while showing the area" % clr)
        for m in fr:
            q = (m["b"][0] + sc["ox"], m["b"][1] + sc["oy"])
            if min(pt_seg_dist(q[0], q[1], a, b) for a, b in zip(rect, rect[1:] + rect[:1])) < 0.02:
                seen |= {i for i, c in enumerate(rect) if math.dist(c, q) < 0.02}
        if seen != {0, 1, 2, 3}:
            bad.append("frame corners visited: %s" % sorted(seen))
        check_draw_phase([x for x in ev[s:e] if x["k"] == "mv"], sc["ox"], sc["oy"], sc["lift"], L, bfn, sc["strokes"], bad, N,
                         max_spread=0.05)
        check_lever(ev[fit:], bad, N)
        for x, moved in tried(ev):
            if x["ok"] or moved:
                bad.append("must be refused without moving: %s" % x["cmd"])
        N["refused"] = len(tried(ev))

    elif kind in ("cut", "cut_then_print"):
        if not end or not end[0]["ok"]:
            return ["simulation failed: " + str([x["s"] for x in errs])], N
        done = next(i for i, x in enumerate(ev) if x["k"] == "script" and x["s"] == "OK_PLOT_HOME")
        done = next(i for i, x in enumerate(ev) if i > done and x["k"] == "script")
        home = ev[:done]
        mv = [(i, x) for i, x in enumerate(home) if x["k"] == "mv"]
        cuts = [(i, x) for i, x in mv if x["b"][0] <= -14.9]
        probes = [i for i, x in enumerate(home) if x["k"] == "probe"]
        mesh = [i for i in probes if "BED_MESH_CALIBRATE" in home[i]["m"]]
        if len(cuts) != 1 or not mesh or cuts[0][0] > mesh[0]:
            bad.append("filament must be cut once, before the table is measured: %d cuts" % len(cuts))
        elif cuts[0][1]["T"] > 51.0 or cuts[0][1]["v"] > 10.05 or cuts[0][1]["b"][2] < 14.0:
            bad.append("cut hot, fast or low: %s" % cuts[0][1])
        check_no_heat_no_e(home, bad)
        if any(x["k"] == "force" and x["s"] == "extruder" for x in home) or any(x["k"] == "ace" and "wind" in x["s"] for x in home):
            bad.append("filament moved by the cut")
        if any(x["b"][0] > 250.0 for i, x in mv if cuts and i > cuts[0][0]):
            bad.append("went to the purge chute")
        if kind == "cut_then_print":     # the cut end is pushed on by the filament behind it
            b3d, n3d = ts.check_start(ev[done:], dict(expect="ok"))
            bad.extend(["print after the cut: " + x for x in b3d]); N.update(n3d)
        else:
            if not end[0]["filament"]:
                bad.append("filament left the head")
            for x in ev:
                if x["k"] == "try" and x["ok"]:
                    bad.append("heating accepted in plotter mode: %s" % x["cmd"])
            fit = next(i for i, x in enumerate(ev) if x["k"] == "macro" and x["n"] == "OK_PLOT_PEN")
            L = pen_lengths_at_zero(ev, bfn, sc["ox"], sc["oy"])[0]
            s, e = slice_plot_runs(ev)[0]
            check_no_heat_no_e(ev, bad)
            check_draw_phase([x for x in ev[s:e] if x["k"] == "mv"], sc["ox"], sc["oy"], sc["lift"], L, bfn, sc["strokes"], bad, N)
            check_lever(ev[fit:], bad, N)

    elif kind == "lever_refused_filament":
        if not end or not end[0]["ok"]:
            return ["simulation failed: " + str([x["s"] for x in errs])], N
        t = tried(ev)
        if len(t) != 2 or any(x["ok"] or moved or "filament" not in x["s"] for x, moved in t):
            bad.append("the lever must be refused with filament in the head: %s" % t)

    elif kind in ("offset_measure", "measure_refused_with_pen", "measure_invalid"):
        if not end or not end[0]["ok"]:
            return ["simulation failed: " + str([x["s"] for x in errs])], N
        check_no_heat_no_e(ev, bad)
        {"offset_measure": check_measure, "measure_refused_with_pen": check_measure_refused,
         "measure_invalid": check_measure_invalid}[kind](ev, sc, bfn, bad, N)

    return sorted(set(bad)), N

def check_lever(ev, bad, N):
    """with a pen fitted the head goes deeper into the cutter lever at 10 mm/s at most, like CUT_TIP"""
    v = [(m["v"], m["a"][0], m["b"][0]) for m in ev if m["k"] == "mv" and m["b"][0] < -0.01 and m["b"][0] < m["a"][0] - 1e-4]
    N["lever_x"] = min([x[2] for x in v] + [0.0]); N["lever_v"] = max([x[0] for x in v] + [0.0])
    if not v:
        bad.append("lever zone never entered")
    for s, a, b in v:
        if s > 10.05 or a > 0.01:
            bad.append("lever pressed at %.1f mm/s, X%.2f -> X%.2f" % (s, a, b))
    rest = [m for m in ev if m["k"] == "mv"][-1]
    if rest["b"][0] < -0.01:
        bad.append("head parked on the cutter lever X=%.2f" % rest["b"][0])

def check_curved(ev, sc, bfn, bad, N):
    """pen tip against the curved table, sampled along every executed move"""
    ox, oy, lift = sc["ox"], sc["oy"], sc["lift"]
    L = pen_lengths_at_zero(ev, bfn, ox, oy)[0]
    s, e = slice_plot_runs(ev)[0]
    draw, travel, drawn = [], [], 0.0
    for m in [x for x in ev[s:e] if x["k"] == "mv"]:
        xy = math.hypot(m["b"][0] - m["a"][0], m["b"][1] - m["a"][1])
        if xy < 1e-4:
            continue
        clr = []
        for f in (0.0, 0.25, 0.5, 0.75, 1.0):
            x, y, z = (m["a"][i] + f * (m["b"][i] - m["a"][i]) for i in range(3))
            clr.append(z - L - bfn(x + ox, y + oy))
        if max(clr) <= lift / 2.0:
            draw += clr
            drawn += xy
        else:
            travel += clr
    exp = sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in expected_segments(sc["strokes"]))
    if abs(drawn - exp) > 0.05:
        bad.append("drawn length %.2f mm != expected %.2f mm" % (drawn, exp))
        return
    N.update(spread=round(max(draw) - min(draw), 4), low=round(min(draw), 4), high=round(max(draw), 4))
    if sc["cfg_patch"]:
        if N["spread"] < 0.1:
            bad.append("without the mesh the curved bed should be clearly worse, spread only %.3f" % N["spread"])
    else:
        if N["spread"] > CURVE_LIMIT:
            bad.append("pen does not follow the curved bed: spread %.3f > %.3f mm" % (N["spread"], CURVE_LIMIT))
        if min(travel) < lift - CURVE_LIMIT:
            bad.append("travel move too low on the curved bed: %.3f" % min(travel))

def script_at(ev, line, start=0):
    return next((i for i in range(start, len(ev)) if ev[i]["k"] == "script" and ev[i]["s"] == line), len(ev))

def cross_of(ev, mark_i, end_i, ox, oy, L, lift, bfn, bad, tag):
    """the + the pen really drew: centre on the table, from the executed moves"""
    down, low = [], []
    for m in [x for x in ev[mark_i:end_i] if x["k"] == "mv"]:
        pa = (m["a"][0] + ox, m["a"][1] + oy); pb = (m["b"][0] + ox, m["b"][1] + oy)
        ca = m["a"][2] - L - bfn(*pa); cb = m["b"][2] - L - bfn(*pb)
        if min(ca, cb) < -0.03:
            bad.append("%spen dug into the bed: %.3f at %s" % (tag, min(ca, cb), pb))
        if max(ca, cb) <= 0.05 and math.dist(pa, pb) > 1e-4:
            down.append((pa, pb))
        elif min(ca, cb) < lift - 0.05:
            low.append((pa, pb))
    hor = [p for seg in down if abs(seg[0][1] - seg[1][1]) < 0.01 for p in seg]
    ver = [p for seg in down if abs(seg[0][0] - seg[1][0]) < 0.01 for p in seg]
    if not hor or not ver:
        bad.append("%sno + was drawn (%d pen-down moves)" % (tag, len(down)))
        return None
    hx = (min(p[0] for p in hor) + max(p[0] for p in hor)) / 2.0
    vy = (min(p[1] for p in ver) + max(p[1] for p in ver)) / 2.0
    hy, vx = hor[0][1], ver[0][0]
    w, h = max(p[0] for p in hor) - min(p[0] for p in hor), max(p[1] for p in ver) - min(p[1] for p in ver)
    if abs(hx - vx) > 0.02 or abs(vy - hy) > 0.02 or abs(w - 10) > 0.02 or abs(h - 10) > 0.02:
        bad.append("%snot a centred 10 mm +: %.2f x %.2f, centres %s %s" % (tag, w, h, (hx, hy), (vx, vy)))
    segs = [((hx - 5, hy), (hx + 5, hy)), ((vx, vy - 5), (vx, vy + 5))]
    on_cross = lambda p: min(pt_seg_dist(p[0], p[1], *g) for g in segs) < 0.02
    if any(not (on_cross(a) and on_cross(b)) for a, b in down):
        bad.append("%spen drew outside the +" % tag)
    if any(math.dist(a, b) > 1e-4 or not on_cross(a) for a, b in low):
        bad.append("%spen touched or neared the paper outside the +" % tag)
    return (hx, hy)

def check_measure(ev, sc, bfn, bad, N):
    ox, oy, lift = sc["ox"], sc["oy"], sc["lift"]
    lengths = pen_lengths_at_zero(ev, bfn, ox, oy)
    marks = [i for i, x in enumerate(ev) if x["k"] == "macro" and x["n"] == "OK_PLOT_MARK"]
    saves = [i for i, x in enumerate(ev) if x["k"] == "macro" and x["n"] == "OK_PLOT_MEASURE_SAVE"]
    states = [x["plot"] for x in ev if x["k"] == "vars"]
    if len(marks) != 2 or len(saves) != 2 or len(states) != 3 or len(lengths) != 2:
        bad.append("expected 2 marks, 2 saves, 3 states: %d %d %d" % (len(marks), len(saves), len(states)))
        return
    z0 = lengths[1] - sc["pen_z"]    # toolhead Z at which the nozzle touches the sim bed (probe z_offset)
    if states[0].get("mark_valid") != 1:
        bad.append("mark_valid not set by OK_PLOT_MARK")
    # table position of the cross: nozzle at table centre minus the STORED offset, pen another REAL offset away
    for k, (want, L) in enumerate((((127.0 + ox, 127.0 + oy), lengths[0]), ((127.0, 127.0), lengths[1]))):
        tag = "measure %d: " % (k + 1)
        off = script_at(ev, "OK_PLOT_PEN FITTED=0", marks[k])
        c = cross_of(ev, marks[k], off, ox, oy, L, lift, bfn, bad, tag)
        if c is None:
            continue
        if math.dist(c, want) > 0.02:
            bad.append("%s+ drawn at %s, expected %s" % (tag, c, want))
        pen_off = [x for x in ev[off:saves[k]] if x["k"] == "mv"]
        low = min(m[p][2] - z0 - bfn(m[p][0], m[p][1]) for m in pen_off for p in "ab")
        if low < 1.9:
            bad.append("%snozzle came %.2f mm close to the table" % (tag, low))
        g = next(i for i in range(off, saves[k]) if ev[i]["k"] == "macro" and ev[i]["n"] == "OK_PLOT_MEASURE_GOTO")
        d = next(i for i in range(g, saves[k]) if ev[i]["k"] == "macro" and ev[i]["n"] == "OK_PLOT_MEASURE_DOWN")
        for m in [x for x in ev[g:d] if x["k"] == "mv"]:
            if math.dist(m["a"][:2], m["b"][:2]) > 1e-4 and min(m["a"][2], m["b"][2]) < 79.9:
                bad.append("%sMEASURE_GOTO moved X/Y at Z=%.1f" % (tag, min(m["a"][2], m["b"][2])))
        last = pen_off[-1]["b"]
        if math.dist(last[:2], c) > 0.02 or abs(last[2] - z0 - bfn(*last[:2]) - 2.0) > 0.1:
            bad.append("%snozzle not 2 mm above the +: %s vs %s" % (tag, last[:3], c))
        st = states[k + 1]
        N["offset%d" % (k + 1)] = [st["offset_x"], st["offset_y"]]
        if math.dist((st["offset_x"], st["offset_y"]), (ox, oy)) > 0.02:
            bad.append("%smeasured offset %s/%s, real %s/%s" % (tag, st["offset_x"], st["offset_y"], ox, oy))
        if st["zero_valid"] != 0 or st["mark_valid"] != 0:
            bad.append("%szero_valid/mark_valid not cleared: %s %s" % (tag, st["zero_valid"], st["mark_valid"]))
        after = [x for x in ev[saves[k]:] if x["k"] == "mv"]
        after = after[:next((i for i, m in enumerate(after) if m["b"][1] > 244.0), 0) + 1]
        if not after or after[-1]["b"][2] < 79.9 or after[-1]["b"][1] < 244.0:
            bad.append("%safter SAVE the head is not lifted with the table in front" % tag)
    runs = slice_plot_runs(ev)
    if len(runs) != 1:
        bad.append("expected 1 plot run, got %d" % len(runs))
    else:
        s, e = runs[0]
        check_draw_phase([x for x in ev[s:e] if x["k"] == "mv"], ox, oy, lift, lengths[1], bfn, sc["strokes"], bad, N)

def tried(ev):
    """(result, moves made while running it) of every @TRY"""
    out = []
    for i, x in enumerate(ev):
        if x["k"] == "try":
            j = next(j for j in range(i - 1, -1, -1) if ev[j]["k"] == "script")
            out.append((x, sum(1 for y in ev[j:i] if y["k"] == "mv")))
    return out

def check_measure_refused(ev, sc, bfn, bad, N):
    res = tried(ev)
    if len(res) != len(MEASURE_CMDS):
        bad.append("expected %d refused commands, got %d" % (len(MEASURE_CMDS), len(res)))
    for t, moves in res:
        if t["ok"] or "pen fitted" not in t["s"]:
            bad.append("must be refused because the pen is fitted: %s %s" % (t["cmd"], t.get("s", "")[:80]))
        if moves:
            bad.append("%s moved the axes with the pen fitted" % t["cmd"])
    st = next(x["plot"] for x in ev if x["k"] == "vars")
    if st["offset_x"] or st["offset_y"] or st["mark_valid"] != 1:
        bad.append("refused commands changed the state: %s" % st)

def check_measure_invalid(ev, sc, bfn, bad, N):
    res = tried(ev)
    want = len([l for l in sc["script"] if l.startswith("@TRY ")])
    N["refused"] = len(res)
    if len(res) != want:
        bad.append("expected %d refused commands, got %d" % (want, len(res)))
    for t, moves in res:
        if t["ok"]:
            bad.append("must be refused: %s" % t["cmd"])
        elif "Unknown command" in t["s"]:
            bad.append("unknown: %s" % t["cmd"])
        if moves:
            bad.append("refused %s moved the axes" % t["cmd"])
    valid = [x["plot"].get("mark_valid") for x in ev if x["k"] == "vars"]
    N["mark_valid"] = valid
    if valid != [1, 0, 0, 0, 0]:
        bad.append("mark_valid after MARK, G28, M84, OK_PLOT_HOME, ENABLE=0: %s" % valid)

def check_guards(kind, ev, sc, bad, N):
    runs = [[]]
    for x in ev:
        if x["k"] == "restart":
            runs.append([])
        else:
            runs[-1].append(x)
    if len(runs) != 1 + len(sc.get("restarts", [])):
        bad.append("expected %d klippy runs, got %d" % (1 + len(sc.get("restarts", [])), len(runs)))
        return
    for i, run in enumerate(runs):
        end = [x for x in run if x["k"] == "end"]
        if not end or not end[0]["ok"]:
            bad.append("run %d failed: %s" % (i + 1, [x["s"][:160] for x in run if x["k"] == "error"]))
    if any(not [x for x in run if x["k"] == "end"] for run in runs):
        return
    end = [next(x for x in run if x["k"] == "end") for run in runs]
    penfile = [next(x["exists"] for x in run if x["k"] == "penfile") for run in runs]
    mvs = lambda part: [x for x in part if x["k"] == "mv"]
    tries = lambda part: [x for x in part if x["k"] == "try"]
    at = lambda run, line: next((i for i, x in enumerate(run) if x["k"] == "script" and x["s"] == line), len(run))
    def refused(part, why=None):
        for t in tries(part):
            if t["ok"]:
                bad.append("must be refused: %s" % t["cmd"])
            elif why and why not in t["s"]:
                bad.append("%s refused for another reason: %s" % (t["cmd"], t["s"][:120]))

    if kind == "restart_pen":
        cut = at(runs[1], "OK_PLOT_PEN FITTED=0")
        if penfile != [True, False, False]:
            bad.append("pen file must exist exactly while fitted: %s" % penfile)
        refused(runs[1][:cut])
        if len(tries(runs[1])) != len(NO_SCREEN):
            bad.append("expected %d refused commands, got %d" % (len(NO_SCREEN), len(tries(runs[1]))))
        check_no_heat_no_e(runs[1], bad)
        if mvs(runs[1][:cut]):
            bad.append("axes moved after restart with the pen fitted (%d moves)" % len(mvs(runs[1][:cut])))
        if end[1]["homed"] != "xyz" or end[1]["plot"]["pen_fitted"] != 0:
            bad.append("G28 after FITTED=0 did not home: %s %s" % (end[1]["homed"], end[1]["plot"]))
        b3d, n3d = ts.check_start(runs[2], dict(expect="ok"))
        bad.extend("print after restart without pen: " + x for x in b3d)
        N.update(n3d)
    elif kind == "restart_mode_pen":
        refused(runs[1])
        if end[1]["plot"]["pen_fitted"] != 0 or end[2]["homed"] != "xyz":
            bad.append("pen flag not cleared across restart: %s %s" % (end[1]["plot"], end[2]["homed"]))
    elif kind == "state_corrupt_print":
        b3d, n3d = ts.check_start(runs[0], dict(expect="ok"))
        bad.extend("print with a broken leviq3_state.json: " + x for x in b3d)
        N.update(n3d)
        if end[0]["plot"]["pen_fitted"] != 0 or penfile[0]:
            bad.append("broken state file must not mean a fitted pen: %s" % end[0]["plot"])
    elif kind == "pen_file_corrupt":
        refused(runs[0], "pen fitted")
        if end[0]["homed"] != "xyz" or end[1]["homed"] != "xyz" or any(penfile):
            bad.append("G28 does not work after OK_PLOT_PEN FITTED=0: %s %s %s" % (end[0]["homed"], end[1]["homed"], penfile))
    elif kind == "pen_state_unwritable":
        refused(runs[0])
        if not any(x["k"] == "try" and sc["why"] in x.get("s", "") for x in runs[0]):
            bad.append("failure was not reported")
        if end[0]["plot"]["pen_fitted"] != 1 or mvs(runs[0]):
            bad.append("unsafe after a failed store: %s, %d moves" % (end[0]["plot"], len(mvs(runs[0]))))
    elif kind == "exit_refused_with_pen":
        cut = at(runs[0], "OK_PLOT_PEN FITTED=0")
        refused(runs[0][:cut])
        if tries(runs[0]) and "OK_PLOT_PEN FITTED=0" not in tries(runs[0])[0].get("s", ""):
            bad.append("refusal does not say what to do: %s" % tries(runs[0])[0].get("s"))
        if mvs(runs[0][:cut]):
            bad.append("moved with the pen fitted")
        if end[0]["homed"] != "xyz" or end[0]["plot"]["active"] != 0 or end[0]["plot"]["pen_fitted"] != 0:
            bad.append("mode not left cleanly: %s %s" % (end[0]["homed"], end[0]["plot"]))
    elif kind == "probe_cmds_refused":
        pen, off = at(runs[0], "@TRY PROBE_ACCURACY"), at(runs[0], "OK_PLOT_PEN FITTED=0")
        guarded = runs[0][pen:off]
        refused(guarded, "pen fitted")
        if len(tries(guarded)) != 8:
            bad.append("expected 8 refused commands, got %d" % len(tries(guarded)))
        if mvs(guarded) or any(x["k"] == "probe" for x in guarded):
            bad.append("probed or moved with the pen fitted")
        probes = [x for x in runs[0][off:at(runs[0], "G28.1 Z")] if x["k"] == "probe"]
        N["probes_after"] = len(probes)
        if len(probes) != 2:
            bad.append("PROBE_ACCURACY SAMPLES=2 without pen must probe twice, got %d" % len(probes))
    elif kind == "heat_refused_in_mode":
        off = at(runs[0], "OK_PLOT_MODE ENABLE=0")
        refused(runs[0][:off], "plotter")
        if len(tries(runs[0])) != 7:
            bad.append("expected 7 refused commands, got %d" % len(tries(runs[0])))
        check_no_heat_no_e(runs[0], bad, 0, off)
        after = [x for x in runs[0][off:] if x["k"] == "T"]
        N["max_after"] = max([x["et_"] for x in after] or [0])
        if N["max_after"] != 210 or max([x["bt_"] for x in after] or [0]) != 60:
            bad.append("heating does not work after leaving the mode: %s" % N["max_after"])

def run_mutations(tree, base, K):
    """Remove each safety feature on its own and confirm the matching scenario FAILS."""
    src = {"cfg": open(tree + "/open-kobra/config/open_kobra_homing.cfg", encoding="utf8").read(),
           "py": open(tree + "/leviq3-klipper/leviq3.py", encoding="utf8").read()}
    def sub(pattern, repl):
        return lambda s: re.sub(pattern, repl, s)
    def cut(old, new):
        return lambda s: s.replace(old, new)
    cases = [
        ("strip_zfade", "plot_steep_bed", "cfg", cut("ZFADE=-1000", "ZFADE=0")),
        # without leviq3 the G28 macro is the only guard left
        ("strip_g28_guard", "no_leviq_boot", "cfg",
         lambda s: re.sub(r"\{%\s*if\s+'gcode_macro _OK_PLOT'[\s\S]*?G28 refused[\s\S]*?\{%\s*endif\s*%\}", "", s, count=1)),
        ("strip_pen_up", "plot_ok", None, None),
        ("strip_pen_store", "restart_pen", "cfg", sub(r"LEVIQ_PLOT_PEN STATE=1", "")),
        ("strip_mode_store", "restart_mode_pen", "cfg", sub(r"LEVIQ_PLOT_PEN STATE=1", "")),
        ("strip_pen_restore", "restart_pen", "py", cut("self._restore_plot_pen()", "pass")),
        ("strip_corrupt_safe", "pen_file_empty", "py",
         cut("os.lstat(self.pen_file)", "if not os.path.getsize(self.pen_file): return False")),
        ("strip_write_safe", "pen_state_unwritable", "py", cut("self._mark_pen_fitted()    # not stored: stay on the safe side", "pass")),
        ("strip_delete_safe", "pen_state_undeletable", "py", cut("self._mark_pen_fitted()    # not stored: stay on the safe side", "pass")),
        ("strip_probe_guard", "probe_cmds_refused", "py", cut("self._guard_command(name, self._refuse_pen)", "pass")),
        ("strip_heat_guard", "heat_refused_in_mode", "py", cut("self._guard_command(name, self._refuse_heat(param))", "pass")),
        ("strip_exit_guard", "exit_refused_with_pen", "cfg",
         sub(r'\{ action_raise_error\("OK_PLOT_MODE refused: pen fitted[^\n]*', "")),
        ("strip_resume_adjust", "pause_z_adjust", "cfg", cut("{% set pz_new = origin if", "{% set pz_new = pz if")),
        ("strip_zero_offset", "pause_new_zero", "cfg",
         cut("SET_GCODE_OFFSET Z={'%.4f' % pz} MOVE=0", "")),
        ("strip_adjust_bound", "pause_offset_reset", "cfg", cut("(origin - pz)|abs <= 2.0", "true")),
        ("strip_measure_guard", "measure_refused_with_pen", "cfg",
         sub(r'\{ action_raise_error\("OK_PLOT_(MEASURE_\w+|NUDGE) refused: pen fitted[^\n]*', "")),
        ("strip_g28_unmark", "measure_invalid", "cfg",
         sub(r"(\[gcode_macro G28\][\s\S]*?)SET_GCODE_VARIABLE MACRO=_OK_PLOT VARIABLE=mark_valid VALUE=0", r"\1")),
        ("strip_m84_unmark", "measure_invalid", "py", cut("'stepper_enable:motor_off'", "'leviq3:unused'")),
        ("strip_lever_speed", "reach_limits", "cfg", cut("variable_lever_f: 600", "variable_lever_f: 6000")),
        ("strip_lever_exit", "lever_pause", "cfg", cut("{% if 'x' in homed and pos.x|float < -0.01 %}", "{% if false %}")),
        ("strip_hover_lever", "area_fit", "cfg", cut("{% if tx < -0.01 and tx < x - 0.01 %}", "{% if false %}")),
        ("strip_hover_limit", "area_fit", "cfg", cut("{% set tx = [[wx, x_min]|max, x_max]|min %}", "{% set tx = wx %}")),
        ("strip_frame_lever", "area_fit", "cfg", cut("F{st.lever_f if p[0] < -0.01 and p[0] < ns.x - 0.01 else f}", "F{f}")),
        ("strip_cut", "cut_external", "cfg", cut("    _OK_PLOT_CUT\n", "")),
        ("strip_cut_only", "cut_external", "cfg", cut("_OK_CUT_TIP_EXEC PULL=0", "_OK_CUT_TIP_EXEC")),
        ("strip_cut_known", "cut_external", "cfg", cut("VARIABLE=filament_cut VALUE=1", "VARIABLE=filament_cut VALUE=0")),
        ("strip_lever_filament", "lever_refused_filament", "cfg", cut("(st.filament_cut|int) == 0", "false")),
        ("strip_edge_mesh", "reach_limits", "cfg", cut(" MESH_MIN=15,3 MESH_MAX=247,235", "")),
        ("strip_refit_lift", "measure_refit_low", "cfg", cut("{% if fitted == 1 and low %}", "{% if false %}")),
    ]
    def one_mut(item):
        label, sc_name, what, fn = item
        sc = dict(SCENARIOS[sc_name])
        cfg_p, k_dir = None, K
        if fn is not None:
            mut = fn(src[what])
            if mut == src[what]:
                return label, None, "mutation did not match %s!" % what
            if what == "cfg":
                cfg_p = os.path.join(base, label + ".cfg")
                open(cfg_p, "w", encoding="utf8").write(mut)
            else:
                k_dir = os.path.join(base, "_klippy_" + label)
                shutil.copytree(K, k_dir, ignore=shutil.ignore_patterns("__pycache__"))
                open(k_dir + "/extras/leviq3.py", "w", encoding="utf8").write(mut)
                os.utime(k_dir + "/chelper/c_helper.so")
        else:
            sc["files"] = {k: re.sub(r"(?m)^G0 Z[\d.]+\n", "", v) for k, v in sc["files"].items()}
        try:
            bad, _ = check(sc_name, run_one("mut_" + label, sc, tree, base, k_dir, cfg_override=cfg_p), sc)
        except Exception as e:
            return label, None, "mutation run crashed: %s" % str(e)[:300]
        return label, bad, None
    failed = 0
    with ThreadPoolExecutor(max(1, min(3, os.cpu_count() or 3))) as ex:
        for label, bad, err in ex.map(one_mut, cases):
            if err:
                print("FAIL mutate %-18s %s" % (label, err)); failed += 1
            elif bad:
                print("ok   mutate %-18s failed as expected (%s)" % (label, bad[0][:110]))
            else:
                print("FAIL mutate %-18s passed despite removed safety!" % label); failed += 1
    return failed

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tree", default=ts.TREE)
    ap.add_argument("--keep")
    ap.add_argument("--mutate", action="store_true")
    ap.add_argument("names", nargs="*")
    a = ap.parse_args()
    miss = [n for n, v in (("qemu-arm", ts.QEMU), ("Rinkhals python root", ts.PYROOT),
                           ("device vanilla-klipper", ts.VK), ("vanilla-klipper refs", ts.REF))
            if not v or not os.path.exists(v)]
    if miss:
        print("virtual printer (plotter): SKIPPED, missing: " + ", ".join(miss)); return 77
    names = a.names or list(SCENARIOS)
    base = a.keep or tempfile.mkdtemp(prefix="kobra-plot-sim-")
    if a.keep:
        shutil.rmtree(base, ignore_errors=True); os.makedirs(base)
    tree = os.path.abspath(a.tree); K = ts.build_klippy(tree, base)
    def one(n):
        try: return check(n, run_one(n, SCENARIOS[n], tree, base, K), SCENARIOS[n])
        except Exception as e: return ["%s: %s" % (type(e).__name__, e)], {}
    failed = 0
    # Warm bytecode cache with the fastest scenario in the list, then fan out all others in parallel
    warm = next((n for n in ("no_leviq_boot", "print_file_refused") if n in names), names[0])
    rest = [n for n in names if n != warm]
    res_map = {warm: one(warm)}
    if rest:
        with ThreadPoolExecutor(max(1, min(len(rest), os.cpu_count() or 4))) as ex:
            for n, r in zip(rest, ex.map(one, rest)):
                res_map[n] = r
    for n in names:
        bad, N = res_map[n]
        print("%-4s %-22s %s" % ("FAIL" if bad else "ok", n, json.dumps(N)))
        failed += bool(bad)
        for b in bad:
            print("       - " + b)
    if a.mutate and failed == 0:
        failed += run_mutations(tree, base, K)
    if not a.keep:
        shutil.rmtree(base, ignore_errors=True)
    print("virtual printer (plotter): %d scenarios, %d failed" % (len(names), failed))
    return 1 if failed else 0

if __name__ == "__main__":
    sys.exit(main())
