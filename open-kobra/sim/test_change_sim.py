#!/usr/bin/env python3
"""Virtual printer: what happens to the PRINT when an ACE tool change goes wrong or a spool ends.

Same virtual printer as test_start_sim.py (its docstring says what is needed; exit code 77 = files missing).
Every print draws lines at its own Y; the checks look at which slot was in the extruder at which Y, the part fan,
and moves that must never happen (hot nozzle down on the part while filament is pushed).
"""
import json, os, shutil, sys, tempfile
from concurrent.futures import ThreadPoolExecutor
import test_start_sim as t

def L(y, n=12):
    return "G1 X120 Y%d F9000\nG1 Z.4 F600\n" % y + "".join("G1 X%d Y%d E1.2 F1800\n" % (120 if j % 2 else 150, y) for j in range(n))
def H(y, n=8):          # the same without a Z of its own: at the height where RESUME has put the nozzle
    return L(y, n).replace("G1 Z.4 F600\n", "")
def ABS(y, e, n=12):    # absolute extrusion (M82), starting at E=e
    return "G1 X120 Y%d F9000\nG1 Z.4 F600\n" % y + "".join("G1 X%d Y%d E%.2f F1800\n" % (120 if j % 2 else 150, y, e + 1.2 * (j + 1)) for j in range(n))
def P(*g, script=(), faults=(), want=(), endless=False, end="complete", **k):
    d = dict(t.ACE(0), plugins=["ace_faults"], files={"a.gcode": t.G(tail="".join(g) + "PRINT_END\n")}, faults=list(faults),
             script=["@TRY " + s for s in k.pop("before", [])] + ["@TRY SDCARD_PRINT_FILE FILENAME=a.gcode"] + list(script), **k)
    if endless: d["sv"] += "ace_endless_spool_enabled = True\nace_endless_spool_match_mode = 'next'\n"
    return dict(job=d, want=list(want), end=end)
FIX = "SIM_FAULT F=fixed"
PLAN = ("M106 S200\n", L(150), "T1\n", L(155))          # T0 at Y150, T1 at Y155, fan 200
A, B = (150, 0, 200), (155, 1, 200)                       # (Y, slot in the extruder, fan)
SCENARIOS = {
    "change":              P(*PLAN, want=[A, B]),
    "ace_slips":           P(*PLAN, want=[A, B], slip={0: 0.4}),
    # the old filament cannot be pulled out; Resume must not print T1's part with it
    "unload_fails_resume": P(*PLAN, want=[A, B], before=["SIM_FAULT F=pull_stuck:0:20"], script=["@TRY RESUME", "@SLEEP 5", FIX, "@TRY RESUME"]),
    "unload_fails_retry":  P(*PLAN, want=[A, B], before=["SIM_FAULT F=pull_stuck:0:20"], script=[FIX, "@TRY T1", "@TRY RESUME"]),
    # the new filament does not arrive
    "load_fails_resume":   P(*PLAN, want=[A, B], before=["SIM_FAULT F=feed_stuck:1:-60"], script=[FIX, "@TRY RESUME"]),
    "load_fails_twice":    P(*PLAN, want=[A, B], before=["SIM_FAULT F=feed_stuck:1:-60"], script=["@TRY RESUME", "@SLEEP 700", "@TRY RESUME", FIX, "@TRY RESUME"]),
    "absolute_e":          P("M82\nG92 E0\nM106 S200\n", ABS(150, 0), "T1\nG92 E0\n", ABS(155, 0), "M83\n", want=[A, B],
                             before=["SIM_FAULT F=pull_stuck:0:20"], script=["@TRY RESUME", FIX, "@TRY RESUME"]),
    # a failed Retry, later (30 mm up) a change that fails before the head has moved: Resume goes back to Z30
    "second_failure":      P(*PLAN, "G1 Z30 F600\n", H(158), "T7\n", H(160), want=[A, B, (158, 1, 200), (160, 1, 200)],
                             before=["SIM_FAULT F=feed_stuck:1:-60"], script=["@TRY T1", FIX, "@TRY T1", "@TRY RESUME", "@TRY RESUME"]),
    # fan command right before the change / the pause
    "fan_before_change":   P("M106 S0\n", L(150), "M106 S200\nT1\n", L(155), want=[(150, 0, 0), B]),
    "fan_before_pause":    P("M106 S0\n", L(150), "M106 S200\nPAUSE\n", L(155), want=[(150, 0, 0), (155, 0, 200)], script=["@TRY RESUME"]),
    # head lowered with Z- while paused: Resume goes back over the part at the parked height
    "lowered_resume":      P("M106 S200\n", L(150), "G1 Z30\nPAUSE\n", L(155), want=[A, (155, 0, 200)], part_top=30, script=["G91\nG1 Z-15 F600\nG90", "@TRY RESUME"]),
    # motors off while paused: Resume must not home, Z would come down into the part
    "motors_off_resume":   P("M106 S200\n", L(150), "PAUSE\n", L(155), want=[A], script=["@TRY M84", "@TRY RESUME", "@TRY G28", "@TRY CANCEL_PRINT"], end="cancelled"),
    # the spool ends: Resume with an empty slot stays paused, after a refill the print goes on
    "runout_resume":       P("M106 S200\n", L(150, 40), want=[A], faults=[[372, "end"]],
                             script=["@SLEEP 5", "@TRY RESUME", "@SLEEP 5", "SIM_FAULT F=refill", "@SLEEP 5", "@TRY RESUME"]),
    "runout_in_change":    P(*PLAN, want=[A, B], faults=[[404, "end"]], script=["@SLEEP 5", "SIM_FAULT F=refill", "@SLEEP 5", "@TRY RESUME"]),
    # endless spool: a button pressed during the swap waits for it; the file's T0 goes to the new slot
    "endless":             P("M106 S200\n", L(150, 40), L(155), "T0\n", L(160), endless=True, faults=[[372, "end"]], script=["@SLEEP 300"],
                             want=[A, (150, 1, 200), B, (160, 1, 200)]),
    "endless_resume":      P("M106 S200\n", L(150, 40), endless=True, faults=[[372, "end"], [385, "run", "RESUME"]], script=["@SLEEP 300"],
                             want=[A, (150, 1, 200)]),
    "endless_cancel":      P("M106 S200\n", L(150, 40), endless=True, faults=[[372, "end"], [385, "run", "CANCEL_PRINT"]], script=["@SLEEP 300"],
                             want=[A], end="cancelled"),
}

def check(sc, ev):
    bad = []; lines = {}; slot = 0; fan = 0; empty = 0.; paused = False; top = sc["job"].get("part_top", 0)
    for x in sorted((x for x in ev if "t" in x), key=lambda x: x["t"]):
        if x["k"] == "gears": slot = x["s"][0] if len(x["s"]) == 1 else None
        elif x["k"] == "fan": fan = round(x["v"] * 255)
        elif x["k"] == "macro" and x["n"] == "PAUSE": paused = True
        elif x["k"] == "mv" and "RESUME" in x["m"] and x["b"][2] < top and x["a"][0] > 200 and x["b"][0] < 160:
            bad.append("%.0f s: Resume travels through the part (top at Z%d) at Z%.1f" % (x["t"], top, x["b"][2]))
        elif x["k"] == "mv" and paused and x["a"][2] < .1: bad.append("%.0f s: nozzle was homed down to the bed at X%.0f Y%.0f, into the paused part" % (x["t"], x["a"][0], x["a"][1]))
        elif x["k"] == "jam": bad.append("slot %d was fed while another filament was still in the shared tube" % x["s"])
        elif x["k"] == "mv":
            e, dx = t.dE(x), abs(x["b"][0] - x["a"][0])
            if x["m"] and x["b"][2] < 5 and x["a"][2] > x["b"][2] + 1 and e > 3:
                bad.append("%.0f s: nozzle driven from Z%.1f down to Z%.1f while pushing %.0f mm filament" % (x["t"], x["a"][2], x["b"][2], e))
            if not x["m"] and e > .1 and x["b"][1] > 157 and x["b"][2] < 29 and "G1 Z30" in sc["job"]["files"]["a.gcode"]:
                bad.append("%.0f s: printing at Z%.1f, the part is 30 mm high" % (x["t"], x["b"][2]))
            if not x["m"] and e > .9 and dx > 20 and x["b"][1] > 149:
                if slot is None: empty += e
                else:
                    k = (round(x["b"][1]), slot, fan); lines[k] = lines.get(k, 0) + 1
    if empty > 25: bad.append("%.0f mm printed without filament" % empty)      # up to the pause after a runout
    got = [k for k, n in lines.items() if n > 3]    # a fan command is executed up to a few lines before its place in the file
    if got != [tuple(w) for w in sc["want"]]: bad.append("printed (Y, slot, fan) %s, want %s" % (got, sc["want"]))
    state = [x["s"] for x in ev if x["k"] == "msg" and "Print state changed" in x["s"]]
    if not state or not state[-1].endswith(sc["end"]): bad.append("last state: %s, want %s" % (state[-1:], sc["end"]))
    end = [x for x in ev if x["k"] == "end"]
    if not end or not end[0]["ok"]: bad.append("simulation did not end normally")
    elif end[0]["tgt"] or end[0]["btgt"]: bad.append("heaters left on: %s / %s" % (end[0]["tgt"], end[0]["btgt"]))
    return bad

def main():
    miss = [n for n, v in (("qemu-arm", t.QEMU), ("Rinkhals python root", t.PYROOT), ("device vanilla-klipper", t.VK), ("vanilla-klipper refs", t.REF)) if not v or not os.path.exists(v)]
    if miss:
        print("virtual printer (tool change): SKIPPED, missing: " + ", ".join(miss)); return 77
    if sys.argv[1:2] == ["--tree"]: t.TREE = os.path.abspath(sys.argv[2]); del sys.argv[1:3]
    names = sys.argv[1:] or list(SCENARIOS); base = tempfile.mkdtemp(prefix="kobra-sim-"); K = t.build_klippy(t.TREE, base); failed = 0
    def one(n):
        try: return check(SCENARIOS[n], t.build_and_run(n, dict(SCENARIOS[n]["job"]), t.TREE, base, K))
        except Exception as e: return ["%s: %s" % (type(e).__name__, e)]
    with ThreadPoolExecutor(max(1, min(8, (os.cpu_count() or 2) - 2))) as ex:
        for n, bad in zip(names, [one(names[0])] + list(ex.map(one, names[1:]))):
            print("%-4s %s" % ("FAIL" if bad else "ok", n)); failed += bool(bad)
            for b in bad: print("       - " + b)
    shutil.rmtree(base, ignore_errors=True)
    print("virtual printer (tool change): %d scenarios, %d failed" % (len(names), failed)); return 1 if failed else 0
if __name__ == "__main__":
    sys.exit(main())
