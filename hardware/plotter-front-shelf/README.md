# Front shelf for Plotter mode (Kobra 3)

The pen sits about 56 mm in front of the nozzle, so it cannot reach the last 5 cm at the rear of the bed, but it can go 62 mm past the **front** of the bed. This shelf carries the paper there: on an upright A4 sheet the pen reaches **266 mm** of the length instead of 204 mm. It is optional.

![Layout](layout.png)

| File | What | Size | Solid weight (PLA) |
|---|---|---|---|
| [`front_shelf.stl`](front_shelf.stl) | Front shelf: 60 mm lie on the bed, 76.5 mm reach past it | 214 × 136.5 × 14 mm | 168 g |
| [`rear_spacer.stl`](rear_spacer.stl) | 4 mm spacer under the rear of the board | 214 × 40 × 4 mm | 42 g |
| [`shelf.py`](shelf.py) | Source (build123d), measurements at the top | | |

> ⚠️ **There is no report of this shelf being used on a real printer yet.** The space below the front edge of the bed was not measured either: do the checks below before you print it.

## How much of the A4 sheet is drawn

With the front edge of the paper at the front edge of the shelf: the full width and 266 mm of the length. About 14.5 mm at the front and 16.5 mm at the rear stay empty. The bed travels 266 mm in total, so a bigger shelf does not help.

## Measure first

1. With the printer off, push the bed by hand all the way to the front and to the rear. In front of and below its front edge there must be **at least 15 mm** of free space, measured down from the bed surface (the ribs reach down 10 mm). If not, make `RIB_DEPTH` smaller.
2. With the bed all the way to the front, another **80 mm** in front of it must be free: table, screen, cables.
3. The right edge of the shelf is at X 249. It must not touch the nozzle wiper on the right; if it does, make `RIGHT_X` smaller.

## Printing

The files are in printing orientation (flat top on the bed), no supports. PLA or PETG, 0.2 mm layers, 4 walls, 30 % infill. Optional: glue 10 × 3 mm disc magnets (6 + 3) into the pockets at the bottom, they hold on the steel plate. Without magnets use thin double-sided tape.

## Use

1. **Plotter settings → Front shelf: Fitted.**
2. Home with an **empty bed**. With the shelf or board on it, the nozzle would hit their edge.
3. At the step "Paper & pen" push the shelf against the front edge of the bed and put the spacer at the rear. On top of them goes a stiff flat board (book, 3–5 mm MDF or acrylic), on that the paper, upright, its right edge at the right edge of the bed and its short edge at the front edge of the shelf. **Fix everything.** The board must not stick out past the right edge of the bed.
4. At the step "Paper place" the pen cannot reach the front corner: align it with the right edge and tap **Edge only**. The paper is then taken to begin at the front edge of the shelf.
5. Before the first drawing watch the bed go from end to end with the pen up (**Show frame**) and check that nothing touches.
6. **Take shelf, spacer and board off when you are done.** The nozzle hits them in a 3D print.

When you change the setting, the height of the paper changes too: the screen asks for the pen zero and the paper place again. **Measure pen position** is off while the shelf is set, because the nozzle goes down to 2 mm above the bed.

Do not lean on the front of the shelf. By calculation, without magnets and with a 700 g book on it, it tips at about 5 N at the front edge.

## Height

The nozzle cannot probe in front of the bed. The printer carries on the slope of the first three rows of the bed mesh. On two older meshes of the author's printer the same method predicted a measured row to within 0.3 mm. If lines at the front are faint or pressed, use the Z fine adjustment while drawing.

## License

Our own design, GPLv3 like this repository.
