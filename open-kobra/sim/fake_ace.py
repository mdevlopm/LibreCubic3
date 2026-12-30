# Emulates one ACE Pro (Gen1 JSON protocol) at the serial.Serial level + the filament path to the toolhead.
import json, struct, types, sys
KP = 115.   # park position -> toolhead sensor (ace_K3.cfg parkposition_to_toolhead_length)
GEAR = 8.   # sensor -> extruder gears: from here on the extruder decides the filament position
NOZZLE = 60. # sensor -> nozzle tip (ace_K3.cfg toolhead_full_purge_length): what is pushed further has melted away
TUBE = 80.  # the slots share the last part of the tube: a tip closer to the sensor than this blocks the next filament
CRC = [None]; H = [None]
class State:
    def __init__(s): s.tip = None; s.slot = -1; s.motion = None; s.assist = -1; s.last = 0.; s.tips = {}
    # tips[slot] = mm of filament past the toolhead sensor (negative: before it)
class FakeSerial:
    inst = None
    def __init__(self, port=None, baudrate=0, timeout=None, write_timeout=None, **k):
        self.port, self.baudrate, self.is_open = port, baudrate, True; self.buf = b''; self.rx = b''; FakeSerial.inst = self
    def fileno(self): raise OSError('no fd')
    def reset_input_buffer(self): self.buf = b''
    def reset_output_buffer(self): pass
    def flush(self): pass
    def close(self): self.is_open = False
    @property
    def in_waiting(self): return len(self.buf)
    def read(self, size=1): r, self.buf = self.buf[:size], self.buf[size:]; return r
    def write(self, data):
        self.rx += bytes(data)
        while len(self.rx) >= 7:
            n = struct.unpack('<H', self.rx[2:4])[0]; fr = self.rx[4:4 + n]; self.rx = self.rx[4 + n + 3:]
            self.handle(json.loads(fr))
        return len(data)
    def handle(self, q):
        A = H[0]; A.update(); m = q.get('method'); p = q.get('params') or {}; res = {}; code = 0; msg = 'success'; S = A.s
        if m == 'get_info': res = {"id": 0, "slots": 4, "model": "Anycubic Color Engine Pro", "firmware": "V1.3.863", "boot_firmware": "V1.0.1"}
        elif m == 'get_status':
            res = {"status": "busy" if (S.motion or S.assist >= 0 and False) else "ready", "dryer_status": {"status": "stop", "target_temp": 0, "duration": 0, "remain_time": 0},
              "temp": 28, "enable_rfid": 1, "fan_speed": 7000, "feed_assist_count": 0, "cont_assist_time": 0.0,
              "slots": [{"index": i, "status": "ready", "sku": "", "type": "PLA", "color": [255, 0, 0], "rfid": 0} for i in range(4)]}
        elif m in ('feed_filament', 'unwind_filament'):
            sg = 1 if m[0] == 'f' else -1; S.motion = [p['index'], sg, float(p['length']), float(p['speed'])]; A.log(m, p)
            if sg > 0 and any(v > -TUBE for k, v in S.tips.items() if k != p['index']): A.core.ev('jam', A.core.VT[0], s=p['index'], tips=dict(S.tips))
        elif m in ('stop_feed_filament', 'stop_unwind_filament'): S.motion = None; A.log(m, p)
        elif m in ('update_feeding_speed', 'update_unwinding_speed'):
            if S.motion: S.motion[3] = float(p['speed'])
        elif m == 'start_feed_assist': S.assist = p['index']; A.log(m, p)
        elif m == 'stop_feed_assist': S.assist = -1; A.log(m, p)
        pl = json.dumps({"id": q.get('id'), "code": code, "result": res, "msg": msg}).encode()
        self.buf += b'\xff\xaa' + struct.pack('<H', len(pl)) + pl + struct.pack('<H', CRC[0](pl)) + b'\xfe'
class Port: device = '/dev/ttyACM0'; description = 'ACE'; product = 'ACE'; hwid = 'USB VID:PID=28E9:018A LOCATION=1-1.3'
class Ace:
    """filament path: called every 50 ms of virtual time"""
    def __init__(self, sim, core):
        self.sim, self.core, self.s = sim, core, State(); J = core.JOB; S = self.s
        S.tips = {i: -KP for i in range(4)}; S.last = core.VT[0]; self.e0 = 0.; self.eq = []; self.cut = False
        ld = J.get('loaded_slot', -1); self.mat = ld
        if ld >= 0: S.tips[ld] = 50.; S.assist = ld
        self.stub = J.get('stub', 0.)   # cut-off piece left between cutter and nozzle
        # {slot: share}: the ACE slips on this slot while the extruder gears hold it, and the gears pull back only this share
        self.slip = {int(k): v for k, v in J.get('slip', {}).items()}
        H[0] = self; sim.r.register_timer(self.tick, sim.r.NOW)
    def log(self, m, p): self.core.ev('ace', self.core.VT[0], s=m, p=p)
    def extruder(self, now):
        """commanded extruder position at print time `now` from the recorded move list"""
        EV = self.core.EV; d = 0.; i = getattr(self, 'i', 0); keep = []
        for m in self.eq + EV[i:]:
            if m.get('k') != 'mv': continue
            t0 = max(m['t'], self.elast); t1 = min(m['t'] + m['d'], now)
            if t1 > t0 and m['d'] > 0: d += (m['b'][3] - m['a'][3]) * (t1 - t0) / m['d']
            if m['t'] + m['d'] > now: keep.append(m)
            if m['m'] and m['m'][-1] == '_OK_CUT_TIP_EXEC' and m['b'][0] <= -14.9 and m['t'] <= now: self.cut = True
        self.eq = keep; self.i = len(EV); self.elast = now; return d
    elast = 0.
    def update(self):
        S = self.s; now = self.core.VT[0]; dt = now - S.last
        if dt <= 0: return
        S.last = now; de = self.extruder(now)
        ing = [k for k, v in S.tips.items() if v >= GEAR]
        for k in ing: S.tips[k] += (de * self.slip.get(k, 1.) if de < 0 else de) if len(ing) == 1 else 0.; S.tips[k] = min(S.tips[k], NOZZLE)
        if S.motion:
            k, sg, left, sp = S.motion; st = min(left, sp * dt)
            if k in self.slip and sg < 0 and S.tips[k] >= GEAR: pass
            elif not (S.tips[k] >= GEAR and sg > 0): S.tips[k] = S.tips[k] + sg * st if not (S.tips[k] >= GEAR) or sg < 0 else S.tips[k]
            if sg > 0 and S.tips[k] > GEAR and k not in ing: S.tips[k] = GEAR
            S.motion[2] = left - st
            if S.motion[2] <= 1e-6: S.motion = None
        elif S.assist >= 0 and 0 < S.tips[S.assist] < GEAR: S.tips[S.assist] = GEAR
        pres = any(v >= 0. for v in S.tips.values()); h = self.sim.sens.runout_helper
        if pres != h.filament_present: self.core.ev('sensor', now, v=pres, tips=dict(S.tips)); h.note_filament_present(now, pres)
    def tick(self, et): self.update(); return et + .05
def install(core):
    import serial, serial.tools.list_ports as lp, time
    serial.Serial = FakeSerial; lp.comports = lambda *a, **k: [Port()]; time.time = lambda b=time.time(): b + core.VT[0]
    from extras.ace import serial_manager as sm
    f = [n for n in dir(sm.AceSerialManager) if 'crc' in n.lower()]
    CRC[0] = lambda pl: getattr(sm.AceSerialManager, f[0])(None, pl)
    oi = core.Sim.__init__
    def ini(self, printer): oi(self, printer); self.ace = Ace(self, core)
    core.Sim.__init__ = ini
