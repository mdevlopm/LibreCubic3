# Kobra 3 toolhead mod: pen holder, 6015 blower, 3010 hotend fan

Three printed parts for the Anycubic Kobra 3 toolhead. The pen holder is what [Plotter mode](../../README.md#plotter-mode) was made for.

![Assembly](assembly.png)

Grey: body. Red: blower holder. Yellow: pen holder. Green: front cover (not printed, not included).

## Files

They are saved in printing orientation (the face on the bed is at Z0): do not rotate them in the slicer.

| File | What | Orientation | ~g |
|---|---|---|---|
| [`body.stl`](body.stl) | Rear body, 5 mm longer at the front, with a 3010 fan duct | upside down, flat top on the bed | 58 |
| [`blower_holder.stl`](blower_holder.stl) | Slide-in holder for a 6015 blower with an air duct | upright, use a brim | 21 |
| [`pen_holder.stl`](pen_holder.stl) | For 8–12 mm pens, slides on a dovetail rail of the blower holder | upright | 15 |

The parts sit next to the hotend: use PETG or a more heat resistant material. In `body.stl` paint supports only under the top wall of the 3010 duct (8 × 32 mm, inside the body); the rest bridges.

## You also need

- 6015 blower (60 × 60 × 15 mm) and 3010 hotend fan
- 4 × M3×10 countersunk screws + 4 M3 nuts (blower holder to body)
- 2 × M3×16 cap screws (3010 fan, cut their own thread in the body)
- M3×8 set screw (locks the pen holder on its rail)
- M3 screw + nut (clamps the pen)

## Assembly

1. Fan: put the 3010 in from inside the body and fasten it through its two upper holes. Check that the screw heads do not touch the heatsink.
2. Put the blower holder on the side wall of the body, screws from outside, nuts inside. Only the nut itself fits at the two lower holes: hold it with pliers and turn the screw.
3. Slide the 6015 in from above, outlet down. It is held by the rails, not by its screw holes.
4. Slide the pen holder onto the rail **from above**, set the height and tighten the set screw. There is no stop at the bottom: it slides off while the set screw is loose.
5. Put the pen into the V and tighten the M3 screw. The tip must be lower than the nozzle.

Take the pen out for 3D printing. **Before the first move:** with the motors off, push the head slowly by hand to both ends of X and check that nothing touches; the holder stands out 25.6 mm at the side.

## What is known and what is not

- The pen is about 48 mm to the right of and 56 mm in front of the nozzle (taken from the model, good to about 6 mm). These are the defaults of Plotter mode.
- The parts were checked by calculation (strength, clearances). The author made a first drawing on a real Kobra 3 with a pen holder of this mod. The 5 mm longer body together with the front cover is only calculated, not confirmed.
- The holder is cut 12 mm shorter at the bottom so that it clears the nozzle wiper.

## Origin and license

- `blower_holder.stl` and `pen_holder.stl` are our own design (GPLv3, like this repository).
- `body.stl` is a changed version of `backpieceanycubic.stl`, a rear body shared online by someone else. **We do not know its author or its license.** If it is yours, please open an issue: we will credit you or remove the file.
- The front cover in the picture is `voronkobrafrontmulti.stl`, also by someone else. It is unchanged, so it is not included here.
