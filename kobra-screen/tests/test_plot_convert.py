"""Tests for kobra_screen.plot_convert."""

import json
import math
import os
import subprocess
import sys
import tempfile
import time
import tracemalloc
import unittest

from kobra_screen import plot_convert
from kobra_screen.plot_convert import DEFAULTS, PlotError, convert, plot_area, rect_from_points


def verify_output_gcode(path, area, lift, max_draw_speed, max_travel_speed, turned=False):
    """Independently parse and validate converted plotter G-code.

    Returns dict with drawn segments, pauses, z_values, and travel segments.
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
            if not (ax0 - 1e-2 <= nx <= ax1 + 1e-2 and ay0 - 1e-2 <= ny <= ay1 + 1e-2):
                raise AssertionError(f"Line {idx}: travel ({nx},{ny}) outside area {area}")
            if fval <= 0 or fval > max_travel_f:
                raise AssertionError(f"Line {idx}: travel F{fval} exceeds {max_travel_f}")
            if cur_x is not None:
                travels.append((cur_x, cur_y, nx, ny))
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
            if not (ax0 - 1e-2 <= nx <= ax1 + 1e-2 and ay0 - 1e-2 <= ny <= ay1 + 1e-2):
                raise AssertionError(f"Line {idx}: draw ({nx},{ny}) outside area {area}")
            if fval <= 0 or fval > max_draw_f:
                raise AssertionError(f"Line {idx}: draw F{fval} exceeds {max_draw_f}")
            segments.append((cur_x, cur_y, nx, ny))
            cur_x, cur_y = nx, ny
        else:
            raise AssertionError(f"Line {idx}: invalid line shape {line!r}")

    if pen_down or cur_z is None or cur_z < lift - 1e-3:
        raise AssertionError(f"Pen not lifted before _OK_PLOT_END (z={cur_z})")
    xs = [v for s in segments for v in (s[0], s[2])]
    ys = [v for s in segments for v in (s[1], s[3])]
    for key, val in (("XMIN", min(xs)), ("YMIN", min(ys)), ("XMAX", max(xs)), ("YMAX", max(ys))):
        room = (val - float(head[key])) * (1 if key.endswith("MIN") else -1)
        if turned and room > -0.05:  # the header holds the turned box, which may be wider than the lines in it
            continue
        if abs(float(head[key]) - val) > 0.05:  # the start macro checks these against the reach of the pen
            raise AssertionError(f"Header {key}={head[key]}, drawn {val}")

    return {
        "segments": segments,
        "travels": travels,
        "pauses": pauses,
        "strokes": strokes,
        "line_count": len(lines),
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


class TestPlotArea(unittest.TestCase):
    def test_zero_offset_kobra3(self):
        area = plot_area((-19.5, -6.0, 0.0, 0.0), (278.5, 260.0, 260.0, 0.0), 0.0, 0.0)
        self.assertEqual(area, (0.0, 0.0, 248.0, 235.0))

    def test_positive_and_negative_offset_clamps_to_intersection(self):
        area = plot_area((0.0, 0.0), (250.0, 250.0), 20.0, -15.0)
        self.assertEqual(area, (20.0, 0.0, 250.0, 235.0))

    def test_large_offset_kobra3_range(self):
        area = plot_area((-19.5, -6.0), (278.5, 260.0), 30.0, -20.0)
        self.assertEqual(area, (15.0, 0.0, 250.0, 235.0))

    def test_cli_without_area_uses_the_reach_of_the_pen(self):
        with tempfile.TemporaryDirectory() as tmp:
            src, dst = os.path.join(tmp, "a.nc"), os.path.join(tmp, "b.gcode")
            with open(src, "w", encoding="utf-8") as fh:
                fh.write("G90\nM5\nG0 X0 Y0\nM3\nG1 X10 Y10 F600\nM5\n")
            res = subprocess.run([sys.executable, "-m", "kobra_screen.plot_convert", src, dst,
                                  '{"settings": {"offset_x": 48, "offset_y": -56}}'],
                                 capture_output=True, text=True, cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual(json.loads(res.stdout)["min"], [140.0, 97.0])

    def test_pen_holder_of_the_toolhead_mod(self):
        """Pen 48 mm right of and 56 mm in front of the nozzle: all of the table but the left 33 mm and the rear 5 cm."""
        area = plot_area((-19.5, -6.0), (278.5, 260.0), 48.0, -56.0)
        self.assertEqual(area, (33.0, 0.0, 250.0, 204.0))

    def _lines(self, strokes, offset_x, area, placement="file"):
        with tempfile.TemporaryDirectory() as tmp:
            src, dst = os.path.join(tmp, "a.nc"), os.path.join(tmp, "b.gcode")
            with open(src, "w", encoding="utf-8") as fh:
                fh.write("G21\nG90\nG0 Z5\n")
                for s in strokes:
                    fh.write("G0 X%g Y%g\nG1 Z-1\n" % s[0] + "".join("G1 X%g Y%g F3000\n" % p for p in s[1:]) + "G0 Z5\n")
            res = convert(src, dst, dict(DEFAULTS, offset_x=offset_x, offset_y=-56.0, placement=placement), area)
            with open(dst, encoding="utf-8") as fh:
                return fh.read().splitlines(), res

    def test_cutter_lever_is_pressed_slowly(self):
        area = plot_area((-19.5, -6.0), (278.5, 260.0), 48.0, -56.0)
        lines, res = self._lines([[(58, 10), (38, 30), (38, 60), (58, 60)], [(40, 100), (60, 100)]], 48.0, area)
        self.assertEqual(lines[2:-1], [
            "G0 X58 Y10 F9000", "G1 Z0 F600",
            "G1 X48.000 Y20.000 F3000", "G1 X38.000 Y30.000 F600",   # into the lever: split at the nozzle's X0
            "G1 X38.000 Y60.000 F3000", "G1 X58.000 Y60.000 F3000",  # along and out of it: full speed
            "G0 Z3", "G0 X48 Y82.222 F9000", "G0 X40 Y100 F600", "G1 Z0 F600", "G1 X60.000 Y100.000 F3000", "G0 Z3"])
        self.assertAlmostEqual(res["draw_mm"], 2 * 200 ** 0.5 + 30 + 20 + 20, places=2)
        self.assertEqual(res["strokes"], 2)

    def test_first_travel_into_the_lever_is_split_too(self):
        area = plot_area((-19.5, -6.0), (278.5, 260.0), 48.0, -56.0)
        lines, _ = self._lines([[(35, 20), (60, 20)]], 48.0, area)
        self.assertEqual(lines[2:4], ["G0 X48 Y20 F9000", "G0 X35 Y20 F600"])

    def test_center_is_the_middle_of_a4_at_the_right_edge(self):
        area = plot_area((-19.5, -6.0), (278.5, 260.0), 48.0, -56.0)
        for width, x0 in ((100, 95.0), (210, 40.0), (217, 33.0)):
            _, res = self._lines([[(0, 0), (width, 50)]], 48.0, area, "center")
            self.assertEqual(res["min"], [x0, 77.0])

    def test_defaults_keys(self):
        self.assertEqual(
            DEFAULTS,
            {
                "lift": 3.0,
                "draw_speed": 50.0,
                "travel_speed": 150.0,
                "placement": "center",
                "offset_x": 0.0,
                "offset_y": 0.0,
            },
        )


class TestPlotConvert(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = self._tmp.name
        self.area = (5.0, 5.0, 245.0, 245.0)

    def tearDown(self):
        self._tmp.cleanup()

    def _run(self, gcode, settings=None, area=None):
        src = os.path.join(self.tmp, "in.gcode")
        dst = os.path.join(self.tmp, "out.gcode")
        with open(src, "w", encoding="utf-8", newline="") as f:
            f.write(gcode)
        cfg = dict(DEFAULTS)
        if settings:
            cfg.update(settings)
        use_area = self.area if area is None else area
        res = convert(src, dst, cfg, use_area)
        verified = verify_output_gcode(
            dst,
            use_area,
            cfg["lift"],
            cfg["draw_speed"],
            cfg["travel_speed"],
        )
        return res, verified, dst

    def _assert_error(self, gcode, expected_code, settings=None, area=None, binary=False):
        src = os.path.join(self.tmp, "bad.gcode")
        dst = os.path.join(self.tmp, "bad_out.gcode")
        if binary:
            with open(src, "wb") as f:
                f.write(gcode)
        else:
            with open(src, "w", encoding="utf-8", newline="") as f:
                f.write(gcode)
        cfg = dict(DEFAULTS)
        if settings:
            cfg.update(settings)
        use_area = self.area if area is None else area
        with self.assertRaises(PlotError) as ctx:
            convert(src, dst, cfg, use_area)
        self.assertEqual(ctx.exception.code, expected_code)
        self.assertFalse(os.path.exists(dst), "dst must not exist after PlotError")
        leftovers = [n for n in os.listdir(self.tmp) if n.startswith(".plot_tmp_")]
        self.assertEqual(leftovers, [], f"Leftover temp files: {leftovers}")
        return ctx.exception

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
        res, ver, _ = self._run(gcode, {"placement": "file"})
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
        res, ver, _ = self._run(gcode, {"placement": "file", "draw_speed": 50.0})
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
        res, ver, _ = self._run(gcode, {"placement": "file"})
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
        res, ver, _ = self._run(gcode, {"placement": "file"})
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
        res, ver, _ = self._run(gcode, {"placement": "file"})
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
        res, ver, _ = self._run(gcode_minor, {"placement": "file"})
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
        res2, ver2, _ = self._run(gcode_major, {"placement": "file"})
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
            res, ver, _ = self._run(gcode, {"placement": "file"})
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
        res, ver, _ = self._run(gcode, {"placement": "file"})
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
        res, ver, dst = self._run(gcode, {"placement": "file"})
        # verify_output_gcode already asserts every G1 Z is strictly Z0
        self.assertEqual(res["strokes"], 2)
        with open(dst, "r", encoding="utf-8") as f:
            text = f.read()
        self.assertNotIn("Z-", text)

    def test_placement_center_vs_file(self):
        gcode = (
            "G21\nG90\nM4\n"
            "G0 X-10 Y-20\n"
            "G1 X30 Y-20 S300 F1800\n"
            "G1 X30 Y10\n"
            "M5\n"
        )
        # Width=40, Height=30. Area=(5, 5, 245, 245) -> A4 at the right edge: X145, middle Y125
        res_c, ver_c, _ = self._run(gcode, {"placement": "center"})
        self.assertAlmostEqual(res_c["min"][0], 125.0, places=2)
        self.assertAlmostEqual(res_c["max"][0], 165.0, places=2)
        self.assertAlmostEqual(res_c["min"][1], 110.0, places=2)
        self.assertAlmostEqual(res_c["max"][1], 140.0, places=2)
        self.assertAlmostEqual(res_c["width"], 40.0, places=2)
        self.assertAlmostEqual(res_c["height"], 30.0, places=2)

        # Same file in file/origin placement fails because X=-10 < 5
        err = self._assert_error(gcode, "too_big", {"placement": "file"})
        self.assertAlmostEqual(err.info["width"], 40.0, places=1)
        self.assertAlmostEqual(err.info["height"], 30.0, places=1)
        self.assertAlmostEqual(err.info["max_width"], 240.0, places=1)
        self.assertAlmostEqual(err.info["max_height"], 240.0, places=1)

    def test_rect_from_shown_corners(self):
        def turned(points, deg, tx, ty):
            c, s = math.cos(math.radians(deg)), math.sin(math.radians(deg))
            return [(c * x - s * y + tx, s * x + c * y + ty) for x, y in points]

        for deg in (0.0, 7.0, -30.0):
            got = rect_from_points(turned([(-50, -40), (50, -40), (50, 40), (-50, 40)], deg, 120.0, 90.0))
            for value, want in zip(got, (120.0, 90.0, 100.0, 80.0, deg)):
                self.assertAlmostEqual(value, want, places=6)
        # sloppy corners: the sheet stays inside all of them
        quad = turned([(-52, -40), (50, -43), (47, 41), (-50, 44)], 5.0, 120.0, 90.0)
        cx, cy, w, h, deg = rect_from_points(quad)
        for x, y in turned([(-w / 2, -h / 2), (w / 2, -h / 2), (w / 2, h / 2), (-w / 2, h / 2)], deg, cx, cy):
            for (ax, ay), (bx, by) in zip(quad, quad[1:] + quad[:1]):
                self.assertGreaterEqual((bx - ax) * (y - ay) - (by - ay) * (x - ax), -1e-6)
        self.assertGreater(w * h, 90 * 75)
        square = [(0, 0), (50, 0), (50, 50), (0, 50)]
        for bad in ([square[i] for i in (1, 0, 3, 2)], [square[i] for i in (3, 2, 1, 0)], [square[i] for i in (0, 2, 1, 3)],
                    [square[i] for i in (1, 2, 3, 0)], [(0, 0), (9, 0), (9, 50), (0, 50)], square[:3],
                    [(float("nan"), 0)] + square[1:]):
            self.assertIsNone(rect_from_points(bad), bad)

    def test_drawing_is_fitted_and_turned_into_the_shown_area(self):
        gcode = ("G21\nG90\nG0 Z5\nG0 X0 Y0\nG1 Z-1\nG1 X100 Y0 F1800\nG1 X100 Y60\nG0 Z5\n"
                 "G0 X20 Y30\nG1 Z-1\nG2 X60 Y30 I20 J0\nG0 Z5\n")
        for rect, scale in (((120.0, 90.0, 50.0, 80.0, 10.0), 0.5), ((120.0, 90.0, 180.0, 30.0, -20.0), 0.5),
                            ((120.0, 90.0, 150.0, 100.0, 15.0), 1.0)):
            src, dst = os.path.join(self.tmp, "r.gcode"), os.path.join(self.tmp, "r_out.gcode")
            with open(src, "w", encoding="utf-8") as fh:
                fh.write(gcode)
            res = convert(src, dst, dict(DEFAULTS), self.area, rect)
            ver = verify_output_gcode(dst, self.area, 3.0, 50.0, 150.0, turned=True)
            c, s = math.cos(math.radians(rect[4])), math.sin(math.radians(rect[4]))

            def put(x, y):
                u, v = (x - 50.0) * scale, (y - 30.0) * scale
                return rect[0] + c * u - s * v, rect[1] + s * u + c * v

            arc = [put(40 - 20 * math.cos(math.pi * i / 200), 30 + 20 * math.sin(math.pi * i / 200)) for i in range(201)]
            line = [put(0, 0), put(100, 0), put(100, 60)]
            want = [a + b for path in (line, arc) for a, b in zip(path, path[1:])]
            self.assertLessEqual(max_segment_deviation(ver["segments"], want), 0.05)
            self.assertEqual((res["scale"], res["angle"]), (scale, rect[4]))
            self.assertEqual((res["width"], res["height"]), (100 * scale, 60 * scale))
            for got, xy in zip(res["corners"], ((0, 0), (100, 0), (100, 60), (0, 60))):
                self.assertLess(math.dist(got, put(*xy)), 0.001)
        with self.assertRaises(PlotError):  # an area the pen does not reach is refused, never drawn cut off
            convert(src, dst, dict(DEFAULTS), (100.0, 80.0, 140.0, 100.0), (120.0, 90.0, 150.0, 100.0, 0.0))
        with self.assertRaises(PlotError):
            convert(src, dst, dict(DEFAULTS), self.area, [1, 2, 3])

    def test_too_big_dimensions(self):
        gcode = (
            "G21\nG90\nM4\n"
            "G0 X0 Y0\n"
            "G1 X260 Y0 S300 F1800\n"
            "G1 X260 Y100\n"
            "M5\n"
        )
        res, _, _ = self._run(gcode)  # "center" makes it smaller
        self.assertAlmostEqual(res["scale"], 240.0 / 260.0, places=3)
        self.assertEqual((res["min"], res["max"]), ([5.0, 78.846], [245.0, 171.154]))
        err = self._assert_error(gcode, "too_big", {"placement": "file"})
        self.assertAlmostEqual(err.info["width"], 260.0, places=1)
        self.assertAlmostEqual(err.info["height"], 100.0, places=1)
        self.assertAlmostEqual(err.info["max_width"], 240.0, places=1)
        self.assertAlmostEqual(err.info["max_height"], 240.0, places=1)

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
        res, _, _ = self._run(ok_gcode, {"placement": "file"})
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
        self._assert_error("G21\nG90\nG0 Z5\nG0 X10 Y10\nG1 Z-1\nG0 Z5\nG0 X50 Y50\n", "empty")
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
        res, ver, _ = self._run(gcode, {"placement": "file"})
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
        res, ver, _ = self._run(gcode, {"placement": "file"})
        expected = [(20.0, 20.0, 60.0, 20.0)]
        self.assertLessEqual(max_segment_deviation(ver["segments"], expected), 0.01)

    def test_cli_success_and_error(self):
        src_ok = os.path.join(self.tmp, "cli_ok.gcode")
        dst_ok = os.path.join(self.tmp, "cli_out.gcode")
        with open(src_ok, "w", encoding="utf-8") as f:
            f.write("G21\nG90\nM4\nG0 X20 Y20\nG1 X60 Y20 S300 F1800\nM5\n")
        payload = json.dumps({"settings": {"lift": 4.0, "placement": "file"}, "area": [5, 5, 245, 245]})
        proc = subprocess.run(
            [sys.executable, "-m", "kobra_screen.plot_convert", src_ok, dst_ok, payload],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        lines = proc.stdout.strip().splitlines()
        self.assertEqual(len(lines), 1)
        data = json.loads(lines[0])
        self.assertAlmostEqual(data["width"], 40.0, places=2)
        self.assertEqual(data["strokes"], 1)
        verify_output_gcode(dst_ok, (5, 5, 245, 245), 4.0, DEFAULTS["draw_speed"], DEFAULTS["travel_speed"])

        src_bad = os.path.join(self.tmp, "cli_bad.gcode")
        dst_bad = os.path.join(self.tmp, "cli_bad_out.gcode")
        with open(src_bad, "w", encoding="utf-8") as f:
            f.write("M104 S200\nG1 X10 Y10 E1\n")
        proc2 = subprocess.run(
            [sys.executable, "-m", "kobra_screen.plot_convert", src_bad, dst_bad, payload],
            capture_output=True,
            text=True,
            check=False,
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
        res, ver, dst = self._run(gcode, {"placement": "file", "draw_speed": 40.0})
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
        res, ver, _ = self._run(gcode_laser, {"placement": "file"})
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
        res_z, ver_z, _ = self._run(gcode_pre_z, {"placement": "file"})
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
        res, ver, _ = self._run(simple, {"placement": "file"})
        self.assertEqual(res["strokes"], 1)
        self.assertLessEqual(max_segment_deviation(ver["segments"], [(5.0, 5.0, 30.0, 5.0)]), 0.01)

        with_zero_heater = "M104 S0\nM5\nG0 X5 Y5\nM3\nG1 X30\nM5\n"
        res_h, ver_h, _ = self._run(with_zero_heater, {"placement": "file"})
        self.assertEqual(res_h["strokes"], 1)
        self.assertLessEqual(max_segment_deviation(ver_h["segments"], [(5.0, 5.0, 30.0, 5.0)]), 0.01)

        m3_g0_lifts = "M3\nG0 X10 Y10\nG1 X40 Y10\nG0 X60 Y10\nG1 X80 Y10\nM5\n"
        res2, ver2, _ = self._run(m3_g0_lifts, {"placement": "file"})
        self.assertEqual(res2["strokes"], 2)
        self.assertAlmostEqual(res2["travel_mm"], 20.0, places=2)
        expected2 = [(10.0, 10.0, 40.0, 10.0), (60.0, 10.0, 80.0, 10.0)]
        self.assertLessEqual(max_segment_deviation(ver2["segments"], expected2), 0.01)

        # Once S appears anywhere, LightBurn S>0 rule applies even before first S
        lb_later_s = "G21\nG90\nM4\nG1 X10 Y10\nG1 X40 Y10 S200\nM5\n"
        res3, ver3, _ = self._run(lb_later_s, {"placement": "file"})
        self.assertEqual(res3["strokes"], 1)
        self.assertLessEqual(max_segment_deviation(ver3["segments"], [(10.0, 10.0, 40.0, 10.0)]), 0.01)

    def test_two_digit_m_compact_lines_and_g1_only_s_toggle(self):
        two_digit = (
            "G21\nG90\nM03 S30\n"
            "G0 X15 Y15\nG1 X45 Y15 F1200\n"
            "G0 X60 Y15\nG1 X80 Y15\nM05\n"
        )
        res, ver, _ = self._run(two_digit, {"placement": "file"})
        self.assertEqual(res["strokes"], 2)
        expected = [(15.0, 15.0, 45.0, 15.0), (60.0, 15.0, 80.0, 15.0)]
        self.assertLessEqual(max_segment_deviation(ver["segments"], expected), 0.01)

        compact = "G21\nG90\nG00Z5\nG00X10Y10\nG01Z-1F300\nG01X40Y10F1200\nG00Z5\n"
        res_c, ver_c, _ = self._run(compact, {"placement": "file"})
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
        res_g1, ver_g1, _ = self._run(g1_only, {"placement": "file"})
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
        res, ver, _ = self._run(gcode, {"placement": "file"})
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
        res, ver, _ = self._run(gcode, {"placement": "file"})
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
        res, ver, _ = self._run(gcode, {"placement": "file"})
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
        res, ver, _ = self._run(lb_z0_z10, {"placement": "file"})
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
        res_p, ver_p, _ = self._run(lb_pos_z, {"placement": "file"})
        self.assertEqual(res_p["strokes"], 2)
        self.assertLessEqual(max_segment_deviation(ver_p["segments"], expected), 0.01)

        lb_no_s_z = (
            "G21\nG90\nG0 Z0\nM3\n"
            "G0 X20 Y20\nG1 X60 Y20 F1800\n"
            "G0 X70 Y20\nG1 X90 Y20\n"
            "M5\nG1 X100 Y20\nG0 Z10\n"
        )
        res_ns, ver_ns, _ = self._run(lb_no_s_z, {"placement": "file"})
        self.assertEqual(res_ns["strokes"], 2)
        self.assertLessEqual(max_segment_deviation(ver_ns["segments"], expected), 0.01)

        # Pure Z file without any M3/M4 (even with footer M5): Z alone controls pen
        pure_z = (
            "G21\nG90\n"
            "G0 Z5\nG0 X20 Y20\n"
            "G1 Z-0.5 F300\nG1 X60 Y20 F1500\n"
            "G0 Z5\nM5\n"
        )
        res_z, ver_z, _ = self._run(pure_z, {"placement": "file"})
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
        res = convert(src, dst, dict(DEFAULTS), self.area)
        cpu_elapsed = time.process_time() - t0

        tracemalloc.start()
        convert(src, dst, dict(DEFAULTS), self.area)
        _, peak_bytes = tracemalloc.get_traced_memory()
        tracemalloc.stop()

        self.assertLess(cpu_elapsed, 2.0, f"100k lines CPU time {cpu_elapsed:.2f}s (limit 2.0s)")
        self.assertLess(peak_bytes, 2 * 1024 * 1024, f"Peak memory {peak_bytes} bytes too high")
        self.assertEqual(res["strokes"], 1)
        self.assertTrue(os.path.exists(dst))


if __name__ == "__main__":
    unittest.main()
