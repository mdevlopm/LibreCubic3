"""Front shelf for Plotter mode on the Kobra 3 (build123d).

Coordinates of the printer: X right, Y to the rear, table surface Z0, front edge of the table Y0.
The tongue lies on the table, the overhang carries on 4 mm above it; the spacer goes under the rear of the board.
Both parts are printed upside down: flat top on the print bed, no supports.
"""
from build123d import *

# ---- measure these on your printer ----
RIGHT_X = 249.0       # right edge of the shelf; the purge wiper starts right of the table, keep it inside
WIDTH = 214.0         # A4 is 210 mm
RIB_DEPTH = 10.0      # how far the ribs reach below the table surface: this much free space is needed in front
EDGE_GAP = 0.5        # between the stop pads and the front edge of the table
# ---- fixed by the software (PLOT_FRONT_PAPER_Y) ----
FRONT_Y = -76.5
# ---- shape ----
TONGUE = 60.0         # part that lies on the table
T = 4.0
RIB = 3.2
RIBS = 7
WALL = 4.0
MAGNET_D, MAGNET_H = 10.3, 3.1   # 10 x 3 mm disc magnets, optional
SPACER_Y = (150.0, 190.0)        # anywhere under the rear part of the board

LEFT_X = RIGHT_X - WIDTH


def box(x0, x1, y0, y1, z0, z1):
    return Pos(x0, y0, z0) * Box(x1 - x0, y1 - y0, z1 - z0, align=(Align.MIN,) * 3)


def magnets(xs, ys):
    return [Pos(x, y, 0) * Cylinder(MAGNET_D / 2, MAGNET_H, align=(Align.CENTER, Align.CENTER, Align.MIN))
            for x in xs for y in ys]


def make_shelf():
    part = box(LEFT_X, RIGHT_X, FRONT_Y, TONGUE, 0, T)
    part = fillet(part.edges().filter_by(Axis.Z).group_by(Axis.Y)[0], 6.0)
    # wall at the table edge: only the two end pads touch it, the middle stays clear of tabs and cables
    y_wall = -EDGE_GAP
    part += box(LEFT_X, RIGHT_X, y_wall - WALL - 2.0, y_wall - 2.0, -RIB_DEPTH, 0)
    for x in (LEFT_X, RIGHT_X - 30.0):
        part += box(x, x + 30.0, y_wall - 3.0, y_wall, -RIB_DEPTH, 0)
    # ribs, deep at the table and flat at the front
    y_front = FRONT_Y + 8.0
    for i in range(RIBS):
        x = LEFT_X + 1.0 + i * (WIDTH - 2.0 - RIB) / (RIBS - 1)
        side = Polyline((x, y_wall - 3.0, 0.5), (x, y_wall - 3.0, -RIB_DEPTH), (x, y_front, -3.0), (x, y_front, 0.5),
                        close=True)
        part += extrude(make_face(side), RIB, dir=(1, 0, 0))
    part += box(LEFT_X + 1.0, RIGHT_X - 1.0, y_front, y_front + RIB, -3.0, 0.5)
    cx = (LEFT_X + RIGHT_X) / 2
    for m in magnets((LEFT_X + 15.0, cx, RIGHT_X - 15.0), (14.0, 46.0)):
        part -= m
    return part


def make_spacer():
    part = box(LEFT_X, RIGHT_X, *SPACER_Y, 0, T)
    y = sum(SPACER_Y) / 2
    for m in magnets((LEFT_X + 15.0, (LEFT_X + RIGHT_X) / 2, RIGHT_X - 15.0), (y,)):
        part -= m
    return part


def for_print(part):
    part = Rot(180, 0, 0) * part
    bb = part.bounding_box()
    return Pos(-bb.center().X, -bb.center().Y, -bb.min.Z) * part


shelf = make_shelf()
spacer = make_spacer()
shelf_print = for_print(shelf)
spacer_print = for_print(spacer)
if "show" in globals():
    show(shelf, "shelf"); show(spacer, "spacer")
    show(shelf_print, "shelf_print"); show(spacer_print, "spacer_print")
result = shelf_print
if __name__ == "__main__" and "show" not in globals():
    export_stl(shelf_print, "front_shelf.stl")
    export_stl(spacer_print, "rear_spacer.stl")
