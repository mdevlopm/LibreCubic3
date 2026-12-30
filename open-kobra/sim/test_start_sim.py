#!/usr/bin/env python3
"""Runs whole print starts on a virtual Kobra 3 and checks the motion that was really executed.

The printer's own klippy (from the device dump) runs under qemu-arm with the printer's Python, the real
vanilla-klipper / leviq3 / open_kobra_homing configs and the real ACE driver talking to an emulated ACE
Pro. Only time, heaters, probe contact and the filament path are simulated (sim_klippy.py, fake_ace.py).

    python3 open-kobra/sim/test_start_sim.py [--tree DIR] [--keep DIR] [scenario ...]

Exit code 0: all passed, 1: a check failed, 77: the printer files needed for the simulation are missing.
Override the search with KOBRA_SIM_PYROOT (Rinkhals root), KOBRA_SIM_VK (vanilla-klipper app dir from the
device, with klippy/ and lib/) and KOBRA_SIM_REF (vanilla-klipper config files).
"""
import argparse, glob, json, os, re, shutil, subprocess, sys, tempfile
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
TREE = os.path.dirname(os.path.dirname(HERE))
MIN_BLOB = 65.0     # mm of filament that must hang on the nozzle when the poop is thrown
LIMITS = dict(accel=20000.0, vmax=600.0)

def main_root():
    r = subprocess.run(["git", "-C", TREE, "rev-parse", "--path-format=absolute", "--git-common-dir"], capture_output=True, text=True)
    return os.path.dirname(r.stdout.strip()) if r.returncode == 0 else TREE

def first(env, *pats):
    if os.environ.get(env):
        return os.environ[env]
    for p in pats:
        for d in sorted(glob.glob(p)):
            return d
    return None

ROOT = main_root()
_c = "kobra-screen/tools/lvgl_sim/.cache/rinkhals/rinkhals"
PYROOT = first("KOBRA_SIM_PYROOT", "%s/%s" % (TREE, _c), "%s/%s" % (ROOT, _c), "%s/.claude/worktrees/*/%s" % (ROOT, _c))
VK = first("KOBRA_SIM_VK", ROOT + "/dump/*/extracted/useremain/useremain/home/rinkhals/apps/vanilla-klipper")
REF = first("KOBRA_SIM_REF", ROOT + "/refs/vanilla-klipper-app")
QEMU = shutil.which("qemu-arm-static") or shutil.which("qemu-arm")

# ------------------------------------------------------------------ scenarios
SLICER = """G9111 bedTemp=%d extruderTemp=%d%s
M117
M900 K0.051
G90
G21
M83
%s
M106 S0
G1 E-2 F4800
SET_VELOCITY_LIMIT ACCEL=15000 ACCEL_TO_DECEL=7500 SQUARE_CORNER_VELOCITY=12
G1 X95.362 Y125.022 F24000
G1 Z.2
G1 E2 F4800
G1 F2700
G1 X95.363 Y121.439 E.12937
G1 X126.763 Y118.029 E1.08617
"""
OBJ = "EXCLUDE_OBJECT_DEFINE NAME=BENCHY CENTER=125,125 POLYGON=[[95,110],[155,110],[155,145],[95,145]]\n"
def G(t=230, bed=70, tool="T0", extra="", obj=True, tail=""):
    return (OBJ if obj else "") + SLICER % (bed, t, extra, tool) + tail
INV = "ace_inventory_0 = [" + ", ".join(
    "{'status': 'ready', 'color': [%d, 0, 0], 'material': 'PLA', 'temp': 210, 'rfid': False}" % (i * 60) for i in range(4)) + "]\n"
def ACE(slot, index=None, **k):
    index = slot if index is None else index
    d = dict(ace=True, plugins=["fake_ace"], loaded_slot=slot, filament=slot >= 0,
             sv="[Variables]\nace_current_index = %d\nace_filament_pos = '%s'\n%s" % (index, "nozzle" if index >= 0 else "bowden", INV))
    d.update(k)
    return d
PRINT = ["SDCARD_PRINT_FILE FILENAME=a.gcode"]
def P(g, script=PRINT, expect="ok", **k):
    return dict(k, files={"a.gcode": g}, script=script, expect=expect)

SCENARIOS = {
    "external_spool":   P(G()),
    "ace_same_slot":    P(G(), **ACE(0)),
    "ace_empty_nozzle": P(G(), **ACE(-1)),
    "ace_other_slot":   P(G(), **ACE(2)),
    "ace_t3":           P(G(tool="T3"), **ACE(0)),
    # the ACE pulls by friction: slot 3 slips and needs more than one pull (seen on the printer, 29 Dec 2026)
    "ace_slips":        P(G(), slip={2: 1.0}, **ACE(2)),
    "ace_slips_more":   P(G(), slip={2: 0.4}, **ACE(2)),
    "ace_switched_off": P(G(), ["SET_PIN PIN=ACE_Pro VALUE=0"] + PRINT, **ACE(-1, filament=True)),
    "hot_restart":      P(G(), t_ext=228., t_bed=68., **ACE(0)),
    "already_homed":    P(G(), ["G28"] + PRINT),
    "pla_200":          P(G(200, 60), **ACE(0)),
    "abs_260":          P(G(260, 95), **ACE(0)),
    "no_objects":       P(G(obj=False), **ACE(0)),
    "two_prints":       P(G(obj=False, tail="PRINT_END\n"), PRINT + PRINT, prints=2, **ACE(0)),
    # a file with objects leaves an adaptive mesh in memory that is not a stored profile
    "two_prints_objects": P(G(tail="PRINT_END\n"), PRINT + PRINT, prints=2, mesh=["adaptive-", "adaptive-"], **ACE(0)),
    "two_prints_no_mesh": P(G(tail="PRINT_END\n"), PRINT + ["SET_GCODE_VARIABLE MACRO=G9111 VARIABLE=bed_mesh VALUE=0"] + PRINT, prints=2,
                          mesh=["adaptive-", ""], **ACE(0)),
    "wipe_between":     P(G(tail="PRINT_END\n"), PRINT + ["NOZZLE_WIPE_SEQUENCE"] + PRINT, prints=2, mesh=["adaptive-", "adaptive-"], **ACE(0)),
    "prime_40":         P(G(extra=" PRIME=40"), min_blob=33.),
    "prime_40_ace":     P(G(extra=" PRIME=40"), min_blob=33., **ACE(2)),
    "prime_off":        P(G(extra=" PRIME=0"), expect="no_prime"),
    "no_filament":      P(G(), filament=False, expect="abort"),
    "unknown_filament": P(G(), expect="abort", **ACE(1, index=-1)),
    "start_only":       P("", ["G9111 bedTemp=70 extruderTemp=230"], expect="ok", start_only=True),
}

# ------------------------------------------------------------------ build + run
def build_klippy(tree, base):
    """device klippy + this tree's leviq3 and ACE driver, shared by all scenarios"""
    K = base + "/_klippy"; shutil.copytree(VK + "/klippy", K, ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copy(tree + "/leviq3-klipper/leviq3.py", K + "/extras/")
    shutil.rmtree(K + "/extras/ace", ignore_errors=True)
    shutil.copytree(tree + "/ace-driver/klippy/extras/ace", K + "/extras/ace", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copy(tree + "/ace-driver/klippy/extras/temperature_ace.py", K + "/extras/")
    os.utime(K + "/chelper/c_helper.so")    # newer than the sources: klippy must not rebuild it
    return K

def build_and_run(name, sc, tree, base, K):
    W = os.path.join(base, name); os.makedirs(W + "/gcodes")
    job = {k: v for k, v in sc.items() if k not in ("expect", "files", "ace", "sv", "prints", "min_blob", "start_only", "known", "mesh")}
    def cp(src, dst=None):
        s = open(src, encoding="utf8").read()
        for a, b in (("/useremain/app/gk/gcodes/", W + "/gcodes"), ("~/printer_data/config", W), ("/useremain/home/rinkhals/printer_data/config", W)):
            s = s.replace(a, b)
        open(os.path.join(W, dst or os.path.basename(src)), "w", encoding="utf8").write(s)
    for f in ("mainsail.cfg", "printer_generic_macros.cfg", "ace_macros_generic.cfg", "ace_K3.cfg"):
        cp(REF + "/" + f)
    cp(tree + "/leviq3-klipper/leviq3.cfg"); cp(tree + "/open-kobra/config/open_kobra_homing.cfg"); cp(REF + "/printer.klipper_K3.cfg", "printer.cfg")
    s = open(W + "/printer.cfg", encoding="utf8").read(); m = re.search(r"(?m)^#\*#", s); cut = m.start() if m else len(s)
    inc = "\n" + ("[include ace_K3.cfg]\n" if sc.get("ace") else "") + "[include leviq3.cfg]\n[include open_kobra_homing.cfg]\n"
    open(W + "/printer.cfg", "w", encoding="utf8").write(s[:cut] + inc + s[cut:])
    open(W + "/saved_variables.cfg", "w").write(sc.get("sv", "[Variables]\n"))
    for n, t in sc["files"].items():
        open(W + "/gcodes/" + n, "w").write(t)
    job.update(work=W, cfg=W + "/printer.cfg", klippy=K, dict=HERE + "/k3.dict")
    json.dump(job, open(W + "/job.json", "w"))
    cmd = [QEMU, "-L", PYROOT, "-E", "LD_LIBRARY_PATH=%s/lib:%s/usr/lib" % (PYROOT, PYROOT), "-E", "PYTHONHOME=" + PYROOT + "/usr", "-E", "PYTHONPYCACHEPREFIX=" + base + "/_pyc",
           "-E", "PYTHONPATH=" + VK + "/lib/python3.11/site-packages:" + HERE, PYROOT + "/usr/bin/python3.11", HERE + "/sim_klippy.py", W + "/job.json"]
    r = subprocess.run(cmd, env={k: v for k, v in os.environ.items() if not k.startswith("PYTHON")}, capture_output=True, text=True, timeout=240)
    if not os.path.exists(W + "/events.json"):
        raise RuntimeError("klippy did not finish: " + r.stderr[-800:])
    return json.load(open(W + "/events.json"))

# ------------------------------------------------------------------ checks
dE = lambda m: m["b"][3] - m["a"][3]
within = lambda m, name: name in m["m"]

def check_start(ev, sc, accel=LIMITS["accel"]):
    """checks one print start; returns (errors, numbers)"""
    bad = []; mv = [x for x in ev if x["k"] == "mv"]
    li = [i for i, m in enumerate(mv) if within(m, "UNDERLINE")]
    if not li:
        return ["no purge line was drawn"], {}
    st, line, after = mv[:li[0]], [mv[i] for i in li], mv[li[-1] + 1:]
    for m in mv:
        if m["b"][0] > 278.51 or m["b"][0] < -19.51 or m["b"][1] > 260.01 or m["b"][1] < -6.01:
            bad.append("move outside the axes: %s" % m["b"][:2])
        if dE(m) > 1e-6 and m["T"] < 170:
            bad.append("extrusion at %.0f C" % m["T"])
    for m in st:
        if dE(m) > 1e-6 and m["a"][0] < 270:
            bad.append("%.1f mm extruded away from the chute (X%.1f)" % (dE(m), m["a"][0]))
        if m["a"][2] < 2 and m["b"][2] < 2 and m["a"][:2] != m["b"][:2] and not within(m, "_OK_WIPE_SCRUB"):
            bad.append("XY travel at Z%.2f" % m["b"][2])
    N = {}
    # silicone wiper
    pad = [m for m in st if within(m, "_OK_WIPE_SCRUB") and m["a"][2] < 3 and abs(m["b"][0] - m["a"][0]) > 30]
    N["pad"] = len(pad)
    if len(pad) < 10 or min(m["v"] for m in pad) < 190 or min(m["acc"] for m in pad) < 15000:
        bad.append("silicone wiper: want 5 fast left-right passes, got %d strokes" % len(pad))
    # chute purge: filament hanging outside the nozzle at the moment of the first slow throw after it
    tip = top = base = 0.; blob = 0.; t_throw = t_snap = None; snap = []; unloading = False
    for m in st:
        if dE(m):
            tip += dE(m)
            if unloading and dE(m) < 0: top += dE(m)       # slow pulls after the unload only take the old filament further away
            unloading = dE(m) < -50 or (unloading and dE(m) < 0)
            if tip > top: blob += tip - top; top = tip
            if m["b"][0] < 255: top = tip      # cut / unloaded away from the chute
            if within(m, "_OK_RETRACT_IF_HOT"): base = tip
        elif within(m, "_OK_CHUTE_SNAP"):
            t_snap = t_snap or m["t"]; snap.append(m)
        elif m["a"][0] > 270 and 249 < m["b"][0] < 251 and blob > 5:
            N.setdefault("blobs", []).append(round(blob, 1)); blob = 0.; t_throw = m["t"]
            if m["v"] > 21: bad.append("poop thrown at %.0f mm/s, stock uses 20" % m["v"])
    if sc["expect"] == "no_prime":
        if any(dE(m) > 0 for m in st): bad.append("PRIME=0 must not extrude over the chute")
    else:
        want = sc.get("min_blob", MIN_BLOB); last = N.get("blobs", [0.])[-1]
        if last < want: bad.append("only %.1f mm filament thrown at the wiper, want >= %.0f" % (last, want))
        if len(snap) < 10 or max(m["v"] for m in snap) < 390 or min(m["acc"] for m in snap) < 20000:
            bad.append("chute wiper: want 5 fast left-right strokes, got %d" % len(snap))
        elif t_throw is None or t_snap < t_throw:
            bad.append("fast strokes ran before the slow throw")
        if snap and not all(251.9 <= x <= 276.1 for m in snap[1:] for x in (m["a"][0], m["b"][0])):
            bad.append("fast strokes leave X252..X276")
        if any(dE(m) > 0 for m in st if snap and m["t"] > snap[-1]["t"]): bad.append("extrusion after the last cleaning stroke")
    N["snap"] = len(snap)
    # purge line
    ext = [m for m in line if dE(m) > 0 and abs(m["b"][0] - m["a"][0]) > 1]
    pre = sum(dE(m) for m in line if m["t"] < ext[0]["t"])
    N["void"] = round(top - (tip + pre), 2)
    if sc["expect"] != "no_prime" and abs(N["void"]) > 0.05: bad.append("purge line starts with a %.2f mm void" % N["void"])
    if line[0]["acc"] != accel: bad.append("acceleration limit not restored: %s" % line[0]["acc"])
    fan = [x["v"] for x in ev if x["k"] == "fan" and x["t"] <= ext[0]["t"]]
    if fan and fan[-1] > 0: bad.append("part fan at %.0f%% on the purge line" % (fan[-1] * 100))
    if any(x["v"] > 0 for x in ev if x["k"] == "fan" and ext[0]["t"] <= x["t"] < ext[0]["t"] + 12 and after): bad.append("part fan on during purge line / first layer")
    if any(x["k"] == "msg" and x["s"].startswith("!!") for x in ev): bad.append("error: " + [x["s"] for x in ev if x["k"] == "msg" and x["s"].startswith("!!")][0][:160])
    return sorted(set(bad)), N

def check(name, ev, sc):
    ix = [i for i, x in enumerate(ev) if x["k"] == "script" and x["s"].startswith(("SDCARD", "G9111"))] + [len(ev)]
    parts = [ev[a:b] for a, b in zip(ix, ix[1:])]; end = [x for x in ev if x["k"] == "end"]; bad = []; N = {}
    if len(parts) != sc.get("prints", 1): bad.append("%d of %d prints started" % (len(parts), sc.get("prints", 1)))
    for x in ev:
        if x["k"] == "jam": bad.append("slot %d was fed while another filament was still in the shared tube: %s" % (x["s"], x["tips"]))
    if sc["expect"] == "abort":
        p = parts[0]
        if any(within(m, "UNDERLINE") for m in p if m["k"] == "mv"): bad.append("a stopped start must not draw the purge line")
        if any(dE(m) > 0 for m in p if m["k"] == "mv"): bad.append("a stopped start must not extrude")
        if not end or end[0]["tgt"] > 0: bad.append("heater left on after a stopped start")
        if not any(x["k"] == "msg" and x["s"].startswith("!!") for x in p): bad.append("a stopped start must tell why")
        return bad, N
    for i, p in enumerate(parts):
        # the slicer code of the first print leaves ACCEL=15000 behind; the start has to hand back what it found
        b, N = check_start(p, sc, 15000.0 if i else LIMITS["accel"]); bad += b
    st = [x for x in ev if x["k"] == "state"]
    if not sc.get("start_only"):
        if [x["s"] for x in st] != ["complete"] * len(parts): bad.append("prints ended as %s" % [x["s"] for x in st])
        for i, x in enumerate(st):
            want = sc["mesh"][i] if "mesh" in sc else "adaptive"
            if not (x["mesh"].startswith(want) if want else x["mesh"] == ""): bad.append("print %d ran with bed mesh '%s', want '%s'" % (i + 1, x["mesh"], want))
    if not end or not end[0]["ok"]: bad.append("simulation did not end normally")
    elif sc.get("start_only"):
        for k, v in LIMITS.items():
            if end[0][k] != v: bad.append("%s left at %s" % (k, end[0][k]))
        if end[0]["fan"]: bad.append("fan left on")
    return bad, N

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--tree", default=TREE); ap.add_argument("--keep"); ap.add_argument("names", nargs="*")
    a = ap.parse_args()
    miss = [n for n, v in (("qemu-arm", QEMU), ("Rinkhals python root", PYROOT), ("device vanilla-klipper", VK), ("vanilla-klipper refs", REF)) if not v or not os.path.exists(v)]
    if miss:
        print("virtual printer: SKIPPED, missing: " + ", ".join(miss)); return 77
    names = a.names or list(SCENARIOS); base = a.keep or tempfile.mkdtemp(prefix="kobra-sim-"); failed = 0
    if a.keep: shutil.rmtree(base, ignore_errors=True); os.makedirs(base)
    tree = os.path.abspath(a.tree); K = build_klippy(tree, base)
    def one(n):
        try: return check(n, build_and_run(n, SCENARIOS[n], tree, base, K), SCENARIOS[n])
        except Exception as e: return ["%s: %s" % (type(e).__name__, e)], {}
    with ThreadPoolExecutor(max(1, min(8, (os.cpu_count() or 2) - 2))) as ex:
        # the first run alone: it fills the bytecode cache for the others
        for n, (bad, N) in zip(names, [one(names[0])] + list(ex.map(one, names[1:]))):
            known = SCENARIOS[n].get("known")
            if known and not bad: bad = ["passes now: remove its known= mark"]
            elif known: print("OPEN %-17s known bug, not fixed yet: %s" % (n, known)); continue
            print("%-4s %-17s %s" % ("FAIL" if bad else "ok", n, json.dumps(N))); failed += bool(bad)
            for b in bad: print("       - " + b)
    if not a.keep: shutil.rmtree(base, ignore_errors=True)
    print("virtual printer: %d scenarios, %d failed" % (len(names), failed)); return 1 if failed else 0
if __name__ == "__main__":
    sys.exit(main())
