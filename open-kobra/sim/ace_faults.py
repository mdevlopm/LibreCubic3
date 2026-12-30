# fake_ace plus faults, given as job["faults"] = [[t, kind, ...], ...] (t = virtual seconds) or with the G-code
# command SIM_FAULT F=kind:arg:arg
#   feed_stuck:slot:pos    the filament stops pos mm past the toolhead sensor (negative: before it) while it is fed
#   pull_stuck:slot:pos    ... while it is pulled back
#   fixed                  nothing is stuck any more
#   end                    the spool of the slot in the extruder is empty, its end has passed the sensor
#   refill                 the empty slots get a new spool
#   run:COMMAND            a button pressed on the screen
import json, struct
import fake_ace
from fake_ace import FakeSerial, GEAR
def install(core):
    fake_ace.install(core); feed, pull, empty = {}, {}, set()
    update = fake_ace.Ace.update; seen = [None]
    def upd(self):
        tips = self.s.tips; old = dict(tips); update(self)
        for k, p in feed.items():
            if old[k] <= p < tips[k]: tips[k] = p
        for k, p in pull.items():
            if old[k] >= p > tips[k]: tips[k] = p
        now = sorted(k for k, v in tips.items() if v >= GEAR)      # the slots the extruder turns
        if now != seen[0]: seen[0] = now; core.ev('gears', core.VT[0], s=now)
    fake_ace.Ace.update = upd
    handle = FakeSerial.handle
    def hnd(self, q):
        m = q.get('method')
        if m in ('feed_filament', 'start_feed_assist') and (q.get('params') or {}).get('index') in empty: q = dict(q, method='none')
        n = len(self.buf); handle(self, q)
        if m == 'get_status' and empty:
            o = json.loads(self.buf[n + 4:n + 4 + struct.unpack('<H', self.buf[n + 2:n + 4])[0]])
            for k in empty: o['result']['slots'][k]['status'] = 'empty'
            pl = json.dumps(o).encode()
            self.buf = self.buf[:n] + b'\xff\xaa' + struct.pack('<H', len(pl)) + pl + struct.pack('<H', fake_ace.CRC[0](pl)) + b'\xfe'
    FakeSerial.handle = hnd
    def do(kind, *a):
        core.ev('fault', core.VT[0], s=kind, a=a); tips = fake_ace.H[0].s.tips
        if kind == 'feed_stuck': feed[int(a[0])] = float(a[1])
        elif kind == 'pull_stuck': pull[int(a[0])] = float(a[1])
        elif kind == 'fixed': feed.clear(); pull.clear()
        elif kind == 'end':
            for k in [k for k, v in tips.items() if v >= GEAR]: tips[k] = -3000.; empty.add(k)
        elif kind == 'refill':
            for k in empty: tips[k] = -fake_ace.KP
            empty.clear()
        elif kind == 'run':
            try: core.SIM.p.lookup_object('gcode').run_script(a[0])
            except Exception as e: core.ev('msg', core.VT[0], s='!! ' + str(e))
    init = core.Sim.__init__
    def ini(self, printer):
        init(self, printer)
        printer.lookup_object('gcode').register_command('SIM_FAULT', lambda g: do(*g.get('F').split(':')))
        for t, *f in core.JOB.get('faults', []): self.r.register_callback(lambda e, f=f: do(*f), core.VT[0] + t)
    core.Sim.__init__ = ini
