"""Convert Inkscape/LightBurn G-code into safe Kobra 3 plotter G-code."""

import json
import math
import os
import re
import sys
import tempfile

DEFAULTS = {
    "lift": 3.0,
    "draw_speed": 50.0,
    "travel_speed": 150.0,
    "placement": "page",
    "offset_x": 0.0,
    "offset_y": 0.0,
}

PAPER_W, PAPER_H = 210.0, 297.0  # A4, the short edge in front
AXIS_MIN, AXIS_MAX = (-19.5, -6.0), (278.5, 260.0)  # Kobra 3, for the command line
AXIS_GAP = 0.05  # so that rounding never asks for a place outside the axis limits
BED_RIGHT = 250.0
SHRINK_INSET = 1.5  # the paper edge is shown by hand: a drawing that is made smaller stays this far inside
# Left of nozzle X0 the head presses the filament cutter lever, right of the table no pen has been yet: a move that
# goes deeper into them has this speed in X at most.
SLOW_X_MM_S = 10.0
ARC_TOLERANCE_MM = 0.045
Z_PLUNGE_MAX_MM_S = 10.0

_HEATER_M_CODES = frozenset({104, 109, 140, 190, 141, 191})
_NON_SPINDLE_S_M_CODES = frozenset({104, 106, 107, 109, 140, 190, 141, 191, 204, 205, 220, 221})
_PAUSE_M_CODES = frozenset({0, 1, 6})
_PRINT_MACROS = frozenset({"PRINT_START", "START_PRINT"})
_IGNORED_MACROS = frozenset({"TURN_OFF_HEATERS"})
# Their X/Y/Z words are never a move, even next to G0-G3.
_AXIS_G_CODES = frozenset({4, 10, 28, 30, 92})
# Their X/Y/Z words are a move only if the line also names G0-G3.
_OFFSET_G_CODES = frozenset({43, 49, 52, 53, 54, 55, 56, 57, 58, 59, 61, 64})

_PAREN_RE = re.compile(r"\([^()]*\)")
_COMMENT_TAIL_RE = re.compile(r"[;(].*$", re.DOTALL)
_CHECKSUM_RE = re.compile(r"\*\d+\s*$")
_LINE_NUM_RE = re.compile(r"^[Nn]\d+\s*")
_WORD_RE = re.compile(
    r"\s*([A-Za-z])\s*([+-]?(?:(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]\d+(?!\.))?|[A-Za-z_]+))"
)
_FAST_XY_RE = re.compile(
    r"^(?:[Gg]0*([01])\s*)?[Xx]([+-]?(?:\d+(?:\.\d*)?|\.\d+))\s*[Yy]([+-]?(?:\d+(?:\.\d*)?|\.\d+))(?:\s*[Ff]([+-]?(?:\d+(?:\.\d*)?|\.\d+)))?$"
)
_TARGET_RE = re.compile(r"\bTARGET\s*=\s*(\S+)", re.IGNORECASE)
_CARDINAL_ANGLES = (0.0, 0.5 * math.pi, math.pi, 1.5 * math.pi)
_TWO_PI = 2.0 * math.pi


class PlotError(Exception):
    """Raised when an input file cannot be safely converted for plotting."""

    def __init__(self, code, info=None, message=None):
        self.code = code
        self.info = dict(info) if info else {}
        super().__init__(message or code)


def plot_area(axis_min, axis_max, offset_x, offset_y):
    """Return the bed area (x0, y0, x1, y1) the pen reaches; the axis limits are its only limits."""
    ox, oy = float(offset_x), float(offset_y)
    return (
        float(axis_min[0]) + AXIS_GAP + ox,
        float(axis_min[1]) + AXIS_GAP + oy,
        float(axis_max[0]) - AXIS_GAP + ox,
        float(axis_max[1]) - AXIS_GAP + oy,
    )


def _to_bed(paper, u, v):
    """Bed place of the page point u, v. paper is (x, y, angle): the left front corner of the sheet and its angle in
    degrees, counterclockwise."""
    x, y, deg = paper
    c, s = math.cos(math.radians(deg)), math.sin(math.radians(deg))
    return x + c * u - s * v, y + s * u + c * v


def _sheet_in_reach(paper, reach):
    """Part of the sheet the pen reaches, a convex polygon of (x, y, u, v); empty when it reaches nothing."""
    poly = [
        _to_bed(paper, u, v) + (u, v) for u, v in ((0.0, 0.0), (PAPER_W, 0.0), (PAPER_W, PAPER_H), (0.0, PAPER_H))
    ]
    for axis, sign, limit in ((0, 1.0, reach[0]), (1, 1.0, reach[1]), (0, -1.0, reach[2]), (1, -1.0, reach[3])):
        kept = []
        for p, q in zip(poly, poly[1:] + poly[:1]):
            dp, dq = sign * (p[axis] - limit), sign * (q[axis] - limit)
            if dp > 0.0:
                kept.append(p)
            if (dp > 0.0) != (dq > 0.0):
                t = dp / (dp - dq)
                kept.append(tuple(i + t * (j - i) for i, j in zip(p, q)))
        poly = kept
    return poly


def paper_from_points(front, rear, reach, front_is_corner, default):
    """Place (x, y, angle) of the A4 sheet whose right long edge was shown at two points, or None when they do not fit.

    The sheet begins at the front point (front_is_corner), or its right front corner is as far in front as the one
    of the default sheet.
    """
    (fx, fy), (rx, ry) = front, rear
    angle = math.atan2(fx - rx, ry - fy)
    if not (ry - fy >= 100.0 and abs(angle) <= math.radians(15.0)):
        return None
    if not front_is_corner:
        y = _to_bed(default, PAPER_W, 0.0)[1]
        fx, fy = fx - (y - fy) * math.tan(angle), y
    paper = (fx - PAPER_W * math.cos(angle), fy - PAPER_W * math.sin(angle), math.degrees(angle))
    widths = [p[2] for p in _sheet_in_reach(paper, reach)]
    if not widths or max(widths) - min(widths) < 0.5 * PAPER_W:  # the left edge was shown
        return None
    return paper


def paper_reach_corners(paper, reach):
    """Outermost corners (right front, right rear, left rear, left front) of the part of the sheet the pen reaches."""
    poly = _sheet_in_reach(paper, reach)
    if not poly:
        return None
    return [
        max(poly, key=lambda p: a * p[2] / PAPER_W + b * p[3] / PAPER_H)[:2]
        for a, b in ((1.0, -1.0), (1.0, 1.0), (-1.0, 1.0), (-1.0, -1.0))
    ]


def _fit(paper, area, w, h, target):
    """Largest scale (1 at most) at which a w x h drawing fits on the paper and in area, and the place of its middle
    on the page nearest to target. The scale is 0 when paper and area do not overlap."""
    px, py, deg = paper
    x0, y0, x1, y1 = area
    c, s = math.cos(math.radians(deg)), math.sin(math.radians(deg))
    ca, sa = abs(c), abs(s)
    a, b = max(0.0, 0.5 * w - 1e-6), max(0.0, 0.5 * h - 1e-6)  # 210 mm fit 210 mm in spite of rounding
    ex, ey = a * ca + b * sa, a * sa + b * ca  # half size of the turned drawing along the axes
    rx, ry = 0.5 * (x1 - x0), 0.5 * (y1 - y0)
    # from the middle of the page to the middle of the area, along the axes and along the page
    mid_x, mid_y = _to_bed(paper, 0.5 * PAPER_W, 0.5 * PAPER_H)
    dx, dy = x0 + rx - mid_x, y0 + ry - mid_y
    du, dv = c * dx + s * dy, c * dy - s * dx

    def limits(k, inset):
        """Half planes n*u + m*v <= d that hold the middle of the drawing at scale k."""
        lines = [
            (1.0, 0.0, PAPER_W - inset - k * a), (-1.0, 0.0, -inset - k * a),
            (0.0, 1.0, PAPER_H - inset - k * b), (0.0, -1.0, -inset - k * b),
        ]
        for nx, ny, d in (
            (1.0, 0.0, x1 - px - k * ex), (-1.0, 0.0, px - x0 - k * ex),
            (0.0, 1.0, y1 - py - k * ey), (0.0, -1.0, py - y0 - k * ey),
        ):
            lines.append((nx * c + ny * s, ny * c - nx * s, d))
        return lines

    def inside(spot, lines, slack):
        return all(n * spot[0] + m * spot[1] <= d + slack for n, m, d in lines)

    if inside(target, limits(1.0, 0.0), 0.01):
        return 1.0, target
    for inset in (0.0, SHRINK_INSET):
        pu, pv = 0.5 * PAPER_W - inset, 0.5 * PAPER_H - inset
        scale = 1.0
        # the drawing must fit into the paper, into the area and, seen along each side, into what they share
        for room, need in (
            (pu, a), (pv, b), (rx, ex), (ry, ey),
            (pu + rx * ca + ry * sa - abs(du), a + ex * ca + ey * sa),
            (pv + rx * sa + ry * ca - abs(dv), b + ex * sa + ey * ca),
            (rx + pu * ca + pv * sa - abs(dx), ex + a * ca + b * sa),
            (ry + pu * sa + pv * ca - abs(dy), ey + a * sa + b * ca),
        ):
            if room <= 0.0:
                return 0.0, target
            if need > room:
                scale = min(scale, room / need)
        if scale == 1.0:
            break
    # The nearest place is the target, its foot on a line or a crossing of two lines. At the largest scale only a
    # point or a piece of a line is left.
    lines = limits(scale, inset)
    tu, tv = target
    spots = [target]
    for i, (n, m, d) in enumerate(lines):
        over = n * tu + m * tv - d
        spots.append((tu - over * n, tv - over * m))
        for n2, m2, d2 in lines[:i]:
            det = n * m2 - m * n2
            if abs(det) > 1e-12:
                spots.append(((d * m2 - m * d2) / det, (n * d2 - d * n2) / det))
    return scale, min((q for q in spots if inside(q, lines, 1e-6)), key=lambda q: math.dist(q, target))


def _fmt(val):
    if abs(val) < 0.0005:
        return "0"
    s = f"{val:.3f}".rstrip("0").rstrip(".")
    return "0" if s in ("", "-0") else s


def _fmt_f(val):
    return f"{round(val):.0f}" if val >= 10.0 else _fmt(val)


def _check_extended_command(line):
    cmd = line.split(None, 1)[0].upper()
    if cmd in _PRINT_MACROS:
        raise PlotError("print_file")
    if cmd == "SET_HEATER_TEMPERATURE":
        m = _TARGET_RE.search(line)
        if m:
            raw = m.group(1)
            if "{" in raw:
                raise PlotError("print_file")
            try:
                val = float(raw)
            except ValueError as exc:
                raise PlotError("bad_file") from exc
            if not math.isfinite(val):
                raise PlotError("bad_file")
            if val > 0.0:
                raise PlotError("print_file")
        return
    if cmd not in _IGNORED_MACROS:
        raise PlotError("bad_file")


def _strip_comments(s):
    found = 1
    while found:
        s, found = _PAREN_RE.subn(" ", s)
    return _COMMENT_TAIL_RE.sub(" ", s).strip()


def _parse_gcode_line(raw_line):
    if "\x00" in raw_line:
        raise PlotError("bad_file")
    s = raw_line.lstrip("\ufeff").strip()
    if not s or s[0] == ";" or s == "%":
        return None
    if ";" in s or "(" in s:
        s = _strip_comments(s)
        if not s or s == "%":
            return None
    if "*" in s:
        s = _CHECKSUM_RE.sub("", s).strip()
    if s and s[0] in ("N", "n"):
        s = _LINE_NUM_RE.sub("", s)
    if not s:
        return None
    if len(s) >= 4 and s[0] in ("M", "m") and s[1:4] in ("117", "118") and (len(s) == 4 or s[4].isspace()):
        return None
    if len(s) >= 2 and (s[0] == "_" or (s[0].isalpha() and (s[1].isalpha() or s[1] == "_"))):
        _check_extended_command(s)
        return None

    g_codes = []
    m_codes = []
    words = {}
    pos, n = 0, len(s)
    word_match = _WORD_RE.match
    isfinite = math.isfinite
    while pos < n:
        m = word_match(s, pos)
        if m is None:
            if s[pos:].isspace():
                break
            raise PlotError("bad_file")
        pos = m.end()
        letter = m.group(1).upper()
        try:
            val = float(m.group(2))
        except ValueError as exc:
            raise PlotError("bad_file") from exc
        if not isfinite(val):
            raise PlotError("bad_file")
        if letter == "G":
            g_codes.append(val)
        elif letter == "M":
            iv = int(round(val))
            if abs(val - iv) > 1e-6:
                raise PlotError("bad_file")
            m_codes.append(iv)
        else:
            words[letter] = val
    return g_codes, m_codes, words


def _solve_arc(motion, x0, y0, x1, y1, i_val, j_val, r_val, arc_abs_ijk, g92_x, g92_y, unit_scale):
    has_ij = i_val is not None or j_val is not None
    has_r = r_val is not None
    if has_ij == has_r:
        raise PlotError("bad_file")

    if has_r:
        r_signed = r_val * unit_scale
        r = abs(r_signed)
        dx, dy = x1 - x0, y1 - y0
        d = math.hypot(dx, dy)
        if d < 1e-9 or r < 1e-9 or 2.0 * r < d - 1e-3:
            raise PlotError("bad_file")
        h = math.sqrt(max(0.0, r * r - 0.25 * d * d))
        sign = 1.0 if ((motion == 3 and r_signed > 0.0) or (motion == 2 and r_signed < 0.0)) else -1.0
        cx = 0.5 * (x0 + x1) - sign * h * dy / d
        cy = 0.5 * (y0 + y1) + sign * h * dx / d
        r0 = r1 = math.hypot(x0 - cx, y0 - cy)
    else:
        if arc_abs_ijk:
            cx = (i_val * unit_scale + g92_x) if i_val is not None else x0
            cy = (j_val * unit_scale + g92_y) if j_val is not None else y0
        else:
            cx = x0 + (i_val * unit_scale if i_val is not None else 0.0)
            cy = y0 + (j_val * unit_scale if j_val is not None else 0.0)
        r0 = math.hypot(x0 - cx, y0 - cy)
        r1 = math.hypot(x1 - cx, y1 - cy)
        if r0 < 1e-9:
            if r1 < 1e-9:
                return None
            raise PlotError("bad_file")
        if abs(r0 - r1) > max(1.0, 0.1 * max(r0, r1)):
            raise PlotError("bad_file")

    a0 = math.atan2(y0 - cy, x0 - cx)
    a1 = math.atan2(y1 - cy, x1 - cx)
    if math.hypot(x1 - x0, y1 - y0) < 1e-6:
        da = -_TWO_PI if motion == 2 else _TWO_PI
    else:
        da = a1 - a0
        if motion == 2:
            while da >= 0.0:
                da -= _TWO_PI
        else:
            while da <= 0.0:
                da += _TWO_PI
    return (cx, cy, r0, r1, a0, da)


def _arc_bounds(cx, cy, r0, r1, a0, da, x0, y0, x1, y1):
    min_x, max_x = (x0, x1) if x0 < x1 else (x1, x0)
    min_y, max_y = (y0, y1) if y0 < y1 else (y1, y0)
    r_max = max(r0, r1)
    full = abs(da) >= _TWO_PI - 1e-9
    for theta in _CARDINAL_ANGLES:
        crossed = full or (
            0.0 < ((theta - a0) % _TWO_PI) < da if da > 0.0 else 0.0 < ((a0 - theta) % _TWO_PI) < -da
        )
        if crossed:
            px, py = cx + r_max * math.cos(theta), cy + r_max * math.sin(theta)
            min_x, max_x = min(min_x, px), max(max_x, px)
            min_y, max_y = min(min_y, py), max(max_y, py)
    return (min_x, min_y, max_x, max_y)


def _arc_points(cx, cy, r0, r1, a0, da, x1, y1):
    r_max = max(r0, r1)
    if r_max <= ARC_TOLERANCE_MM:
        max_step = 0.5 * math.pi
    else:
        cos_half = max(-1.0, min(1.0, 1.0 - ARC_TOLERANCE_MM / r_max))
        max_step = min(0.5 * math.pi, 2.0 * math.acos(cos_half))
    steps = max(1, int(math.ceil(abs(da) / max_step)))
    if abs(da) >= _TWO_PI - 1e-9 and steps < 8:
        steps = 8
    dr = r1 - r0
    for k in range(1, steps):
        t = k / steps
        ang = a0 + t * da
        rk = r0 + t * dr
        yield (cx + rk * math.cos(ang), cy + rk * math.sin(ang))
    yield (x1, y1)


class _BBox:
    __slots__ = ("min_x", "min_y", "max_x", "max_y")

    def __init__(self):
        self.min_x = self.min_y = self.max_x = self.max_y = None

    def add_point(self, x, y):
        if self.min_x is None:
            self.min_x = self.max_x = x
            self.min_y = self.max_y = y
        else:
            if x < self.min_x:
                self.min_x = x
            elif x > self.max_x:
                self.max_x = x
            if y < self.min_y:
                self.min_y = y
            elif y > self.max_y:
                self.max_y = y

    def add_rect(self, x0, y0, x1, y1):
        self.add_point(x0, y0)
        self.add_point(x1, y1)


class _Emitter:
    __slots__ = (
        "write", "pen_mode_z", "use_spindle", "z_thresh", "require_s", "xf",
        "max_draw_f", "max_draw_f_str", "travel_speed", "travel_f_str",
        "plunge_f_str", "lift_str", "z_time", "cur_draw_f", "cur_draw_f_str",
        "emitted_down", "emitted_x", "emitted_y", "strokes", "pen_changes",
        "draw_mm", "travel_mm", "seconds", "out_bbox", "lever_x", "slow_left", "slow_right", "touch",
    )

    def __init__(
        self, dst_file, pen_mode_z, use_spindle, z_thresh, require_s,
        xf, lift, draw_speed, travel_speed, bounds, lever_x,
    ):
        self.lever_x = lever_x  # pen X at which the nozzle is at X0
        self.slow_left, self.slow_right = lever_x - 0.001, BED_RIGHT + 0.001
        self.write = dst_file.write
        self.pen_mode_z = pen_mode_z
        self.use_spindle = use_spindle
        self.z_thresh = z_thresh
        self.require_s = require_s
        self.xf = xf  # (a, b, tx, ty): x' = a*x - b*y + tx, y' = b*x + a*y + ty
        self.max_draw_f = draw_speed * 60.0
        self.max_draw_f_str = _fmt_f(self.max_draw_f)
        self.travel_speed = travel_speed
        self.travel_f_str = _fmt_f(travel_speed * 60.0)
        plunge_f = min(self.max_draw_f, Z_PLUNGE_MAX_MM_S * 60.0)
        self.plunge_f_str = _fmt_f(plunge_f)
        self.lift_str = _fmt(lift)
        self.z_time = lift / (plunge_f / 60.0)
        self.cur_draw_f, self.cur_draw_f_str = self.max_draw_f, self.max_draw_f_str
        self.emitted_down = False
        self.touch = None  # the file lowered the pen here and has not moved it yet
        self.emitted_x = self.emitted_y = None
        self.strokes = self.pen_changes = 0
        self.draw_mm = self.travel_mm = 0.0
        self.seconds = self.z_time
        self.out_bbox = _BBox()
        box = " ".join("%s=%.2f" % kv for kv in zip(("XMIN", "YMIN", "XMAX", "YMAX"), bounds))
        self.write(f"_OK_PLOT_START LIFT={self.lift_str} {box}\nG0 Z{self.lift_str}\n")

    def set_feed(self, cur_f):
        if cur_f < self.max_draw_f:
            self.cur_draw_f, self.cur_draw_f_str = cur_f, _fmt_f(cur_f)
        else:
            self.cur_draw_f, self.cur_draw_f_str = self.max_draw_f, self.max_draw_f_str

    def lift_pen(self, dot=False):
        if self.touch is not None:
            (x, y), self.touch = self.touch, None
            if dot and not self.emitted_down:  # lowered and lifted in one place
                if self.emitted_x is None or math.dist((x, y), (self.emitted_x, self.emitted_y)) > 1e-4:
                    self.travel_to(x, y)
                self.write(f"G1 Z0 F{self.plunge_f_str}\n")
                self.emitted_down = True
                self.strokes += 1
                self.seconds += self.z_time
                self.out_bbox.add_point(x, y)
        if self.emitted_down:
            self.write(f"G0 Z{self.lift_str}\n")
            self.emitted_down = False
            self.seconds += self.z_time

    def pause(self, count):
        self.lift_pen()
        for _ in range(count):
            self.write("PAUSE\n")
            self.pen_changes += 1

    def _slow_part(self, sx, sy, ex, ey):
        """Where the part of a move that goes deeper into a slow zone begins, and the speed (mm/s) it may have."""
        edge = self.lever_x if ex < self.slow_left else BED_RIGHT
        side = 1.0 if ex > edge else -1.0
        if (ex - sx) * side <= 0.0:
            return sx, sy, math.inf
        if (edge - sx) * side > 0.001:
            sx, sy = edge, sy + (ey - sy) * (edge - sx) / (ex - sx)
        return sx, sy, SLOW_X_MM_S * math.hypot(ex - sx, ey - sy) / abs(ex - sx)

    def travel_to(self, x, y):
        speed = self.travel_speed
        if x < self.slow_left or x > self.slow_right:
            px, py = self.emitted_x, self.emitted_y
            if px is None:  # from the middle of the table, whatever the real place is
                px, py = 0.5 * (self.lever_x + BED_RIGHT), y
            mx, my, limit = self._slow_part(px, py, x, y)
            if mx != px:
                self._travel(mx, my, speed)
            speed = min(speed, limit)
        self._travel(x, y, speed)

    def _travel(self, x, y, speed):
        if self.emitted_x is not None:
            td = math.hypot(x - self.emitted_x, y - self.emitted_y)
            self.travel_mm += td
            self.seconds += td / speed
        f_str = self.travel_f_str if speed == self.travel_speed else _fmt_f(speed * 60.0)
        self.write(f"G0 X{_fmt(x)} Y{_fmt(y)} F{f_str}\n")
        self.emitted_x, self.emitted_y = x, y

    def draw_segment(self, sx, sy, ex, ey):
        feed, feed_str = self.cur_draw_f, self.cur_draw_f_str
        if ex < self.slow_left or ex > self.slow_right:
            mx, my, limit = self._slow_part(sx, sy, ex, ey)
            if mx != sx:
                self._draw(sx, sy, mx, my, feed, feed_str)
                sx, sy = mx, my
            if feed > limit * 60.0:
                feed = limit * 60.0
                feed_str = _fmt_f(feed)
        self._draw(sx, sy, ex, ey, feed, feed_str)

    def _draw(self, sx, sy, ex, ey, feed, feed_str):
        seg_len = math.hypot(ex - sx, ey - sy)
        if seg_len <= 1e-9:
            return
        self.touch = None
        at_start = (
            self.emitted_x is not None
            and abs(sx - self.emitted_x) <= 1e-4
            and abs(sy - self.emitted_y) <= 1e-4
        )
        if self.emitted_down and not at_start:
            self.lift_pen()
        if not self.emitted_down:
            if not at_start:
                self.travel_to(sx, sy)
            self.write(f"G1 Z0 F{self.plunge_f_str}\n")
            self.emitted_down = True
            self.strokes += 1
            self.seconds += self.z_time
            self.out_bbox.add_point(sx, sy)
        fx = 0.0 if abs(ex) < 0.0005 else ex
        fy = 0.0 if abs(ey) < 0.0005 else ey
        self.write(f"G1 X{fx:.3f} Y{fy:.3f} F{feed_str}\n")
        self.emitted_x, self.emitted_y = ex, ey
        self.draw_mm += seg_len
        self.seconds += seg_len / (feed / 60.0)
        self.out_bbox.add_point(ex, ey)

    def draw_arc(self, arc, cur_x, cur_y, nx, ny):
        a, b, tx0, ty0 = self.xf
        px, py = a * cur_x - b * cur_y + tx0, b * cur_x + a * cur_y + ty0
        for ax, ay in _arc_points(*arc, nx, ny):
            tx, ty = a * ax - b * ay + tx0, b * ax + a * ay + ty0
            self.draw_segment(px, py, tx, ty)
            px, py = tx, ty

    def finish(self):
        self.lift_pen()
        self.write("_OK_PLOT_END\n")
        ob = self.out_bbox
        if ob.min_x is None:
            raise PlotError("empty")
        return {
            "min": [round(ob.min_x, 3), round(ob.min_y, 3)],
            "max": [round(ob.max_x, 3), round(ob.max_y, 3)],
            "width": round(ob.max_x - ob.min_x, 3),
            "height": round(ob.max_y - ob.min_y, 3),
            "seconds": round(self.seconds, 2),
            "strokes": self.strokes,
            "pen_changes": self.pen_changes,
            "draw_mm": round(self.draw_mm, 3),
            "travel_mm": round(self.travel_mm, 3),
        }


def _run_pass(src, emitter=None, forced_z_thresh=None):
    unit_scale = 1.0
    relative = arc_abs_ijk = spindle_on = z_seen = False
    plane = 17
    modal_motion = None
    cur_s = cur_x = cur_y = cur_z = g92_x = g92_y = g92_z = 0.0
    touch = None  # scan: the boxes that get this place when the pen is lifted before it moves
    z_min = z_max = None
    saw_spindle = saw_spindle_on = saw_spindle_s = has_xy_motion = False
    bbox_z, bbox_laser_s, bbox_laser_nos = _BBox(), _BBox(), _BBox()
    bbox_both_s, bbox_both_nos = _BBox(), _BBox()

    fast_match = _FAST_XY_RE.match
    isfinite = math.isfinite
    z_thresh = forced_z_thresh if forced_z_thresh is not None else 1e-6

    def record_z():
        nonlocal z_seen, z_min, z_max
        z_seen = True
        pz = cur_z - g92_z
        if z_min is None or pz < z_min:
            z_min = pz
        if z_max is None or pz > z_max:
            z_max = pz

    def is_pen_down(motion):
        if emitter.pen_mode_z:
            if not (z_seen and (cur_z - g92_z) <= emitter.z_thresh):
                return False
            if not emitter.use_spindle:
                return True
        return spindle_on and motion in (1, 2, 3) and (not emitter.require_s or cur_s > 0.0)

    def record_bounds(motion, x0, y0, x1, y1):
        nonlocal has_xy_motion
        has_xy_motion = True
        lit = spindle_on and motion in (1, 2, 3)
        if lit:
            bbox_laser_nos.add_rect(x0, y0, x1, y1)
            if cur_s > 0.0:
                bbox_laser_s.add_rect(x0, y0, x1, y1)
        if z_seen and (cur_z - g92_z) <= z_thresh:
            bbox_z.add_rect(x0, y0, x1, y1)
            if lit:
                bbox_both_nos.add_rect(x0, y0, x1, y1)
                if cur_s > 0.0:
                    bbox_both_s.add_rect(x0, y0, x1, y1)

    def handle_linear(motion, nx, ny, has_z=False):
        nonlocal has_xy_motion, touch
        moved = abs(nx - cur_x) > 1e-9 or abs(ny - cur_y) > 1e-9
        if emitter is None:
            if moved:
                touch = None
                record_bounds(motion, cur_x, cur_y, nx, ny)
            elif has_z and (cur_z - g92_z) <= z_thresh:
                if has_xy_motion:
                    boxes = [bbox_z] + [bbox_both_nos] * (spindle_on and motion > 0)
                    boxes += [bbox_both_s] * (len(boxes) > 1 and cur_s > 0.0)
                    if len(boxes) > len(touch or ()):  # G0 Z0, then G1 Z-1: only the second one counts for a spindle
                        touch = boxes
            elif has_z and touch:  # lifted where it was lowered: a dot
                for box in touch:
                    box.add_point(nx, ny)
                touch = None
            return
        has_xy_motion = has_xy_motion or moved
        if not is_pen_down(motion):
            emitter.lift_pen(dot=has_z and not moved and (cur_z - g92_z) > emitter.z_thresh)
        else:
            if has_z and not moved and has_xy_motion and emitter.pen_mode_z and not emitter.emitted_down:
                a, b, tx, ty = emitter.xf
                emitter.touch = (a * nx - b * ny + tx, b * nx + a * ny + ty)
            a, b, tx, ty = emitter.xf
            emitter.draw_segment(
                a * cur_x - b * cur_y + tx, b * cur_x + a * cur_y + ty,
                a * nx - b * ny + tx, b * nx + a * ny + ty,
            )

    try:
        # replace: a comment in a Windows code page must not refuse the file; outside of comments it still does
        fh = open(src, "r", encoding="utf-8", errors="replace", newline=None)
    except OSError as exc:
        raise PlotError("bad_file") from exc

    with fh:
        try:
            for raw_line in fh:
                s = raw_line.strip()
                if not s:
                    continue
                fm = fast_match(s)
                if fm is not None and (fm.group(1) is not None or modal_motion in (0, 1, None)):
                    g_str, x_str, y_str, f_str = fm.groups()
                    xv, yv = float(x_str), float(y_str)
                    if not (isfinite(xv) and isfinite(yv)):
                        raise PlotError("bad_file")
                    if f_str is not None:
                        fv = float(f_str)
                        if not isfinite(fv) or fv < 0.0:
                            raise PlotError("bad_file")
                        if emitter is not None and fv > 0.0:
                            emitter.set_feed(fv * unit_scale)
                    if g_str is not None:
                        motion = modal_motion = int(g_str)
                    else:
                        motion = 1 if modal_motion is None else modal_motion
                    nx = (cur_x + xv * unit_scale) if relative else (xv * unit_scale + g92_x)
                    ny = (cur_y + yv * unit_scale) if relative else (yv * unit_scale + g92_y)
                    handle_linear(motion, nx, ny)
                    cur_x, cur_y = nx, ny
                    continue

                parsed = _parse_gcode_line(raw_line)
                if parsed is None:
                    continue
                g_codes, m_codes, words = parsed
                x, y, z = words.get("X"), words.get("Y"), words.get("Z")
                i_val, j_val, r_val = words.get("I"), words.get("J"), words.get("R")
                f_val, s_val, e_val = words.get("F"), words.get("S"), words.get("E")

                non_motion_g = offset_g = is_g92 = is_g4 = False
                line_motion = None
                for gv in g_codes:
                    g_int = int(round(gv))
                    if abs(gv - g_int) > 1e-6:
                        if abs(gv - 90.1) < 1e-4:
                            arc_abs_ijk = True
                        elif abs(gv - 91.1) < 1e-4:
                            arc_abs_ijk = False
                        elif int(gv) in _AXIS_G_CODES:
                            non_motion_g = True
                        elif int(gv) in _OFFSET_G_CODES:
                            offset_g = True
                    elif g_int == 9111:
                        raise PlotError("print_file")
                    elif g_int in (0, 1, 2, 3):
                        modal_motion = line_motion = g_int
                    elif g_int == 20:
                        unit_scale = 25.4
                    elif g_int == 21:
                        unit_scale = 1.0
                    elif g_int == 90:
                        relative = False
                    elif g_int == 91:
                        relative = True
                    elif g_int in _AXIS_G_CODES:
                        non_motion_g = True
                        is_g92 = is_g92 or g_int == 92
                        is_g4 = is_g4 or g_int == 4
                    elif g_int in _OFFSET_G_CODES:
                        offset_g = True
                    elif g_int in (17, 18, 19):
                        plane = g_int

                m5_after = False
                pause_count = 0
                non_spindle_s = is_g4
                for mv in m_codes:
                    if mv == 280:
                        raise PlotError("servo")
                    if mv in _HEATER_M_CODES:
                        if (s_val is not None and s_val > 0.0) or (r_val is not None and r_val > 0.0):
                            raise PlotError("print_file")
                        non_spindle_s = True
                    elif mv in _NON_SPINDLE_S_M_CODES:
                        non_spindle_s = True
                    elif mv in (3, 4):
                        spindle_on = saw_spindle = saw_spindle_on = True
                    elif mv == 5:
                        saw_spindle = m5_after = True
                    elif mv in _PAUSE_M_CODES:
                        pause_count += 1

                if f_val is not None:
                    if f_val < 0.0:
                        raise PlotError("bad_file")
                    if emitter is not None and f_val > 0.0:
                        emitter.set_feed(f_val * unit_scale)

                if s_val is not None and not non_spindle_s:
                    saw_spindle_s = True
                    cur_s = s_val if s_val > 0.0 else 0.0
                    if emitter is not None and emitter.use_spindle and emitter.require_s and cur_s <= 0.0:
                        emitter.lift_pen()

                if e_val is not None and not non_motion_g:
                    raise PlotError("print_file")

                if is_g92:
                    if x is None and y is None and z is None:
                        g92_x, g92_y = cur_x, cur_y
                    else:
                        if x is not None:
                            g92_x = cur_x - x * unit_scale
                        if y is not None:
                            g92_y = cur_y - y * unit_scale
                        if z is not None:
                            g92_z = cur_z - z * unit_scale
                            record_z()
                elif (
                    not non_motion_g
                    and (line_motion is not None or not offset_g)
                    and any(v is not None for v in (x, y, z, i_val, j_val, r_val))
                ):
                    motion = line_motion if line_motion is not None else (1 if modal_motion is None else modal_motion)
                    if z is not None:
                        cur_z = (cur_z + z * unit_scale) if relative else (z * unit_scale + g92_z)
                        record_z()

                    nx = (cur_x + (x * unit_scale if x is not None else 0.0)) if relative else (
                        (x * unit_scale + g92_x) if x is not None else cur_x
                    )
                    ny = (cur_y + (y * unit_scale if y is not None else 0.0)) if relative else (
                        (y * unit_scale + g92_y) if y is not None else cur_y
                    )

                    if motion in (2, 3):
                        if relative:
                            raise PlotError("relative_arc")
                        if plane != 17:
                            raise PlotError("bad_file")
                        arc = _solve_arc(
                            motion, cur_x, cur_y, nx, ny, i_val, j_val, r_val,
                            arc_abs_ijk, g92_x, g92_y, unit_scale,
                        )
                        if arc is not None:
                            has_xy_motion, touch = True, None
                            if emitter is None:
                                record_bounds(motion, *_arc_bounds(*arc, cur_x, cur_y, nx, ny))
                            elif is_pen_down(motion):
                                emitter.draw_arc(arc, cur_x, cur_y, nx, ny)
                            else:
                                emitter.lift_pen()
                    else:
                        handle_linear(motion, nx, ny, has_z=z is not None)
                    cur_x, cur_y = nx, ny

                if m5_after:
                    spindle_on = False
                    if emitter is not None and emitter.use_spindle:
                        emitter.lift_pen()
                if pause_count and emitter is not None:
                    emitter.pause(pause_count)
        except UnicodeDecodeError as exc:
            raise PlotError("bad_file") from exc

    if emitter is not None:
        return emitter.finish()
    return {
        "z_min": z_min,
        "z_max": z_max,
        "saw_spindle": saw_spindle,
        "saw_spindle_on": saw_spindle_on,
        "saw_spindle_s": saw_spindle_s,
        "has_xy_motion": has_xy_motion,
        "bbox_z": bbox_z,
        "bbox_laser_s": bbox_laser_s,
        "bbox_laser_nos": bbox_laser_nos,
        "bbox_both_s": bbox_both_s,
        "bbox_both_nos": bbox_both_nos,
    }


def convert(src, dst, settings, area, paper=None):
    """Convert source G-code into plotter G-code at dst and return job metadata.

    area is what the pen reaches, paper the place of the A4 sheet (see _to_bed), by default at the right front corner
    of the table. A file in A4 coordinates, upright or landscape, is drawn where it is on that page; any other file,
    and every file with the placement "center", in the middle of the sheet. What does not lie on the paper and in area
    there is moved to the nearest place where it does, and made smaller only when there is none.
    """
    cfg = dict(DEFAULTS)
    if settings:
        cfg.update(settings)
    try:
        lift = float(cfg["lift"])
        draw_speed = float(cfg["draw_speed"])
        travel_speed = float(cfg["travel_speed"])
        lever_x = float(cfg["offset_x"])
        ax0, ay0, ax1, ay1 = area = tuple(float(v) for v in area)
        _, _, tilt = paper = (BED_RIGHT - PAPER_W, 0.0, 0.0) if paper is None else tuple(float(v) for v in paper)
    except (TypeError, ValueError, KeyError) as exc:
        raise PlotError("bad_file") from exc
    if not all(math.isfinite(v) for v in (lift, draw_speed, travel_speed, lever_x) + area + paper):
        raise PlotError("bad_file")
    if lift <= 0.0 or draw_speed <= 0.0 or travel_speed <= 0.0:
        raise PlotError("bad_file")

    scan = _run_pass(src)
    if not scan["has_xy_motion"]:
        raise PlotError("empty")

    z_min, z_max = scan["z_min"], scan["z_max"]
    has_z_mode = z_min is not None and (z_max - z_min) > 1e-6 and (z_min > 1e-6 or z_max > 1e-6)
    if has_z_mode:
        pen_mode_z, use_spindle = True, scan["saw_spindle_on"]
        require_s = use_spindle and scan["saw_spindle_s"]
        if z_min > 1e-6:
            z_thresh = z_min + 1e-4
            down = _run_pass(src, forced_z_thresh=z_thresh)
        else:
            z_thresh, down = 1e-6, scan
        if use_spindle:
            bbox = down["bbox_both_s"] if require_s else down["bbox_both_nos"]
        else:
            bbox = down["bbox_z"]
    elif scan["saw_spindle"]:
        pen_mode_z, use_spindle, z_thresh, require_s = False, True, 0.0, scan["saw_spindle_s"]
        bbox = scan["bbox_laser_s"] if require_s else scan["bbox_laser_nos"]
    else:
        raise PlotError("no_pen")

    if bbox.min_x is None:
        raise PlotError("empty")

    width, height = bbox.max_x - bbox.min_x, bbox.max_y - bbox.min_y
    sx, sy = 0.5 * (bbox.min_x + bbox.max_x), 0.5 * (bbox.min_y + bbox.max_y)

    def on_page(w, h):
        return bbox.min_x >= -0.5 and bbox.min_y >= -0.5 and bbox.max_x <= w + 0.5 and bbox.max_y <= h + 0.5

    upright = on_page(PAPER_W, PAPER_H)
    turned = not upright and on_page(PAPER_H, PAPER_W)
    off_page = not upright and not turned
    center = off_page or cfg["placement"] == "center"
    if center:
        target = (0.5 * PAPER_W, 0.5 * PAPER_H)
    else:
        target = (PAPER_W - sy, sx) if turned else (sx, sy)
    w, h = (height, width) if turned else (width, height)
    scale, spot = _fit(paper, area, w, h, target)
    if off_page:
        other = _fit(paper, area, h, w, target)
        if other[0] >= 1.1 * scale:
            turned, (scale, spot) = True, other
    if scale <= 0.01:
        raise PlotError("too_big", {
            "width": round(width, 2),
            "height": round(height, 2),
            "max_width": round(max(0.0, ax1 - ax0), 2),
            "max_height": round(max(0.0, ay1 - ay0), 2),
        })
    shift = 0.0 if center else round(math.dist(spot, target), 2)
    angle = tilt + (90.0 if turned else 0.0)
    a, b = scale * math.cos(math.radians(angle)), scale * math.sin(math.radians(angle))
    mid_x, mid_y = _to_bed(paper, *spot)
    xf = (a, b, mid_x - (a * sx - b * sy), mid_y - (b * sx + a * sy))
    # Held inside area: the macros allow 0.01 mm over the limit, as _fit does, but their numbers are rounded as well.
    corners = [
        (min(max(a * x - b * y + xf[2], ax0), ax1), min(max(b * x + a * y + xf[3], ay0), ay1))
        for x, y in ((bbox.min_x, bbox.min_y), (bbox.max_x, bbox.min_y), (bbox.max_x, bbox.max_y), (bbox.min_x, bbox.max_y))
    ]
    xs, ys = [c[0] for c in corners], [c[1] for c in corners]

    dst_abs = os.path.abspath(dst)
    dst_dir = os.path.dirname(dst_abs)
    os.makedirs(dst_dir, exist_ok=True)
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="\n", dir=dst_dir,
            prefix=".plot_tmp_", suffix=".gcode", delete=False,
        ) as tmp_file:
            tmp_path = tmp_file.name
            emitter = _Emitter(
                tmp_file, pen_mode_z, use_spindle, z_thresh, require_s,
                xf, lift, draw_speed, travel_speed,
                (min(xs), min(ys), max(xs), max(ys)),
                lever_x,
            )
            result = _run_pass(src, emitter=emitter)
            result["placed"] = "center" if center else "moved" if shift else "page"
            result["scale"] = round(scale, 4)
            result["angle"] = round(angle, 3)
            result["turned"] = turned
            result["shift"] = shift
            result["off_page"] = off_page
            result["corners"] = [[round(x, 3), round(y, 3)] for x, y in corners]
            if angle:  # the size of the drawing, not of the box around the turned drawing
                result["width"], result["height"] = round(width * scale, 3), round(height * scale, 3)
        os.replace(tmp_path, dst_abs)
        tmp_path = None
        return result
    except PlotError:
        raise
    except OSError as exc:
        raise PlotError("bad_file") from exc
    finally:
        if tmp_path is not None:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def _cli(argv=None):
    args = sys.argv[1:] if argv is None else list(argv)
    if len(args) < 2 or len(args) > 3:
        sys.stdout.write(json.dumps({"error": "bad_file", "info": {}}, separators=(",", ":")) + "\n")
        return 2
    try:
        payload = json.loads(args[2]) if len(args) == 3 and args[2].strip() else {}
        if not isinstance(payload, dict):
            raise PlotError("bad_file")
        cfg = dict(DEFAULTS)
        cfg.update(payload.get("settings") or {})
        area = payload.get("area")
        if area is None:
            area = plot_area(AXIS_MIN, AXIS_MAX, cfg["offset_x"], cfg["offset_y"])
        result = convert(args[0], args[1], cfg, area, payload.get("paper"))
    except PlotError as exc:
        sys.stdout.write(json.dumps({"error": exc.code, "info": exc.info}, separators=(",", ":")) + "\n")
        return 2
    except (ValueError, TypeError, KeyError):
        sys.stdout.write(json.dumps({"error": "bad_file", "info": {}}, separators=(",", ":")) + "\n")
        return 2
    sys.stdout.write(json.dumps(result, separators=(",", ":")) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())
