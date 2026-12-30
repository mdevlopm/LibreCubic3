"""Tests for kobra_screen.plot_convert."""

import json
import math
import os
import random
import subprocess
import sys
import tempfile
import time
import tracemalloc
import unittest

from kobra_screen import plot_convert
from kobra_screen.plot_convert import DEFAULTS, PlotError, convert, paper_from_points, paper_reach_corners, plot_area

SCREEN_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
AXES = ((-19.5, -6.0), (278.5, 260.0))
REACH = (28.55, -61.95, 326.45, 203.95)  # pen 48 mm right of and 56 mm in front of the nozzle
SHELF = (40.0, -76.5, 0.0)  # A4 at the front edge of the front shelf


def on_bed(paper, u, v):
    c, s = math.cos(math.radians(paper[2])), math.sin(math.radians(paper[2]))
    return paper[0] + c * u - s * v, paper[1] + s * u + c * v


def on_page(paper, x, y):
    c, s = math.cos(math.radians(paper[2])), math.sin(math.radians(paper[2]))
    return c * (x - paper[0]) + s * (y - paper[1]), c * (y - paper[1]) - s * (x - paper[0])


def z_gcode(strokes, feed=3000):
    """G-code of a pen file that lifts with Z, one polyline per stroke."""
    out = ["G21", "G90", "G0 Z5"]
    for s in strokes:
        out += ["G0 X%r Y%r" % s[0], "G1 Z-1"] + ["G1 X%r Y%r F%d" % (x, y, feed) for x, y in s[1:]] + ["G0 Z5"]
    return "\n".join(out) + "\n"


def verify_output_gcode(path, area, lift, max_draw_speed, max_travel_speed, paper=(40.0, 0.0, 0.0), lever_x=0.0,
                        skewed=False, slack=0.001):
    """Independently parse and validate converted plotter G-code.

    Every point must lie in area and on the paper. Deeper into the cutter lever (pen left of lever_x) or right of
    the table a move may have 10 mm/s in X at most; every other travel runs at full speed.
    Returns dict with drawn segments, pauses, strokes, travel segments and the time of the XY moves.
    """
    with open(path, "r", encoding="utf-8") as f:
        lines = [ln.strip() for ln in f if ln.strip()]

    if len(lines) < 2:
        raise AssertionError(f"Output too short: {lines!r}")

    ax0, ay0, ax1, ay1 = area
    max_draw_f = max_draw_speed * 60.0 + 1e-3
    max_travel_f = max_travel_speed * 60.0 + 1e-3

    first = lines[0]
    if not first.startswith("_OK_PLOT_START LIFT="):
        raise AssertionError(f"Bad first line: {first!r}")
    head = dict(w.split("=", 1) for w in first.split()[1:])
    start_lift = float(head["LIFT"])
    if abs(start_lift - lift) > 1e-3:
        raise AssertionError(f"Start lift {start_lift} != {lift}")

    if lines[-1] != "_OK_PLOT_END":
        raise AssertionError(f"Bad last line: {lines[-1]!r}")

    cur_x = None
    cur_y = None
    cur_z = None
    pen_down = False
    moved_xy = False
    segments = []
    travels = []
    pauses = 0
    strokes = 0
    seconds = 0.0

    def check_place(idx, x, y, on_paper=True):
        u, v = on_page(paper, x, y)
        if not (ax0 - slack <= x <= ax1 + slack and ay0 - slack <= y <= ay1 + slack):
            raise AssertionError(f"Line {idx}: ({x},{y}) outside area {area}")
        if on_paper and not (-slack <= u <= 210.0 + slack and -slack <= v <= 297.0 + slack):
            raise AssertionError(f"Line {idx}: ({x},{y}) beside the paper, page ({u:.3f},{v:.3f})")

    def goes_deeper(idx, x0, y0, x1, y1, fval):
        for side, edge in ((-1, lever_x), (1, 250.0)):
            if (x1 - edge) * side <= 0.002 or (x0 is not None and (x1 - x0) * side <= 0.002):
                continue
            if x0 is None:
                raise AssertionError(f"Line {idx}: first move ends in a slow zone, X{x1}")
            speed_x = fval / 60.0 * (abs(x1 - x0) - 0.001) / (math.hypot(x1 - x0, y1 - y0) + 0.0015)
            if speed_x > 10.01:
                raise AssertionError(f"Line {idx}: X{x0} to X{x1} at {speed_x:.2f} mm/s in X")
            return True
        return False

    for idx, line in enumerate(lines[1:-1], start=2):
        if line == "PAUSE":
            if pen_down or cur_z is None or cur_z < lift - 1e-3:
                raise AssertionError(f"Line {idx}: PAUSE while pen not lifted (z={cur_z})")
            pauses += 1
            continue

        parts = line.split()
        cmd = parts[0]
        if cmd not in ("G0", "G1"):
            raise AssertionError(f"Line {idx}: forbidden command {line!r}")

        params = {}
        for tok in parts[1:]:
            letter = tok[0]
            if letter not in ("X", "Y", "Z", "F"):
                raise AssertionError(f"Line {idx}: forbidden param {tok!r} in {line!r}")
            if letter in params:
                raise AssertionError(f"Line {idx}: duplicate param {letter} in {line!r}")
            val = float(tok[1:])
            if not math.isfinite(val):
                raise AssertionError(f"Line {idx}: non-finite value in {line!r}")
            params[letter] = val

        if cmd == "G0" and set(params) == {"Z"}:
            z = params["Z"]
            if abs(z - lift) > 1e-3:
                raise AssertionError(f"Line {idx}: G0 Z{z} != lift {lift}")
            cur_z = z
            pen_down = False
        elif cmd == "G0" and set(params) == {"X", "Y", "F"}:
            if cur_z is None or pen_down or cur_z < lift - 1e-3:
                raise AssertionError(f"Line {idx}: G0 XY travel while pen not up (z={cur_z})")
            nx, ny, fval = params["X"], params["Y"], params["F"]
            # only the very first move, pen up, may stop beside the paper: where a slow zone begins
            check_place(idx, nx, ny, cur_x is not None or nx not in (round(lever_x, 3), 250.0))
            if fval <= 0 or fval > max_travel_f:
                raise AssertionError(f"Line {idx}: travel F{fval} exceeds {max_travel_f}")
            if not goes_deeper(idx, cur_x, cur_y, nx, ny, fval) and fval < max_travel_f - 1.0:
                raise AssertionError(f"Line {idx}: travel F{fval} slower than needed")
            if cur_x is not None:
                travels.append((cur_x, cur_y, nx, ny))
                seconds += math.hypot(nx - cur_x, ny - cur_y) / (fval / 60.0)
            cur_x, cur_y = nx, ny
            moved_xy = True
        elif cmd == "G1" and set(params) == {"Z", "F"}:
            if params["Z"] != 0.0:
                raise AssertionError(f"Line {idx}: G1 Z must be 0, got {params['Z']}")
            if not moved_xy:
                raise AssertionError(f"Line {idx}: pen lowered before any XY move")
            if params["F"] <= 0 or params["F"] > max_draw_f:
                raise AssertionError(f"Line {idx}: plunge F{params['F']} exceeds {max_draw_f}")
            cur_z = 0.0
            if not pen_down:
                strokes += 1
            pen_down = True
        elif cmd == "G1" and set(params) == {"X", "Y", "F"}:
            if not pen_down or cur_z != 0.0:
                raise AssertionError(f"Line {idx}: G1 XY draw while pen not at Z0 (z={cur_z})")
            nx, ny, fval = params["X"], params["Y"], params["F"]
            check_place(idx, nx, ny)
            if fval <= 0 or fval > max_draw_f:
                raise AssertionError(f"Line {idx}: draw F{fval} exceeds {max_draw_f}")
            goes_deeper(idx, cur_x, cur_y, nx, ny, fval)
            seconds += math.hypot(nx - cur_x, ny - cur_y) / (fval / 60.0)
            segments.append((cur_x, cur_y, nx, ny))
            cur_x, cur_y = nx, ny
        else:
            raise AssertionError(f"Line {idx}: invalid line shape {line!r}")

    if pen_down or cur_z is None or cur_z < lift - 1e-3:
        raise AssertionError(f"Pen not lifted before _OK_PLOT_END (z={cur_z})")
    xs = [v for s in segments for v in (s[0], s[2])]
    ys = [v for s in segments for v in (s[1], s[3])]
    for key, val, limit in zip(("XMIN", "YMIN", "XMAX", "YMAX"), (min(xs), min(ys), max(xs), max(ys)), area):
        sign = 1 if key.endswith("MIN") else -1
        room = (val - float(head[key])) * sign
        # the start macro checks these against the reach of the pen
        if room < -0.0151 or (float(head[key]) - limit) * sign < -0.0051:
            raise AssertionError(f"Header {key}={head[key]}, drawn {val}, limit {limit}")
        if room > 0.05 and not skewed:  # skewed: the box around the turned drawing is wider than the lines in it
            raise AssertionError(f"Header {key}={head[key]}, drawn {val}")

    return {
        "segments": segments,
        "travels": travels,
        "pauses": pauses,
        "strokes": strokes,
        "seconds": seconds,
    }


def point_to_segment_dist(px, py, x0, y0, x1, y1):
    dx = x1 - x0
    dy = y1 - y0
    l2 = dx * dx + dy * dy
    if l2 == 0.0:
        return math.hypot(px - x0, py - y0)
    t = max(0.0, min(1.0, ((px - x0) * dx + (py - y0) * dy) / l2))
    return math.hypot(px - (x0 + t * dx), py - (y0 + t * dy))


def max_segment_deviation(actual_segs, expected_segs):
    """Symmetric max distance between two segment lists (samples endpoints and midpoints)."""
    def _one_way(src, dst):
        worst = 0.0
        for x0, y0, x1, y1 in src:
            for frac in (0.0, 0.5, 1.0):
                px = x0 + (x1 - x0) * frac
                py = y0 + (y1 - y0) * frac
                d = min(point_to_segment_dist(px, py, a, b, c, d_) for a, b, c, d_ in dst)
                if d > worst:
                    worst = d
        return worst

    return max(_one_way(actual_segs, expected_segs), _one_way(expected_segs, actual_segs))


class ConvertCase(unittest.TestCase):
    area = REACH
    paper = (40.0, 0.0, 0.0)
    offset_x = 0.0

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = self._tmp.name

    def tearDown(self):
        self._tmp.cleanup()

    def _run(self, gcode, settings=None, area=None, paper=None, slack=0.001):
        src = os.path.join(self.tmp, "in.gcode")
        dst = os.path.join(self.tmp, "out.gcode")
        with open(src, "w", encoding="utf-8", newline="") as f:
            f.write(gcode)
        cfg = dict(DEFAULTS, offset_x=self.offset_x)
        cfg.update(settings or {})
        area, paper = area or self.area, paper or self.paper
        res = convert(src, dst, cfg, area, paper)
        ver = verify_output_gcode(dst, area, cfg["lift"], cfg["draw_speed"], cfg["travel_speed"], paper,
                                  cfg["offset_x"], res["angle"] % 90.0 != 0.0, slack)
        return res, ver, dst

    def _assert_error(self, gcode, expected_code, settings=None, area=None, paper=None, binary=False):
        src = os.path.join(self.tmp, "bad.gcode")
        dst = os.path.join(self.tmp, "bad_out.gcode")
        if binary:
            with open(src, "wb") as f:
                f.write(gcode)
        else:
            with open(src, "w", encoding="utf-8", newline="") as f:
                f.write(gcode)
        with self.assertRaises(PlotError) as ctx:
            convert(src, dst, dict(DEFAULTS, **(settings or {})), area or self.area, paper or self.paper)
        self.assertEqual(ctx.exception.code, expected_code)
        self.assertFalse(os.path.exists(dst), "dst must not exist after PlotError")
        leftovers = [n for n in os.listdir(self.tmp) if n.startswith(".plot_tmp_")]
        self.assertEqual(leftovers, [], f"Leftover temp files: {leftovers}")
        return ctx.exception


class TestPlotArea(ConvertCase):
    offset_x = 48.0

    def test_axis_limits_are_the_only_limits(self):
        for ox, oy in ((0.0, 0.0), (48.0, -56.0), (47.6, -55.4)):
            area = plot_area(AXES[0] + (0.0, 0.0), AXES[1] + (260.0, 0.0), ox, oy)
            for got, want in zip(area, (-19.45 + ox, -5.95 + oy, 278.45 + ox, 259.95 + oy)):
                self.assertAlmostEqual(got, want, places=9)
        for got, want in zip(plot_area(*AXES, 48.0, -56.0), REACH):
            self.assertAlmostEqual(got, want, places=9)

    def test_defaults(self):
        self.assertEqual(DEFAULTS, {"lift": 3.0, "draw_speed": 50.0, "travel_speed": 150.0, "placement": "page",
                                    "offset_x": 0.0, "offset_y": 0.0})

    def test_cli_without_area_and_paper(self):
        """The reach of the pen on this printer, A4 at the right front corner of the table."""
        src, dst = os.path.join(self.tmp, "a.nc"), os.path.join(self.tmp, "b.gcode")
        with open(src, "w", encoding="utf-8") as fh:
            fh.write(z_gcode([[(10, 150), (110, 250)]]))
        res = subprocess.run([sys.executable, "-m", "kobra_screen.plot_convert", src, dst,
                              '{"settings": {"offset_x": 48, "offset_y": -56}}'],
                             capture_output=True, text=True, cwd=SCREEN_DIR)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        data = json.loads(res.stdout)
        self.assertEqual((data["min"], data["max"], data["placed"]), ([50.0, 103.95], [150.0, 203.95], "moved"))
        verify_output_gcode(dst, REACH, 3.0, 50.0, 150.0, lever_x=48.0)

    def _slow_lines(self, strokes, paper):
        res, ver, dst = self._run(z_gcode(strokes), paper=paper)
        self.assertAlmostEqual(res["seconds"], ver["seconds"] + (1 + 2 * res["strokes"]) * 0.3, delta=0.03)
        with open(dst, encoding="utf-8") as fh:
            return fh.read().splitlines()[2:-1], res

    def test_slow_zones_limit_the_speed_in_x(self):
        def path(side):  # the same drawing at both zones; side +1: cutter lever, -1: right of the table
            return [[(150 - 10 * side, 10), (150 + 10 * side, 30), (150 + 10 * side, 60), (150 - 10 * side, 60)],
                    [(150 + 8 * side, 100), (150 - 12 * side, 100)]]

        for side, paper, edge in ((-1, (-102.0, 0.0, 0.0), 48), (1, (100.0, 0.0, 0.0), 250)):
            lines, res = self._slow_lines(path(side), paper)
            out, deep = edge - 10 * side, edge + 10 * side
            self.assertEqual(lines, [
                "G0 X%d Y10 F9000" % out, "G1 Z0 F600",
                "G1 X%d.000 Y20.000 F3000" % edge, "G1 X%d.000 Y30.000 F849" % deep,  # split where the zone begins
                "G1 X%d.000 Y60.000 F3000" % deep, "G1 X%d.000 Y60.000 F3000" % out,  # along and out: full speed
                "G0 Z3", "G0 X%d Y82.222 F9000" % edge, "G0 X%d Y100 F1462" % (edge + 8 * side), "G1 Z0 F600",
                "G1 X%d.000 Y100.000 F3000" % (edge - 12 * side), "G0 Z3"])
            self.assertAlmostEqual(res["draw_mm"], 2 * 200 ** 0.5 + 30 + 20 + 20, places=2)
            self.assertEqual(res["strokes"], 2)

    def test_first_travel_stops_where_the_slow_zone_begins(self):
        lines, _ = self._slow_lines([[(35, 20), (60, 20)]], (0.0, 0.0, 0.0))
        self.assertEqual(lines[:2], ["G0 X48 Y20 F9000", "G0 X35 Y20 F600"])
        lines, _ = self._slow_lines([[(160, 20), (100, 20)]], (100.0, 0.0, 0.0))
        self.assertEqual(lines[:2], ["G0 X250 Y20 F9000", "G0 X260 Y20 F600"])

    def test_nearly_upright_line_in_a_slow_zone_is_not_slowed(self):
        lines, _ = self._slow_lines([[(40.4, 0), (40, 200)]], (0.0, 0.0, 0.0))
        self.assertEqual(lines[3], "G1 X40.000 Y200.000 F3000")
        lines, _ = self._slow_lines([[(60, 0), (60.4, 5)]], (200.0, 0.0, 0.0))
        self.assertEqual(lines[3], "G1 X260.400 Y5.000 F3000")
        lines, _ = self._slow_lines([[(60, 0), (62, 5)]], (200.0, 0.0, 0.0))
        self.assertEqual(lines[3], "G1 X262.000 Y5.000 F1616")

    def test_way_out_of_a_slow_zone_is_not_slowed(self):
        lines, _ = self._slow_lines([[(30, 20), (45, 20)], [(30, 40), (60, 40)]], (0.0, 0.0, 0.0))
        self.assertEqual(lines[3], "G1 X45.000 Y20.000 F3000")
        self.assertEqual(lines[5:8], ["G0 X30 Y40 F1000", "G1 Z0 F600", "G1 X60.000 Y40.000 F3000"])
        # out of the one and into the other
        lines, _ = self._slow_lines([[(200, 20), (200, 50)], [(2, 50), (2, 60)]], (80.0, 0.0, 0.0))
        self.assertEqual(lines[5], "G0 X82 Y50 F9000")

    def test_slow_file_stays_slow(self):
        res, ver, dst = self._run(z_gcode([[(60, 20), (35, 20)]], feed=120), paper=(0.0, 0.0, 0.0))
        with open(dst, encoding="utf-8") as fh:
            self.assertEqual([ln for ln in fh.read().splitlines() if ln.startswith("G1 X")],
                             ["G1 X48.000 Y20.000 F120", "G1 X35.000 Y20.000 F120"])


class TestPaper(unittest.TestCase):
    default = (40.0, 0.0, 0.0)

    def test_corner_and_edge_give_the_sheet(self):
        rnd = random.Random(1)
        for deg in [0.0, 14.9, -14.9] + [rnd.uniform(-14.0, 14.0) for _ in range(200)]:
            sheet = (rnd.uniform(30.0, 60.0), rnd.uniform(-60.0, 20.0), deg)
            front, rear = on_bed(sheet, 210.0, 0.0), on_bed(sheet, 210.0, rnd.uniform(110.0, 250.0))
            for got, want in zip(paper_from_points(front, rear, REACH, True, self.default), sheet):
                self.assertAlmostEqual(got, want, places=6)
            # only the edge: any point of it does, the corner is as far in front as on the default sheet
            front = on_bed(sheet, 210.0, rnd.uniform(-20.0, 5.0))
            default = (rnd.uniform(-50.0, 50.0), rnd.uniform(-76.5, 0.0), rnd.uniform(-5.0, 5.0))
            got = paper_from_points(front, rear, REACH, False, default)
            self.assertAlmostEqual(got[2], deg, places=6)
            self.assertAlmostEqual(on_bed(got, 210.0, 0.0)[1], on_bed(default, 210.0, 0.0)[1], places=6)
            for point in (front, rear):
                self.assertAlmostEqual(on_page(got, *point)[0], 210.0, places=6)

    def test_shelf(self):
        self.assertEqual(paper_from_points((250.0, -61.95), (250.0, 203.95), REACH, False, SHELF), SHELF)
        # a rear point short of the limit changes nothing, a front corner is taken as it is shown
        self.assertEqual(paper_from_points((250.0, -40.0), (250.0, 150.0), REACH, False, SHELF), SHELF)
        self.assertEqual(paper_from_points((250.0, -60.0), (250.0, 150.0), REACH, True, SHELF), (40.0, -60.0, 0.0))

    def test_points_that_are_not_the_right_edge(self):
        def sheet(front, rear, corner=True):
            return paper_from_points(front, rear, REACH, corner, self.default)

        def tilted(deg):
            return sheet((240.0, 0.0), (240.0 - 200.0 * math.tan(math.radians(deg)), 200.0))

        for corner in (True, False):
            self.assertIsNotNone(sheet((250.0, 0.0), (250.0, 100.0), corner))
            self.assertIsNone(sheet((250.0, 0.0), (250.0, 99.9), corner))
            self.assertIsNone(sheet((250.0, 200.0), (250.0, 0.0), corner))  # rear point first
            self.assertIsNone(sheet((40.0, 0.0), (40.0, 200.0), corner))    # left edge
        for deg in (14.9, -14.9):
            self.assertAlmostEqual(tilted(deg)[2], deg, places=6)
        for deg in (15.1, -15.1):
            self.assertIsNone(tilted(deg))
        self.assertIsNotNone(sheet((28.55 + 105.1, 0.0), (28.55 + 105.1, 200.0)))
        self.assertIsNone(sheet((28.55 + 104.9, 0.0), (28.55 + 104.9, 200.0)))
        self.assertIsNone(sheet((250.0, 210.0), (250.0, 320.0)))  # all of the sheet behind the reach
        self.assertIsNone(sheet((float("nan"), 0.0), (250.0, 200.0)))

    def _close(self, got, want):
        self.assertEqual(len(got), len(want))
        for p, q in zip(got, want):
            self.assertLess(math.dist(p, q), 1e-6, (got, want))

    def test_reach_corners_of_a_straight_sheet(self):
        self._close(paper_reach_corners((40.0, 0.0, 0.0), REACH), [(250, 0), (250, 203.95), (40, 203.95), (40, 0)])
        self._close(paper_reach_corners(SHELF, REACH), [(250, -61.95), (250, 203.95), (40, 203.95), (40, -61.95)])
        # in the middle of the table the pen does not reach the left edge
        self._close(paper_reach_corners((20.0, 0.0, 0.0), REACH),
                    [(230, 0), (230, 203.95), (28.55, 203.95), (28.55, 0)])
        for x, y, deg in ((-181.46, 0, 0), (326.46, 0, 0), (40, 203.96, 0), (40, -358.96, 0), (-190, 0, 5)):
            self.assertIsNone(paper_reach_corners((x, y, deg), REACH), (x, y, deg))

    def test_reach_corners_of_a_skewed_sheet(self):
        corners = paper_reach_corners((40.0, 0.0, 5.0), REACH)
        c, t = math.cos(math.radians(5.0)), math.tan(math.radians(5.0))
        front = (40.0 + 210.0 * c, 210.0 * math.sin(math.radians(5.0)))
        self._close(corners[:2], [front, (front[0] - (203.95 - front[1]) * t, 203.95)])
        self._close(corners[2:], [(28.55, 203.95), (40.0, 0.0)])  # the left edge leaves the reach on the way back
        rnd = random.Random(2)
        for _ in range(60):
            sheet = (rnd.uniform(-60.0, 130.0), rnd.uniform(-120.0, 60.0), rnd.uniform(-15.0, 15.0))
            corners = [on_page(sheet, *p) for p in paper_reach_corners(sheet, REACH)]
            for u, v in corners:
                x, y = on_bed(sheet, u, v)
                self.assertTrue(-1e-6 <= u <= 210.000001 and -1e-6 <= v <= 297.000001, (sheet, u, v))
                self.assertTrue(28.549999 <= x <= 326.450001 and -61.950001 <= y <= 203.950001, (sheet, x, y))
            grid = [(u, v) for u in range(0, 211, 5) for v in range(0, 298, 3)]
            grid = [(u, v) for (u, v), (x, y) in zip(grid, (on_bed(sheet, *p) for p in grid))
                    if 28.55 <= x <= 326.45 and -61.95 <= y <= 203.95]
            for (u, v), (a, b) in zip(corners, ((1, -1), (1, 1), (-1, 1), (-1, -1))):
                best = max(a * p[0] / 210.0 + b * p[1] / 297.0 for p in grid)
                self.assertTrue(best - 1e-6 <= a * u / 210.0 + b * v / 297.0 <= best + 0.05, (sheet, u, v))


def clip(poly, lines):
    """What is left of a convex polygon inside the half planes n*x + m*y <= d."""
    for n, m, d in lines:
        kept = []
        for i, p in enumerate(poly):
            q = poly[i - 1]
            dp, dq = d - n * p[0] - m * p[1], d - n * q[0] - m * q[1]
            if (dp >= 0.0) != (dq >= 0.0):
                t = dq / (dq - dp)
                kept.append((q[0] + t * (p[0] - q[0]), q[1] + t * (p[1] - q[1])))
            if dp >= 0.0:
                kept.append(p)
        poly = kept
    return poly


def search_fit(paper, area, w, h, target):
    """Largest scale and distance to target by bisection: at a scale k, clip away every middle of the drawing (on the
    page) that puts one of its corners beside the paper or out of reach."""
    c, s = math.cos(math.radians(paper[2])), math.sin(math.radians(paper[2]))
    everywhere = [(-999.0, -999.0), (999.0, -999.0), (999.0, 999.0), (-999.0, 999.0)]

    def lines(k, inset, slack):
        out = []
        for a, b in ((-w, -h), (w, -h), (w, h), (-w, h)):
            a, b = 0.5 * k * a, 0.5 * k * b
            x, y = on_bed(paper, a, b)
            out += [(1, 0, 210 - inset - a), (-1, 0, a - inset), (0, 1, 297 - inset - b), (0, -1, b - inset),
                    (c, -s, area[2] - x), (-c, s, x - area[0]), (s, c, area[3] - y), (-s, -c, y - area[1])]
        return [(n, m, d + slack) for n, m, d in out]

    if clip([target], lines(1.0, 0.0, 0.01)):
        return 1.0, 0.0
    scale, inset = 1.0, 0.0
    if not clip(everywhere, lines(1.0, 0.0, 1e-6)):
        scale, high, inset = 0.0, 1.0, 1.5
        for _ in range(45):
            k = 0.5 * (scale + high)
            scale, high = (k, high) if clip(everywhere, lines(k, inset, 0.0)) else (scale, k)
    if scale <= 0.01:
        return 0.0, 0.0
    if clip([target], lines(scale, inset, 1e-6)):
        return scale, 0.0
    poly = clip(everywhere, lines(scale, inset, 1e-6))
    return scale, min(point_to_segment_dist(*target, *p, *q) for p, q in zip(poly, poly[1:] + poly[:1]))


class TestPlacement(ConvertCase):
    offset_x = 48.0
    flag = [[(20, 30), (180, 30), (180, 90)], [(60, 60), (60, 190), (90, 170)]]  # neither turned nor mirrored onto itself

    def _placed(self, strokes, scale, paper, want, **kw):
        """Convert and compare every line with want(x, y), the place of a file point on the bed."""
        res, ver, _ = self._run(z_gcode(strokes), paper=paper, **kw)
        lines = [want(*p) + want(*q) for s in strokes for p, q in zip(s, s[1:])]
        self.assertLessEqual(max_segment_deviation(ver["segments"], lines), 0.01)
        self.assertAlmostEqual(res["scale"], scale, places=4)
        box = [f(p[i] for s in strokes for p in s) for f in (min, max) for i in (0, 1)]
        for got, (i, j) in zip(res["corners"], ((0, 1), (2, 1), (2, 3), (0, 3))):
            self.assertLess(math.dist(got, want(box[i], box[j])), 0.01)
        self.assertEqual((res["width"], res["height"]),
                         (round((box[2] - box[0]) * scale, 3), round((box[3] - box[1]) * scale, 3)))
        return res

    def test_page_upright(self):
        for paper in ((40.0, 0.0, 0.0), (43.0, -20.0, 3.0), (55.0, 2.0, -4.0)):
            res = self._placed(self.flag, 1.0, paper, lambda x, y: on_bed(paper, x, y))
            self.assertEqual((res["placed"], res["shift"], res["angle"], res["turned"], res["off_page"]),
                             ("page", 0.0, paper[2], False, False))

    def test_page_landscape(self):
        flag = [[(y + 10, x) for x, y in s[::-1]] for s in self.flag] + [[(100, 25), (230, 25), (225, 15)]]
        for paper in (SHELF, (43.0, -70.0, 2.0), (45.0, -70.0, -3.0)):
            res = self._placed(flag, 1.0, paper, lambda x, y: on_bed(paper, 210 - y, x))
            self.assertEqual((res["placed"], res["shift"], res["angle"], res["turned"], res["off_page"]),
                             ("page", 0.0, paper[2] + 90.0, True, False))

    def test_half_a_millimetre_only_decides_the_page(self):
        # 0.4 mm beside the page is still that page, but the pen does not leave the paper
        res = self._placed([[(-0.4, 20), (150, 100)]], 1.0, (40.0, 0.0, 0.0), lambda x, y: (40.4 + x, y))
        self.assertEqual((res["placed"], res["shift"], res["off_page"]), ("moved", 0.4, False))
        res, _, _ = self._run(z_gcode([[(-0.6, 20), (150, 100)]]))
        self.assertEqual((res["placed"], res["shift"], res["off_page"]), ("center", 0.0, True))
        # too wide for the page to stay as it is
        res, _, _ = self._run(z_gcode([[(-0.2, 20), (210.2, 100)]]))
        self.assertEqual((res["placed"], res["scale"], res["off_page"]), ("page", round(207 / 210.4, 4), False))
        # wider than the upright page: a landscape one, if it is not higher than that
        for height, turned in ((210.4, True), (210.6, False)):
            res, _, _ = self._run(z_gcode([[(0, 0), (210.6, height)]]))
            self.assertEqual((res["turned"], res["off_page"]), (turned, not turned))

    def test_hundredth_of_a_millimetre_is_rounding(self):
        res, _, _ = self._run(z_gcode([[(-0.009, 20), (150, 100)]]), slack=0.0101)
        self.assertEqual((res["min"][0], res["placed"], res["shift"]), (39.991, "page", 0.0))
        res, _, _ = self._run(z_gcode([[(-0.012, 20), (150, 100)]]))
        self.assertEqual((res["min"][0], res["placed"], res["shift"]), (40.0, "moved", 0.01))
        # the macros allow 0.01 mm too: what they are told must not be over the limit by that and by their own rounding
        res, _, dst = self._run(z_gcode([[(0, 0), (150, 100)]]), paper=(40.0, -61.959, 0.0), slack=0.0101)
        self.assertEqual((res["min"][1], res["corners"][0][1], res["placed"]), (-61.959, -61.95, "page"))
        with open(dst, encoding="utf-8") as fh:
            self.assertIn(" YMIN=-61.95 ", fh.readline())
        # 210 mm fit 210 mm, also when the subtraction leaves a little more and the drawing has to be moved
        self.assertGreater((46.1 + 210.0) - 46.1, 210.0)
        res, _, _ = self._run(z_gcode([[(46.1, -20), (46.1 + 210.0, 130)]]))
        self.assertEqual((res["scale"], res["min"], res["max"]), (1.0, [40.0, 53.95], [250.0, 203.95]))

    def test_moved_to_the_nearest_place(self):
        box = [[(20, 150), (120, 250)]]
        res = self._placed(box, 1.0, (40.0, 0.0, 0.0), lambda x, y: (40 + x, y - 46.05))
        self.assertEqual((res["placed"], res["shift"]), ("moved", 46.05))
        res = self._placed([[(20, 5), (120, 100)]], 1.0, SHELF, lambda x, y: (40 + x, y - 76.5 + 9.55))
        self.assertEqual((res["placed"], res["shift"]), ("moved", 9.55))
        # beside the left end of the reach
        res = self._placed([[(2, 5), (120, 100)]], 1.0, (20.0, 0.0, 0.0), lambda x, y: (26.55 + x, y))
        self.assertEqual((res["placed"], res["shift"]), ("moved", 6.55))
        # a skewed sheet moves the drawing straight back into the reach, not along its own edge
        skewed = (40.0, 0.0, 4.0)
        over = on_bed(skewed, 120, 250)[1] - 203.95
        res = self._placed(box, 1.0, skewed, lambda x, y: (on_bed(skewed, x, y)[0], on_bed(skewed, x, y)[1] - over))
        self.assertAlmostEqual(res["shift"], over, places=2)

    def test_shrunk_only_as_much_as_needed(self):
        page = [[(10, 10), (200, 10), (200, 287), (10, 287), (10, 10)], [(50, 50), (80, 90)]]
        k = 202.45 / 277  # 1.5 mm inside the front edge of the paper, up to the end of the reach
        res = self._placed(page, k, (40.0, 0.0, 0.0), lambda x, y: (145 + (x - 105) * k, 1.5 + (y - 10) * k))
        self.assertEqual((res["placed"], res["turned"], res["min"][1], res["max"][1]), ("moved", False, 1.5, 203.95))
        self.assertAlmostEqual(res["shift"], 148.5 - 1.5 - 101.225, places=2)
        k = 265.9 / 277  # on the shelf the paper goes on at both ends of the reach
        res = self._placed(page, k, SHELF, lambda x, y: (145 + (x - 105) * k, -61.95 + (y - 10) * k))
        self.assertAlmostEqual(res["shift"], 1.0, places=2)
        k = 207 / 210.4  # only the width is too much: the height keeps its middle
        res = self._placed([[(-0.2, 20), (210.2, 100)]], k, (40.0, 0.0, 0.0),
                           lambda x, y: (145 + (x - 105) * k, 60 + (y - 60) * k))
        self.assertEqual((res["placed"], res["shift"]), ("page", 0.0))

    def test_center_keeps_the_direction_of_the_page(self):
        center = {"settings": {"placement": "center"}}
        res = self._placed(self.flag, 1.0, (40.0, 0.0, 0.0), lambda x, y: (145 - 100 + x, 203.95 - 190 + y), **center)
        self.assertEqual((res["placed"], res["shift"], res["turned"]), ("center", 0.0, False))
        res = self._placed([[(3, 5), (43, 5), (43, 35)]], 1.0, (40.0, 0.0, 0.0), lambda x, y: (x + 122, y + 128.5), **center)
        self.assertEqual((res["placed"], res["shift"], res["off_page"]), ("center", 0.0, False))
        # without the shelf a page turned by 90 degrees would come out 2 % larger
        for size, turned in (((190, 277), False), ((160, 240), False), ((277, 190), True), ((240, 160), True)):
            res, _, _ = self._run(z_gcode([[(10, 10), (10 + size[0], 10 + size[1])]]), {"placement": "center"})
            self.assertEqual((res["turned"], res["placed"], res["off_page"]), (turned, "center", False), size)
            self.assertAlmostEqual(res["scale"], 202.45 / max(size), places=4)

    def test_center_landscape_is_turned_like_the_page(self):
        flag = [[(y + 40, x) for x, y in s] for s in self.flag] + [[(35, 20), (230, 20), (230, 25)]]
        mid_x, mid_y = 0.5 * (35 + 230), 0.5 * (20 + 180)
        res = self._placed(flag, 1.0, SHELF, lambda x, y: (145 - (y - mid_y), 72.0 + (x - mid_x)),
                           settings={"placement": "center"})
        self.assertEqual((res["angle"], res["turned"], res["placed"]), (90.0, True, "center"))

    def test_file_without_a4_coordinates(self):
        def off(x, y, dx=-500.0, dy=1000.0):
            return x + dx, y + dy

        for placement in ("page", "center"):
            res = self._placed([[off(*p) for p in s] for s in self.flag], 1.0, SHELF,
                               lambda x, y: (145 + x + 500 - 100, 72 + y - 1000 - 110), settings={"placement": placement})
            self.assertEqual((res["placed"], res["shift"], res["turned"], res["off_page"]), ("center", 0.0, False, True))
        k = 207 / 400
        res = self._placed([[(0, 0), (400, 0), (400, 300)]], k, (40.0, 0.0, 0.0),
                           lambda x, y: (145 + (x - 200) * k, 203.95 + (y - 300) * k))
        self.assertEqual((res["turned"], res["off_page"], res["placed"]), (False, True, "center"))
        k = 265.9 / 400  # on the shelf 1.28 times as large when it is turned
        res = self._placed([[(0, 0), (400, 0), (400, 300)]], k, SHELF,
                           lambda x, y: (145 - (y - 150) * k, 71 + (x - 200) * k))
        self.assertEqual((res["turned"], res["angle"], res["off_page"]), (True, 90.0, True))

    def test_file_without_a4_coordinates_is_turned_from_a_tenth_more(self):
        for reach_y, turned in ((1.5 + 207 * 1.099, False), (1.5 + 207 * 1.101, True)):
            res, _, _ = self._run(z_gcode([[(0, 0), (400, 50)]]), None, (0.0, 0.0, 210.0, reach_y), (0.0, 0.0, 0.0))
            self.assertEqual(res["turned"], turned)

    def test_too_big_is_refused_before_anything_is_written(self):
        small = z_gcode([[(20, 20), (60, 60)]])
        self._assert_error(small, "too_big", paper=(-200.0, 0.0, 0.0))
        self._assert_error(small, "too_big", paper=(-181.45, 0.0, 0.0))
        self._assert_error(small, "too_big", paper=(-205.0, 0.0, 10.0))
        self._assert_error(small, "too_big", area=(200.0, 5.0, 100.0, 245.0))
        err = self._assert_error(z_gcode([[(0, 0), (21000, 26000)]]), "too_big")
        self.assertEqual((err.info["width"], err.info["height"]), (21000.0, 26000.0))
        self._run(z_gcode([[(0, 0), (20000, 20000)]]))
        for paper in ((1, 2), (1, 2, 3, 4), (1, 2, float("nan")), ("a", 2, 3), 5):
            self._assert_error(small, "bad_file", paper=paper)

    def test_random_sheets_and_drawings_against_a_search(self):
        rnd = random.Random(20261224)
        seen = set()
        for i in range(700):
            ox, oy = rnd.uniform(40.0, 55.0), rnd.uniform(-62.0, -48.0)
            area = plot_area(*AXES, ox, oy)
            deg = rnd.choice((0.0, rnd.uniform(-15.0, 15.0), rnd.uniform(-3.0, 3.0)))
            corner = (rnd.uniform(10.0, 330.0), rnd.uniform(-110.0, 60.0)) if i % 3 else (250.0, rnd.choice((0.0, -76.5)))
            paper = on_bed(corner + (deg,), -210.0, 0.0) + (deg,)
            kind = rnd.randrange(5)
            w, h = ((210, 297), (297, 210), (900, 900), (120, 120), (0, 0))[kind]
            x0, y0 = (rnd.uniform(-500, 500), rnd.uniform(-500, 500)) if kind in (2, 3) else (0.0, 0.0)
            x0, y0 = x0 + rnd.uniform(0, 0.5) * w, y0 + rnd.uniform(0, 0.5) * h
            w, h = w * rnd.uniform(0.05, 0.5), h * rnd.uniform(0.05, 0.5)
            if kind == 4:  # a little wider than the page, upright or landscape
                x0, w, y0, h = -0.2, 210.4, rnd.uniform(70, 140), rnd.uniform(60, 150)
                if i % 2:
                    x0, w, y0, h = y0, h, x0, w
            elif i % 20 == 0:
                w, h = rnd.choice(((0.0, h), (w, 0.0)))
            pts = [(x0, y0), (x0 + w, y0 + h)]
            pts += [(x0 + rnd.random() * w, y0 + rnd.random() * h) for _ in range(rnd.randrange(5))]
            rnd.shuffle(pts)
            pts = [(round(x, 3), round(y, 3)) for x, y in pts]
            x0, y0, x1, y1 = (f(p[j] for p in pts) for f in (min, max) for j in (0, 1))
            w, h, mid = x1 - x0, y1 - y0, (0.5 * (x0 + x1), 0.5 * (y0 + y1))
            center = rnd.random() < 0.3

            upright, landscape = (min(x0, y0) >= -0.5 and x1 <= a + 0.5 and y1 <= b + 0.5
                                  for a, b in ((210, 297), (297, 210)))
            turned, off_page = landscape and not upright, not (upright or landscape)
            target = (105.0, 148.5) if center or off_page else (210.0 - mid[1], mid[0]) if turned else mid
            scale, dist = search_fit(paper, area, *((h, w) if turned else (w, h)), target)
            if off_page:
                other = search_fit(paper, area, h, w, target)
                if other[0] >= 1.1 * scale:
                    turned, (scale, dist) = True, other
            case = (i, paper, area, pts, center)
            settings = {"placement": "center" if center else "page", "offset_x": ox, "offset_y": oy}
            if not scale:
                self._assert_error(z_gcode([pts]), "too_big", settings, area, paper)
                seen.add("too_big")
                continue
            res, ver, _ = self._run(z_gcode([pts]), settings, area, paper)
            self.assertEqual((res["turned"], res["off_page"]), (turned, off_page), case)
            self.assertAlmostEqual(res["angle"], deg + 90.0 * turned, places=3)
            self.assertAlmostEqual(res["scale"], scale, delta=0.0001, msg=case)
            a, b = res["corners"][0], res["corners"][2]
            self.assertAlmostEqual(math.dist(a, b), scale * math.hypot(w, h), delta=0.02, msg=case)
            spot = on_page(paper, 0.5 * (a[0] + b[0]), 0.5 * (a[1] + b[1]))
            self.assertAlmostEqual(math.dist(spot, target), dist, delta=0.02, msg=case)
            placed = "center" if center or off_page else "moved" if dist > 0.005 else "page"
            self.assertEqual(res["placed"], placed, case)
            self.assertAlmostEqual(res["shift"], dist if placed == "moved" else 0.0, delta=0.02, msg=case)
            c, s = (scale * f(math.radians(res["angle"])) for f in (math.cos, math.sin))
            bed = on_bed(paper, *spot)
            line = [(x - mid[0], y - mid[1]) for x, y in pts]
            line = [(bed[0] + c * x - s * y, bed[1] + s * x + c * y) for x, y in line]
            self.assertLessEqual(max_segment_deviation(ver["segments"], [p + q for p, q in zip(line, line[1:])]), 0.02, case)
            seen.add((placed, scale < 1.0, turned))
        self.assertEqual(len(seen), 13, seen)  # too_big, and every place with and without shrinking and turning


class TestPlotConvert(ConvertCase):
    # the table is the page: a drawing in A4 coordinates keeps the numbers of its file
    area = (0.0, 0.0, 210.0, 297.0)
    paper = (0.0, 0.0, 0.0)

    def test_gcodetools_example_ignores_header_m3_and_draws_arc(self):
        gcode = (
            "%\n"
            "(Header)\n"
            "(Generated by gcodetools from Inkscape.)\n"
            "M3\n"
            "(Header end.)\n"
            "G21 (All units in mm)\n"
            "G00 Z5.000000\n"
            "G00 X10.000000 Y10.000000\n"
            "G01 Z-0.125000 F100.0(Penetrate)\n"
            "G01 X50.000000 Y10.000000 F400.000000\n"
            "G02 X50.000000 Y30.000000 Z-0.125000 I0.000000 J10.000000\n"
            "G01 X10.000000 Y30.000000\n"
            "G00 Z5.000000\n"
            "(Footer)\n"
            "M5 M2\n"
            "%\n"
        )
        res, ver, _ = self._run(gcode)
        self.assertEqual(ver["strokes"], 1)
        self.assertEqual(res["strokes"], 1)
        self.assertAlmostEqual(res["min"][0], 10.0, places=2)
        self.assertAlmostEqual(res["min"][1], 10.0, places=2)
        self.assertAlmostEqual(res["max"][0], 50.0, places=2)
        self.assertAlmostEqual(res["max"][1], 30.0, places=2)
        # Straight 40 + CW semicircle r=10 on left (x goes to 40? Wait: center (50,20), CW from (50,10) to (50,30) goes through (40,20)!)
        expected_len = 40.0 + math.pi * 10.0 + 40.0
        self.assertAlmostEqual(res["draw_mm"], expected_len, delta=0.2)
        # Verify arc points lie on circle centered at (50, 20) with r=10
        arc_segs = [s for s in ver["segments"] if not (abs(s[1] - 10.0) < 1e-3 and abs(s[3] - 10.0) < 1e-3) and not (abs(s[1] - 30.0) < 1e-3 and abs(s[3] - 30.0) < 1e-3)]
        self.assertGreater(len(arc_segs), 5)
        for x0, y0, x1, y1 in arc_segs:
            self.assertAlmostEqual(math.hypot(x0 - 50.0, y0 - 20.0), 10.0, delta=0.01)
            self.assertAlmostEqual(math.hypot(x1 - 50.0, y1 - 20.0), 10.0, delta=0.01)
            mx, my = (x0 + x1) / 2.0, (y0 + y1) / 2.0
            self.assertLessEqual(abs(10.0 - math.hypot(mx - 50.0, my - 20.0)), 0.05)

    def test_lightburn_example_modal_lines_and_s0_m5(self):
        gcode = (
            "; LightBurn 1.4.00\n"
            "G00 G17 G40 G21 G54\n"
            "G90\n"
            "M4\n"
            "G0X20Y20\n"
            "G1X60S300F6000\n"
            "Y50\n"
            "X20\n"
            "Y20\n"
            "G1S0\n"
            "G0X70Y20\n"
            "G1X90Y20S250\n"
            "S0\n"
            "M5\n"
            "G0 X0 Y0\n"
            "M2\n"
        )
        res, ver, _ = self._run(gcode, {"draw_speed": 50.0})
        self.assertEqual(res["strokes"], 2)
        self.assertEqual(ver["strokes"], 2)
        expected = [
            (20.0, 20.0, 60.0, 20.0),
            (60.0, 20.0, 60.0, 50.0),
            (60.0, 50.0, 20.0, 50.0),
            (20.0, 50.0, 20.0, 20.0),
            (70.0, 20.0, 90.0, 20.0),
        ]
        self.assertLessEqual(max_segment_deviation(ver["segments"], expected), 0.01)
        # Footer G0 X0 Y0 must not pull bounds down to 0
        self.assertAlmostEqual(res["min"][0], 20.0, places=2)
        self.assertAlmostEqual(res["min"][1], 20.0, places=2)
        self.assertAlmostEqual(res["max"][0], 90.0, places=2)
        self.assertAlmostEqual(res["max"][1], 50.0, places=2)
        self.assertAlmostEqual(res["draw_mm"], 160.0, places=2)
        self.assertAlmostEqual(res["travel_mm"], 50.0, places=2)

    def test_same_shape_in_gcodetools_and_lightburn_matches(self):
        gcodetools = (
            "M3\nG21\nG90\n"
            "G00 Z5\n"
            "G00 X10 Y10\n"
            "G01 Z-0.5 F200\n"
            "G01 X50 Y10 F1200\n"
            "G01 X50 Y40\n"
            "G01 X10 Y40\n"
            "G01 X10 Y10\n"
            "G00 Z5\n"
            "M5\n"
        )
        lightburn = (
            "G00 G17 G40 G21 G54\nG90\nM4\n"
            "G0X10Y10\n"
            "G1X50S500F1200\n"
            "Y40\nX10\nY10\n"
            "S0\nM5\n"
        )
        res_g, ver_g, _ = self._run(gcodetools)
        res_l, ver_l, _ = self._run(lightburn)
        self.assertLessEqual(max_segment_deviation(ver_g["segments"], ver_l["segments"]), 0.01)
        self.assertAlmostEqual(res_g["width"], res_l["width"], places=2)
        self.assertAlmostEqual(res_g["height"], res_l["height"], places=2)
        self.assertAlmostEqual(res_g["draw_mm"], res_l["draw_mm"], places=2)

    def test_g20_inches_scales_by_25_4(self):
        gcode = (
            "G20\nG90\n"
            "G0 Z0.2\n"
            "G0 X1 Y1\n"
            "G1 Z-0.05 F10\n"
            "G1 X3 Y1 F20\n"
            "G1 X3 Y2\n"
            "G0 Z0.2\n"
        )
        res, ver, _ = self._run(gcode)
        expected = [
            (25.4, 25.4, 76.2, 25.4),
            (76.2, 25.4, 76.2, 50.8),
        ]
        self.assertLessEqual(max_segment_deviation(ver["segments"], expected), 0.01)
        self.assertAlmostEqual(res["width"], 50.8, places=2)
        self.assertAlmostEqual(res["height"], 25.4, places=2)

    def test_g91_relative_mode(self):
        gcode = (
            "G21\nG90\nM4\n"
            "G0 X30 Y40\n"
            "G91\n"
            "G1 X25 S300 F2400\n"
            "Y15\n"
            "X-25\n"
            "Y-15\n"
            "G90\nM5\n"
        )
        res, ver, _ = self._run(gcode)
        expected = [
            (30.0, 40.0, 55.0, 40.0),
            (55.0, 40.0, 55.0, 55.0),
            (55.0, 55.0, 30.0, 55.0),
            (30.0, 55.0, 30.0, 40.0),
        ]
        self.assertLessEqual(max_segment_deviation(ver["segments"], expected), 0.01)
        self.assertAlmostEqual(res["draw_mm"], 80.0, places=2)

    def test_g92_coordinate_offset(self):
        gcode = (
            "G21\nG90\nM4\n"
            "G0 X50 Y60\n"
            "G92 X0 Y0\n"
            "G1 X20 Y0 S300 F1800\n"
            "G1 X20 Y10\n"
            "M5\n"
        )
        res, ver, _ = self._run(gcode)
        expected = [
            (50.0, 60.0, 70.0, 60.0),
            (70.0, 60.0, 70.0, 70.0),
        ]
        self.assertLessEqual(max_segment_deviation(ver["segments"], expected), 0.01)

    def test_r_arcs_minor_and_major_cw_ccw(self):
        # Minor CCW quarter arc from (100, 80) to (120, 100) with R=20 -> center (100, 100)
        gcode_minor = (
            "G21\nG90\nM4\n"
            "G0 X100 Y80\n"
            "G3 X120 Y100 R20 S300 F1800\n"
            "M5\n"
        )
        res, ver, _ = self._run(gcode_minor)
        self.assertAlmostEqual(res["draw_mm"], 0.5 * math.pi * 20.0, delta=0.1)
        for x0, y0, x1, y1 in ver["segments"]:
            self.assertAlmostEqual(math.hypot(x0 - 100.0, y0 - 100.0), 20.0, delta=0.01)
            mx, my = (x0 + x1) / 2.0, (y0 + y1) / 2.0
            self.assertLessEqual(abs(20.0 - math.hypot(mx - 100.0, my - 100.0)), 0.05)

        # Major CW arc from (100, 80) to (120, 100) with R=-20 -> 270 deg around (100, 100)
        gcode_major = (
            "G21\nG90\nM4\n"
            "G0 X100 Y80\n"
            "G2 X120 Y100 R-20 S300 F1800\n"
            "M5\n"
        )
        res2, ver2, _ = self._run(gcode_major)
        self.assertAlmostEqual(res2["draw_mm"], 1.5 * math.pi * 20.0, delta=0.2)
        for x0, y0, x1, y1 in ver2["segments"]:
            self.assertAlmostEqual(math.hypot(x0 - 100.0, y0 - 100.0), 20.0, delta=0.01)
            mx, my = (x0 + x1) / 2.0, (y0 + y1) / 2.0
            self.assertLessEqual(abs(20.0 - math.hypot(mx - 100.0, my - 100.0)), 0.05)

    def test_full_circle_and_deviation_limit(self):
        for radius in (1.0, 25.0, 80.0):
            cx, cy = 125.0, 125.0
            gcode = (
                f"G21\nG90\nM4\n"
                f"G0 X{cx - radius} Y{cy}\n"
                f"G2 I{radius} J0 S300 F2400\n"
                f"M5\n"
            )
            res, ver, _ = self._run(gcode)
            self.assertAlmostEqual(res["draw_mm"], 2.0 * math.pi * radius, delta=max(0.1, 0.005 * 2 * math.pi * radius))
            self.assertAlmostEqual(res["width"], 2.0 * radius, delta=0.1)
            self.assertAlmostEqual(res["height"], 2.0 * radius, delta=0.1)
            for x0, y0, x1, y1 in ver["segments"]:
                self.assertAlmostEqual(math.hypot(x0 - cx, y0 - cy), radius, delta=0.01)
                mx, my = (x0 + x1) / 2.0, (y0 + y1) / 2.0
                sagitta = abs(radius - math.hypot(mx - cx, my - cy))
                self.assertLessEqual(sagitta, 0.05)

    def test_all_positive_z_uses_lowest_as_down(self):
        gcode = (
            "G21\nG90\n"
            "G0 Z10\n"
            "G0 X20 Y20\n"
            "G1 Z2 F300\n"
            "G1 X60 Y20 F1500\n"
            "G0 Z10\n"
            "G0 X20 Y40\n"
            "G1 Z2\n"
            "G1 X60 Y40\n"
            "G0 Z10\n"
        )
        res, ver, _ = self._run(gcode)
        self.assertEqual(res["strokes"], 2)
        expected = [(20.0, 20.0, 60.0, 20.0), (20.0, 40.0, 60.0, 40.0)]
        self.assertLessEqual(max_segment_deviation(ver["segments"], expected), 0.01)

    def test_multipass_negative_z_all_emit_z0(self):
        gcode = (
            "G21\nG90\n"
            "G0 Z5\n"
            "G0 X20 Y20\n"
            "G1 Z-1 F300\n"
            "G1 X60 Y20 F1500\n"
            "G1 Z-2\n"
            "G1 X60 Y50\n"
            "G0 Z5\n"
            "G0 X20 Y20\n"
            "G1 Z-3\n"
            "G1 X60 Y20\n"
            "G0 Z5\n"
        )
        res, ver, dst = self._run(gcode)
        # verify_output_gcode already asserts every G1 Z is strictly Z0
        self.assertEqual(res["strokes"], 2)
        with open(dst, "r", encoding="utf-8") as f:
            text = f.read()
        self.assertNotIn("Z-", text)

    def test_print_file_rejections_and_zero_temp_allowed(self):
        # Zero heating commands must NOT reject and must NOT clobber S300
        ok_gcode = (
            "M104 S0\nM140 S0\nM109 S0\nM190 S0\n"
            "SET_HEATER_TEMPERATURE HEATER=extruder TARGET=0\n"
            "G21\nG90\nM4\n"
            "G0 X20 Y20\n"
            "G1 X50 Y20 S300 F1800\n"
            "M104 S0\n"
            "G1 X50 Y50\n"
            "M5\n"
        )
        res, _, _ = self._run(ok_gcode)
        self.assertAlmostEqual(res["draw_mm"], 60.0, places=2)

        # Rejections
        cases = [
            "G21\nG90\nM4\nG0 X10 Y10\nG1 X20 Y20 E0.5 S300\nM5\n",
            "G21\nG90\nM4\nG0X10Y10\nG1X20Y20E5S300\nM5\n",
            "G21\nG90\nM4\nG0 X10 Y10\nG1 E-2.0\nG1 X20 Y20 S300\nM5\n",
            "G9111\nG21\nG90\nM4\nG0 X10 Y10\nG1 X20 Y20 S300\nM5\n",
            "M104 S200\nG21\nG90\nM4\nG0 X10 Y10\nG1 X20 Y20 S300\nM5\n",
            "M109 S210\nG21\nG90\nM4\nG0 X10 Y10\nG1 X20 Y20 S300\nM5\n",
            "M140 S60\nG21\nG90\nM4\nG0 X10 Y10\nG1 X20 Y20 S300\nM5\n",
            "M190 S60\nG21\nG90\nM4\nG0 X10 Y10\nG1 X20 Y20 S300\nM5\n",
            "SET_HEATER_TEMPERATURE HEATER=extruder TARGET=200\nG21\nM4\nG1 X10 S300\n",
        ]
        for gc in cases:
            self._assert_error(gc, "print_file")

    def test_other_error_codes(self):
        # no_pen
        self._assert_error("G21\nG90\nG0 X10 Y10\nG1 X50 Y50 F1000\n", "no_pen")
        self._assert_error("G21\nG90\nG0 Z0\nG1 X50 Y50 F1000\n", "no_pen")
        self._assert_error("G21\nG90\nG0 Z5\nG0 X10 Y10\nG0 X50 Y50\n", "no_pen")
        self._assert_error("G21\nG90\nG1 Z-1\nG1 X50 Y50\nG1 Z-2\nG1 X60 Y60\n", "no_pen")
        # servo
        self._assert_error("G21\nG90\nM280 P0 S90\nG1 X50 Y50\nM280 P0 S0\n", "servo")
        self._assert_error("G21\nG90\nM280 S0\nG1 X50 Y50\n", "servo")
        # empty
        self._assert_error("", "empty")
        self._assert_error("; comment only\n(another)\n%\n", "empty")
        self._assert_error("G21\nG90\nG0 Z5\nG0 X10 Y10\nG1 Z-1\nG0 X50 Y50 Z5\n", "empty")  # Z and XY together: no dot
        self._assert_error("G21\nG90\nM4\nG0 X10 Y10\nG0 X50 Y50\nM5\n", "empty")
        self._assert_error("G21\nG90\nM4\nG0 X10 Y10\nG1 X50 Y50 S0\nM5\n", "empty")
        # relative_arc
        self._assert_error("G21\nG91\nM4\nG2 X10 Y0 I5 J0 S300\nM5\n", "relative_arc")
        self._assert_error("G21\nG91\nM4\nG3 X10 Y0 R10 S300\nM5\n", "relative_arc")
        # bad_file: NaN, inf, -inf, malformed, binary
        self._assert_error("G21\nG90\nM4\nG1 Xnan Y10 S300\nM5\n", "bad_file")
        self._assert_error("G21\nG90\nM4\nG1 Xinf Y10 S300\nM5\n", "bad_file")
        self._assert_error("G21\nG90\nM4\nG1 X-inf Y10 S300\nM5\n", "bad_file")
        self._assert_error("G21\nG90\nM4\nG1 X10.2.3 Y10 S300\nM5\n", "bad_file")
        self._assert_error(b"\x00\x01\x02binary\xff\xfe", "bad_file", binary=True)

    def test_m0_m1_m6_become_pause_with_pen_up(self):
        gcode = (
            "G21\nG90\nM4\n"
            "G0 X20 Y20\n"
            "G1 X50 Y20 S300 F1800\n"
            "M6 T2\n"
            "G1 X50 Y50\n"
            "M0\n"
            "G1 X20 Y50\n"
            "M1\n"
            "G1 X20 Y20\n"
            "M5\n"
        )
        res, ver, _ = self._run(gcode)
        # verify_output_gcode asserts pen is UP before every PAUSE
        self.assertEqual(res["pen_changes"], 3)
        self.assertEqual(ver["pauses"], 3)
        self.assertAlmostEqual(res["draw_mm"], 120.0, places=2)

    def test_syntax_noise_crlf_comments_linenums_checksums(self):
        gcode = (
            "\ufeff%\r\n"
            "N10 G21 (metric; units) ; trailing comment (unclosed\r\n"
            "N20G90*12\r\n"
            "N30 g0 z5 ; lift\r\n"
            "N40 g0 x20 y20 *99\r\n"
            "N50 G1 Z-0.5 F300 (plunge)\r\n"
            "N60 G1 X60 (inline) Y20 F1500*7\r\n"
            "N70 G0 Z5\r\n"
            "%\r\n"
        )
        res, ver, _ = self._run(gcode)
        expected = [(20.0, 20.0, 60.0, 20.0)]
        self.assertLessEqual(max_segment_deviation(ver["segments"], expected), 0.01)

    def test_cli_success_and_error(self):
        src_ok = os.path.join(self.tmp, "cli_ok.gcode")
        dst_ok = os.path.join(self.tmp, "cli_out.gcode")
        with open(src_ok, "w", encoding="utf-8") as f:
            f.write("G21\nG90\nM4\nG0 X20 Y20\nG1 X60 Y20 S300 F1800\nM5\n")
        payload = json.dumps({"settings": {"lift": 4.0}, "area": self.area, "paper": self.paper})
        proc = subprocess.run(
            [sys.executable, "-m", "kobra_screen.plot_convert", src_ok, dst_ok, payload],
            capture_output=True,
            text=True,
            check=False,
            cwd=SCREEN_DIR,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        lines = proc.stdout.strip().splitlines()
        self.assertEqual(len(lines), 1)
        data = json.loads(lines[0])
        self.assertAlmostEqual(data["width"], 40.0, places=2)
        self.assertEqual(data["strokes"], 1)
        self.assertEqual((data["min"], data["max"], data["placed"]), ([20.0, 20.0], [60.0, 20.0], "page"))
        verify_output_gcode(dst_ok, self.area, 4.0, DEFAULTS["draw_speed"], DEFAULTS["travel_speed"], self.paper)

        src_bad = os.path.join(self.tmp, "cli_bad.gcode")
        dst_bad = os.path.join(self.tmp, "cli_bad_out.gcode")
        with open(src_bad, "w", encoding="utf-8") as f:
            f.write("M104 S200\nG1 X10 Y10 E1\n")
        proc2 = subprocess.run(
            [sys.executable, "-m", "kobra_screen.plot_convert", src_bad, dst_bad, payload],
            capture_output=True,
            text=True,
            check=False,
            cwd=SCREEN_DIR,
        )
        self.assertEqual(proc2.returncode, 2)
        lines2 = proc2.stdout.strip().splitlines()
        self.assertEqual(len(lines2), 1)
        err_data = json.loads(lines2[0])
        self.assertEqual(err_data["error"], "print_file")
        self.assertIsInstance(err_data["info"], dict)
        self.assertFalse(os.path.exists(dst_bad))

    def test_speed_cap_and_preserve_slower_feed(self):
        gcode = (
            "G21\nG90\nM4\n"
            "G0 X20 Y20\n"
            "G1 X50 Y20 S300 F600\n"
            "G1 X50 Y50 F12000\n"
            "M5\n"
        )
        res, ver, dst = self._run(gcode, {"draw_speed": 40.0})
        with open(dst, "r", encoding="utf-8") as f:
            lines = [ln.strip() for ln in f if ln.strip().startswith("G1 X")]
        self.assertEqual(len(lines), 2)
        self.assertTrue(lines[0].endswith("F600"))
        self.assertTrue(lines[1].endswith("F2400"))

    def test_g4_dwell_and_s0_travel_and_pre_z_move(self):
        gcode_laser = (
            "G21\nG90\nM3 S300\n"
            "G0 X20 Y20\n"
            "G1 X40 Y20 F1800\n"
            "G4 S0\n"
            "G1 X40 Y40\n"
            "G1 S0\n"
            "G1 X60 Y40\n"
            "G1 X80 Y40 S300\n"
            "M5\n"
        )
        res, ver, _ = self._run(gcode_laser)
        self.assertEqual(res["strokes"], 2)
        expected = [(20.0, 20.0, 40.0, 20.0), (40.0, 20.0, 40.0, 40.0), (60.0, 40.0, 80.0, 40.0)]
        self.assertLessEqual(max_segment_deviation(ver["segments"], expected), 0.01)

        gcode_pre_z = (
            "G21\nG90\n"
            "G0 X0 Y0\n"
            "G0 Z5\n"
            "G0 X30 Y30\n"
            "G1 Z-0.2 F300\n"
            "G1 X60 Y30 F1500\n"
            "G0 Z5\n"
        )
        res_z, ver_z, _ = self._run(gcode_pre_z)
        self.assertEqual(res_z["strokes"], 1)
        self.assertAlmostEqual(res_z["min"][0], 30.0, places=2)
        self.assertLessEqual(max_segment_deviation(ver_z["segments"], [(30.0, 30.0, 60.0, 30.0)]), 0.01)

    def test_missing_file_and_degenerate_area(self):
        dst = os.path.join(self.tmp, "missing_out.gcode")
        with self.assertRaises(PlotError) as ctx:
            convert(os.path.join(self.tmp, "does_not_exist.gcode"), dst, dict(DEFAULTS), self.area)
        self.assertEqual(ctx.exception.code, "bad_file")
        self.assertFalse(os.path.exists(dst))

        self._assert_error(
            "G21\nG90\nM4\nG0 X10 Y10\nG1 X20 Y10 S300\nM5\n",
            "too_big",
            area=(200.0, 5.0, 100.0, 245.0),
        )

    def test_m3_m5_without_s_draws_and_g0_lifts(self):
        simple = "M5\nG0 X5 Y5\nM3\nG1 X30\nM5\n"
        res, ver, _ = self._run(simple)
        self.assertEqual(res["strokes"], 1)
        self.assertLessEqual(max_segment_deviation(ver["segments"], [(5.0, 5.0, 30.0, 5.0)]), 0.01)

        with_zero_heater = "M104 S0\nM5\nG0 X5 Y5\nM3\nG1 X30\nM5\n"
        res_h, ver_h, _ = self._run(with_zero_heater)
        self.assertEqual(res_h["strokes"], 1)
        self.assertLessEqual(max_segment_deviation(ver_h["segments"], [(5.0, 5.0, 30.0, 5.0)]), 0.01)

        m3_g0_lifts = "M3\nG0 X10 Y10\nG1 X40 Y10\nG0 X60 Y10\nG1 X80 Y10\nM5\n"
        res2, ver2, _ = self._run(m3_g0_lifts)
        self.assertEqual(res2["strokes"], 2)
        self.assertAlmostEqual(res2["travel_mm"], 20.0, places=2)
        expected2 = [(10.0, 10.0, 40.0, 10.0), (60.0, 10.0, 80.0, 10.0)]
        self.assertLessEqual(max_segment_deviation(ver2["segments"], expected2), 0.01)

        # Once S appears anywhere, LightBurn S>0 rule applies even before first S
        lb_later_s = "G21\nG90\nM4\nG1 X10 Y10\nG1 X40 Y10 S200\nM5\n"
        res3, ver3, _ = self._run(lb_later_s)
        self.assertEqual(res3["strokes"], 1)
        self.assertLessEqual(max_segment_deviation(ver3["segments"], [(10.0, 10.0, 40.0, 10.0)]), 0.01)

    def test_two_digit_m_compact_lines_and_g1_only_s_toggle(self):
        two_digit = (
            "G21\nG90\nM03 S30\n"
            "G0 X15 Y15\nG1 X45 Y15 F1200\n"
            "G0 X60 Y15\nG1 X80 Y15\nM05\n"
        )
        res, ver, _ = self._run(two_digit)
        self.assertEqual(res["strokes"], 2)
        expected = [(15.0, 15.0, 45.0, 15.0), (60.0, 15.0, 80.0, 15.0)]
        self.assertLessEqual(max_segment_deviation(ver["segments"], expected), 0.01)

        compact = "G21\nG90\nG00Z5\nG00X10Y10\nG01Z-1F300\nG01X40Y10F1200\nG00Z5\n"
        res_c, ver_c, _ = self._run(compact)
        self.assertEqual(res_c["strokes"], 1)
        self.assertLessEqual(max_segment_deviation(ver_c["segments"], [(10.0, 10.0, 40.0, 10.0)]), 0.01)

        g1_only = (
            "G21\nG90\nM4\n"
            "G1 X20 Y20 S0 F1800\n"
            "G1 X50 Y20 S200\n"
            "G1 X50 Y40 S0\n"
            "G1 X80 Y40 S200\n"
            "M5\n"
        )
        res_g1, ver_g1, _ = self._run(g1_only)
        self.assertEqual(res_g1["strokes"], 2)
        expected_g1 = [(20.0, 20.0, 50.0, 20.0), (50.0, 40.0, 80.0, 40.0)]
        self.assertLessEqual(max_segment_deviation(ver_g1["segments"], expected_g1), 0.01)

    def test_trailing_pen_up_moves_excluded_from_bounds(self):
        gcode = (
            "%\nM3\nG21\nG90\n"
            "G00 Z5.0000\n"
            "G00 X40.0000 Y40.0000\n"
            "G01 Z-0.1250 F100\n"
            "G01 X70.0000 Y40.0000 F400\n"
            "G01 X70.0000 Y60.0000\n"
            "G01 X40.0000 Y60.0000\n"
            "G01 X40.0000 Y40.0000\n"
            "G00 Z5.0000\n"
            "M5\n"
            "G00 X0.0000 Y0.0000\n"
            "G00 X300.0000 Y300.0000\n"
            "M2\n%\n"
        )
        res, ver, _ = self._run(gcode)
        self.assertEqual(res["min"], [40.0, 40.0])
        self.assertEqual(res["max"], [70.0, 60.0])
        self.assertAlmostEqual(res["width"], 30.0, places=2)
        self.assertAlmostEqual(res["height"], 20.0, places=2)
        self.assertEqual(ver["strokes"], 1)

    def test_non_motion_g_codes_do_not_move_and_keep_modal_motion(self):
        gcode = (
            "G21\nG90\nM4\n"
            "G0 X20 Y20\n"
            "G1 X40 Y20 S300 F1800\n"
            "G10 L2 P1 X200 Y200\n"
            "G28 X0 Y0\n"
            "G28.1 X0\n"
            "G30 X180 Y180\n"
            "G30.1\n"
            "G53 X0 Y0\n"
            "G54 X150 Y150\n"
            "G59.1 X140 Y140\n"
            "G43 H1 Z-5\n"
            "G49 Z10\n"
            "G61 X130 Y130\n"
            "G64 P0.1 X120 Y120\n"
            "G4 P50\n"
            "X60 Y20\n"
            "G92 X0 Y0\n"
            "X0 Y20\n"
            "M5\n"
        )
        res, ver, _ = self._run(gcode)
        expected = [
            (20.0, 20.0, 40.0, 20.0),
            (40.0, 20.0, 60.0, 20.0),
            (60.0, 20.0, 60.0, 40.0),
        ]
        self.assertEqual(res["strokes"], 1)
        self.assertEqual(res["min"], [20.0, 20.0])
        self.assertEqual(res["max"], [60.0, 40.0])
        self.assertLessEqual(max_segment_deviation(ver["segments"], expected), 0.01)

    def test_nested_and_unclosed_paren_comments(self):
        gcode = (
            "G21\nG90\nM4\n"
            "G0 X20 Y20 (start (corner 1))\n"
            "G1 X60 Y20 (path (1)) S300 F1200\n"
            "G1 X60 Y50 (outer (mid (inner)))\n"
            "G1 X20 Y50 (unclosed comment\n"
            "G1 X20 Y20 (unclosed (nested\n"
            "M5\n"
        )
        res, ver, _ = self._run(gcode)
        expected = [
            (20.0, 20.0, 60.0, 20.0),
            (60.0, 20.0, 60.0, 50.0),
            (60.0, 50.0, 20.0, 50.0),
            (20.0, 50.0, 20.0, 20.0),
        ]
        self.assertEqual(res["strokes"], 1)
        self.assertLessEqual(max_segment_deviation(ver["segments"], expected), 0.01)

    def test_combined_z_and_m3_m4_gcodetools_and_lightburn(self):
        lb_z0_z10 = (
            "G00 G17 G40 G21 G54\nG90\n"
            "G0 Z0\n"
            "M4\n"
            "G0 X20 Y20\n"
            "G1 X60 Y20 S300 F3000\n"
            "G0 X70 Y20\n"
            "G1 X90 Y20 S300\n"
            "G1 S0\n"
            "M5\n"
            "G0 Z10\n"
            "G0 X0 Y0\n"
            "M2\n"
        )
        res, ver, _ = self._run(lb_z0_z10)
        self.assertEqual(res["strokes"], 2)
        self.assertEqual(res["min"], [20.0, 20.0])
        self.assertEqual(res["max"], [90.0, 20.0])
        self.assertAlmostEqual(res["travel_mm"], 10.0, places=2)
        expected = [(20.0, 20.0, 60.0, 20.0), (70.0, 20.0, 90.0, 20.0)]
        self.assertLessEqual(max_segment_deviation(ver["segments"], expected), 0.01)

        lb_pos_z = (
            "G21\nG90\nG0 Z5\nM4\n"
            "G0 X20 Y20\nG1 X60 Y20 S300 F1800\n"
            "G0 X70 Y20\nG1 X90 Y20 S300\n"
            "M5\nG0 Z15\n"
        )
        res_p, ver_p, _ = self._run(lb_pos_z)
        self.assertEqual(res_p["strokes"], 2)
        self.assertLessEqual(max_segment_deviation(ver_p["segments"], expected), 0.01)

        lb_no_s_z = (
            "G21\nG90\nG0 Z0\nM3\n"
            "G0 X20 Y20\nG1 X60 Y20 F1800\n"
            "G0 X70 Y20\nG1 X90 Y20\n"
            "M5\nG1 X100 Y20\nG0 Z10\n"
        )
        res_ns, ver_ns, _ = self._run(lb_no_s_z)
        self.assertEqual(res_ns["strokes"], 2)
        self.assertLessEqual(max_segment_deviation(ver_ns["segments"], expected), 0.01)

        # Pure Z file without any M3/M4 (even with footer M5): Z alone controls pen
        pure_z = (
            "G21\nG90\n"
            "G0 Z5\nG0 X20 Y20\n"
            "G1 Z-0.5 F300\nG1 X60 Y20 F1500\n"
            "G0 Z5\nM5\n"
        )
        res_z, ver_z, _ = self._run(pure_z)
        self.assertEqual(res_z["strokes"], 1)
        self.assertLessEqual(max_segment_deviation(ver_z["segments"], [(20.0, 20.0, 60.0, 20.0)]), 0.01)

    def test_100k_lines_performance_and_constant_memory(self):
        src = os.path.join(self.tmp, "big.gcode")
        dst = os.path.join(self.tmp, "big_out.gcode")
        with open(src, "w", encoding="utf-8") as f:
            f.write("G21\nG90\nM4\nG0 X10 Y10\nG1 X11 Y10 S300 F3000\n")
            for i in range(100_000):
                x = 10.0 + (i % 200)
                y = 10.0 + ((i // 200) % 200) * 0.4
                f.write(f"X{x:.2f}Y{y:.2f}\n")
            f.write("M5\n")

        t0 = time.process_time()
        res = convert(src, dst, dict(DEFAULTS), self.area, self.paper)
        cpu_elapsed = time.process_time() - t0

        tracemalloc.start()
        convert(src, dst, dict(DEFAULTS), self.area, self.paper)
        _, peak_bytes = tracemalloc.get_traced_memory()
        tracemalloc.stop()

        self.assertLess(cpu_elapsed, 2.0, f"100k lines CPU time {cpu_elapsed:.2f}s (limit 2.0s)")
        self.assertLess(peak_bytes, 2 * 1024 * 1024, f"Peak memory {peak_bytes} bytes too high")
        self.assertEqual(res["strokes"], 1)
        self.assertTrue(os.path.exists(dst))


if __name__ == "__main__":
    unittest.main()
