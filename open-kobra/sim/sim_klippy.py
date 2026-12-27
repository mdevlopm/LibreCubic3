# Virtual Kobra 3: runs the printer's REAL klippy with virtual time, thermal model and filament sensor.
import sys, os, json, logging, math, gc
JOB = json.load(open(sys.argv[1])); W = JOB['work']
sys.path.insert(0, JOB['klippy'])
logging.basicConfig(filename=os.path.join(W, 'klippy.log'), filemode='w', level=logging.INFO)
class StartArgs(dict):
    # MCU layer stays in file-output mode; heaters must behave like on the printer
    REAL = ('heaters.py', 'verify_heater.py')
    def get(self, k, d=None):
        if k == 'debugoutput' and os.path.basename(sys._getframe(1).f_code.co_filename) in self.REAL:
            return d
        return dict.get(self, k, d)
import reactor
VT = [10.]
class VReactor(reactor.PollReactor):
    def __init__(self, gc_checking=False):
        reactor.PollReactor.__init__(self, False)
        self.monotonic = lambda: VT[0]
        self._check_gc = lambda e: False
    def _sys_pause(self, waketime):
        VT[0] = max(VT[0], waketime); return VT[0]
    def _dispatch_loop(self):
        busy = True; et = VT[0]
        while self._process:
            timeout = self._check_timers(et, busy); busy = False
            res = self._poll.poll(0)
            if res:
                busy = True; et = self._check_fds(VT[0], res); continue
            if timeout > 0.:
                VT[0] += timeout
            else:
                VT[0] += 1e-7
            et = VT[0]
import klippy, toolhead, mcu
from extras import heaters, homing, gcode_macro
import gcode as gcodemod
EV = []; STACK = []
def ev(kind, t, **k): k.update(k=kind, t=round(t, 4), m=list(STACK[-4:])); EV.append(k)
# --- motion trace: real look-ahead output (what the steppers execute)
oadd = toolhead.LookAheadQueue.add_move
def add_move(self, move): move.sim_tag = list(STACK[-4:]); return oadd(self, move)
toolhead.LookAheadQueue.add_move = add_move
oproc = toolhead.ToolHead._process_lookahead
def proc(self, lazy=False):
    of = self.lookahead.flush; got = []
    def fl(lazy=False):
        r = of(lazy=lazy); got.extend(r); return r
    self.lookahead.flush = fl; t0 = [None]
    oa = self._advance_move_time
    def adv(n):
        if t0[0] is None: t0[0] = self.print_time
        return oa(n)
    self._advance_move_time = adv
    try: oproc(self, lazy)
    finally: del self.lookahead.flush, self._advance_move_time
    if got:
        t = t0[0]; ext = SIM.ext if SIM else None
        for m in got:
            d = m.accel_t + m.cruise_t + m.decel_t
            EV.append(dict(k='mv', t=round(t, 4), d=round(d, 5), a=[round(x, 4) for x in m.start_pos[:4]],
              b=[round(x, 4) for x in m.end_pos[:4]], v=round(m.cruise_v, 3), acc=round(m.accel, 1),
              T=round(ext.smoothed_temp, 1) if ext else 0, m=m.sim_tag))
            t += d
toolhead.ToolHead._process_lookahead = proc
ocmd = gcode_macro.GCodeMacro.cmd
def mcmd(self, gcmd):
    STACK.append(self.alias)
    EV.append(dict(k='macro', t=round(VT[0], 3), n=self.alias, p=gcmd.get_raw_command_parameters(), m=list(STACK[-4:])))
    if SIM and SIM.taps and SIM.taps[0][0] == self.alias: SIM.tap(SIM.taps.pop(0)[1])
    try: return ocmd(self, gcmd)
    finally: STACK.pop()
gcode_macro.GCodeMacro.cmd = mcmd
oresp = gcodemod.GCodeDispatch.respond_raw
def resp(self, msg): ev('msg', VT[0], s=msg); return oresp(self, msg)
gcodemod.GCodeDispatch.respond_raw = resp
# --- virtual bed under the probe
def bed(x, y):
    dome = JOB.get('bed_dome', 0.) * math.cos(math.pi * (x - 127.) / 250.) * math.cos(math.pi * (y - 127.) / 250.)
    return JOB.get('bed_z', 0.) + JOB.get('bed_sx', 0.0004) * (x - 127.) + JOB.get('bed_sy', -0.0003) * (y - 127.) + dome
opm = homing.PrinterHoming.probing_move
def pm(self, mcu_probe, pos, speed):
    pos = list(pos); th = self.printer.lookup_object('toolhead'); pos[2] = bed(pos[0], pos[1])
    if th.get_position()[2] <= pos[2] + .001: raise self.printer.command_error('Probe triggered prior to movement')
    r = opm(self, mcu_probe, pos, speed); ev('probe', th.print_time, x=round(pos[0], 2), y=round(pos[1], 2), T=round(SIM.ext.smoothed_temp, 1)); return r
homing.PrinterHoming.probing_move = pm
SIM = None
from extras import force_move
omm = force_move.ForceMove.manual_move
def mm(self, stepper, dist, speed, accel=0.):
    ev('force', VT[0], s=stepper.get_name(), d=dist); return omm(self, stepper, dist, speed, accel)
force_move.ForceMove.manual_move = mm
mcu.MCU.estimated_print_time = lambda self, et: et
class Sim:
    def __init__(self, printer):
        global SIM; SIM = self; self.p = printer; self.r = printer.get_reactor(); ph = printer.lookup_object('heaters')
        self.ext = ph.lookup_heater('extruder'); self.bedh = ph.lookup_heater('heater_bed')
        self.T = {self.ext: JOB.get('t_ext', 25.), self.bedh: JOB.get('t_bed', 25.)}
        for h, t in self.T.items(): h.smoothed_temp = h.last_temp = t
        self.fan = printer.lookup_object('fan').fan; self.lastfan = 0.; self.last = VT[0]
        self.r.register_timer(self.tick, self.r.NOW)
        self.sens = printer.lookup_object('filament_switch_sensor filament_runout_nozzle')
        self.sens.runout_helper.note_filament_present(VT[0], JOB.get('filament', True))
        self._runout_pending = JOB.get('trigger_runout', None)
        self.taps = []
        self.r.register_callback(self.go, VT[0] + 5.)
        # a G-code error must stop the print like on the printer, not end klippy (batch mode does that)
        for n in ('gcode', 'gcode_io'): printer.lookup_object(n).is_fileinput = False
        printer.lookup_object('toolhead').can_pause = True
        for _, m in printer.lookup_objects('mcu'): m.estimated_print_time = lambda et: et
    def tick(self, et):
        dt = et - self.last; self.last = et; f = self.fan.last_fan_value
        if f != self.lastfan: self.lastfan = f; ev('fan', et, v=round(f, 3))
        for h, (up, loss) in ((self.ext, (4.2, .0085 + .012 * f)), (self.bedh, (.95, .0045))):
            h.stats(et); pw = h.last_pwm_value
            self.T[h] += dt * (up * pw - loss * (self.T[h] - 25.))
            h.temperature_callback(self.r.monotonic() + .1, self.T[h])
        ev('T', et, pw=[round(h.last_pwm_value,2) for h in self.T], vm=round(self.ext.verify_mainthread_time,1), pt=round(self.p.lookup_object('toolhead').print_time,1), est=round(self.ext.mcu_pwm.get_mcu().estimated_print_time(et),1), e=round(self.T[self.ext], 1), et_=self.ext.target_temp, b=round(self.T[self.bedh], 1), bt_=self.bedh.target_temp)
        return et + .3
    def tap(self, cmd):
        # a screen button pressed 1 s after the macro began: Klipper runs the command when the macro is done
        def run(et):
            ev('tap', VT[0], cmd=cmd); self.p.lookup_object('gcode').run_script(cmd)
        self.r.register_callback(run, VT[0] + 1.)
    def _wait_sd(self):
        vsd = self.p.lookup_object('virtual_sdcard'); st = self.p.lookup_object('print_stats')
        it = self.p.lookup_object('idle_timeout'); t_start = None; fired = False
        while vsd.is_active():
            if self._runout_pending is not None:
                if st.get_status(VT[0])['state'] == 'printing' and it.get_status(VT[0])['state'] == 'Printing':
                    if t_start is None: t_start = VT[0]
                    if VT[0] - t_start >= float(self._runout_pending):
                        self._runout_pending = None; fired = True
                        ev('runout', VT[0])
                        self.sens.runout_helper.note_filament_present(VT[0], False)
                self.r.pause(self.r.monotonic() + 0.2)
            else:
                self.r.pause(self.r.monotonic() + 1.)
        if fired:
            pr = self.p.lookup_object('pause_resume')
            t_end = VT[0] + 10.
            while VT[0] < t_end and not pr.get_status(VT[0])['is_paused']:
                self.r.pause(self.r.monotonic() + 0.2)
            self.r.pause(self.r.monotonic() + 1.0)
        s = st.get_status(VT[0])['state']
        ev('state', VT[0], s=s, mesh=self.p.lookup_object('bed_mesh').get_status()['profile_name'])
    def go(self, et):
        g = self.p.lookup_object('gcode'); vsd = self.p.lookup_object('virtual_sdcard')
        ok = True
        try:
            for l in JOB['script']:
                if l.startswith('@SLEEP '):
                    ev('script', VT[0], s=l); self.r.pause(self.r.monotonic() + float(l.split()[1])); continue
                if l.startswith('@FILAMENT '):
                    self.sens.runout_helper.note_filament_present(VT[0], l.endswith('1')); self.r.pause(self.r.monotonic() + 1.); continue
                if l.startswith('@TAP '):           # @TAP <macro> <command>
                    self.taps.append(l.split(' ', 2)[1:]); continue
                if l == '@VARS':
                    ev('vars', VT[0], plot=dict(self.p.lookup_object('gcode_macro _OK_PLOT').variables)); continue
                if l.startswith('@TRY '):
                    cmd = l[5:]; ev('script', VT[0], s=l)
                    try:
                        g.run_script(cmd)
                        if cmd.startswith(('SDCARD_PRINT', 'RESUME')) and vsd.is_active(): self._wait_sd()
                        self.p.lookup_object('toolhead').wait_moves()
                        ev('try', VT[0], cmd=cmd, ok=True)
                    except Exception as e:
                        ev('try', VT[0], cmd=cmd, ok=False, s=str(e))
                    continue
                ev('script', VT[0], s=l); g.run_script(l)
                if l.startswith(('SDCARD_PRINT', 'RESUME')) and vsd.is_active():
                    self._wait_sd()
                self.p.lookup_object('toolhead').wait_moves()
        except Exception as e:
            ok = False; ev('error', VT[0], s=str(e)); logging.exception('sim')
        th = self.p.lookup_object('toolhead'); gm = self.p.lookup_object('gcode_move').get_status(VT[0])
        bm = self.p.lookup_object('bed_mesh'); it = self.p.lookup_object('idle_timeout')
        pm = self.p.lookup_object('gcode_macro _OK_PLOT', None)
        ev('end', VT[0], ok=ok, abs=gm['absolute_coordinates'], absE=gm['absolute_extrude'], pos=list(gm['gcode_position']),
           fan=self.fan.last_fan_value, accel=th.max_accel, vmax=th.max_velocity, scv=th.square_corner_velocity, mcr=th.min_cruise_ratio,
           tgt=self.ext.target_temp, btgt=self.bedh.target_temp, origin=list(gm['homing_origin']), speed=gm['speed_factor'],
           filament=bool(self.sens.runout_helper.filament_present), homed=th.get_status(VT[0])['homed_axes'], idle=it.idle_timeout, mesh_tf=bm.tool_offset,
           plot=dict(pm.variables) if pm else None)
        self.p.request_exit('exit')
opc = klippy.Printer._connect
def conn(self, et):
    opc(self, et)
    if self.state_message == klippy.message_ready: Sim(self)
    else: ev('error', VT[0], s=self.state_message); self.request_exit('error_exit')
klippy.Printer._connect = conn
import extras
for n in JOB.get('plugins', []): __import__(n).install(sys.modules[__name__])
rfd, wfd = os.pipe()
args = StartArgs(config_file=JOB['cfg'], apiserver=None, start_reason='startup', debuginput='-', gcode_fd=rfd,
  debugoutput=os.path.join(W, 'mcu.out'), dictionary=JOB['dict'], dictionary_nozzle_mcu=JOB['dict'], software_version='sim', cpu_info='sim')
gc.disable()
res = klippy.Printer(VReactor(), None, args).run()
json.dump(EV, open(os.path.join(W, 'events.json'), 'w'))
print('sim', res, 'events', len(EV), 'virtual_s', round(VT[0], 1))
