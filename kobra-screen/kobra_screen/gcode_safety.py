"""G-code heating/extrusion safety guards, execution and emergency-stop mixin for ``App``."""

import logging
import re

from . import tool_map, wizards
from .app_models import Confirm, HEATING_COMMANDS
from .moonraker import MoonrakerError


class _AppGcodeMixin:
    @staticmethod
    def script_heats_printer(script):
        """Return True if a G-code script heats the nozzle or heated bed (ACE dryer excluded)."""
        if not script:
            return False
        for raw_line in str(script).splitlines():
            line = raw_line.split(";", 1)[0].strip()
            if not line:
                continue
            tokens = line.split()
            cmd = tokens[0].upper()
            # Handle compact form like M104S200
            for mcmd in ("M104", "M109", "M140", "M190"):
                if cmd.startswith(mcmd) and len(cmd) > len(mcmd):
                    rest = cmd[len(mcmd):]
                    cmd = mcmd
                    tokens = [mcmd, rest] + tokens[1:]
                    break
            if cmd in ("M104", "M109", "M140", "M190"):
                for tok in tokens[1:]:
                    tu = tok.upper()
                    if tu.startswith("S"):
                        val_str = tu[1:]
                        if "{" in val_str:
                            return True
                        try:
                            if float(val_str) > 0.0:
                                return True
                        except ValueError:
                            pass
            elif cmd == "SET_HEATER_TEMPERATURE":
                for tok in tokens[1:]:
                    tu = tok.upper()
                    if tu.startswith("TARGET="):
                        val_str = tu.split("=", 1)[1]
                        if "{" in val_str:
                            return True
                        try:
                            if float(val_str) > 0.0:
                                return True
                        except ValueError:
                            pass
            elif cmd in HEATING_COMMANDS or re.match(r"T\d+$", cmd):
                return True
        return False

    @classmethod
    def wizard_heats(cls, key):
        w = wizards.WIZARDS.get(key)
        if w is None:
            return False
        for step in w.steps:
            if cls.script_heats_printer(step.enter):
                return True
            for _, gcode in (step.actions or ()):
                if cls.script_heats_printer(gcode):
                    return True
        return False

    _LINE_NUM_RE = re.compile(r"^N\d+(?:$|(?=[A-Z_]))")
    _CHECKSUM_RE = re.compile(r"\*\d+\s*$")
    _G_MOVE_RE = re.compile(r"^G0*([0123])(?=$|[^0-9])(.*)$")
    _G_UNRETRACT_RE = re.compile(r"^G0*11(?=$|[^0-9])")
    _TOOL_MACRO_RE = re.compile(r"^T\d+$")
    _E_PARAM_RE = re.compile(r"E\s*(\{[^}]*\}|[+-]?(?:\d+(?:\.\d*)?|\.\d+))")
    _EXTRUDE_COMMANDS = frozenset({
        "ACE_CHANGE_TOOL",
        "_EXTRUDE",
        "SDCARD_PRINT_FILE",
        "PRINT_START",
        "START_PRINT",
        "RESUME",
        "M23",
        "M24",
        "G9111",
        "LOAD_FILAMENT",
        "OK_CAL_FLOW",
    })
    _EXTRUDE_PREFIXES = (
        "ACE_CHANGE_TOOL",
        "_EXTRUDE",
        "SDCARD_PRINT_FILE",
        "PRINT_START",
        "START_PRINT",
        "M23",
        "M24",
    )

    @classmethod
    def script_extrudes(cls, script):
        """Return True if a G-code script extrudes from the nozzle (positive E or extrusion commands)."""
        if not script:
            return False
        for raw_line in str(script).splitlines():
            line = raw_line.split(";", 1)[0].split("#", 1)[0].strip()
            if not line:
                continue
            line = cls._CHECKSUM_RE.sub("", line).strip()
            if not line:
                continue
            tokens = line.split()
            upper0 = tokens[0].upper()
            m_ln = cls._LINE_NUM_RE.match(upper0)
            if m_ln:
                rest0 = upper0[m_ln.end():]
                tokens = ([rest0] + tokens[1:]) if rest0 else tokens[1:]
                if not tokens:
                    continue
                upper0 = tokens[0].upper()

            cmd = upper0
            if (
                cmd in cls._EXTRUDE_COMMANDS
                or cls._TOOL_MACRO_RE.match(cmd)
                or cls._G_UNRETRACT_RE.match(cmd)
                or any(
                    cmd.startswith(prefix) and (len(cmd) == len(prefix) or not cmd[len(prefix)].isalnum())
                    for prefix in cls._EXTRUDE_PREFIXES
                )
            ):
                return True

            if cmd == "FORCE_MOVE":
                for tok in tokens[1:]:
                    tu = tok.upper()
                    if tu.startswith("STEPPER="):
                        stepper = tu.split("=", 1)[1].strip("\"'")
                        if stepper.startswith("EXTRUDER"):
                            return True

            m_g = cls._G_MOVE_RE.match(cmd)
            if m_g:
                tail = " ".join([m_g.group(2)] + [t.upper() for t in tokens[1:]])
                for m_e in cls._E_PARAM_RE.finditer(tail):
                    val_str = m_e.group(1)
                    if "{" in val_str:
                        return True
                    try:
                        if float(val_str) > 0.0:
                            return True
                    except ValueError:
                        pass
        return False

    @classmethod
    def wizard_extrudes(cls, w):
        if not w:
            return False
        for step in w.steps:
            if cls.script_extrudes(step.enter):
                return True
            for _, gcode in (step.actions or ()):
                if cls.script_extrudes(gcode):
                    return True
        return False

    def do(self, call, done=None, on_error=None, urgent=False):
        """Run a Moonraker call in the background and report failures on screen."""
        def work():
            with self._lock:
                self.busy += 1
                self.dirty = True
            try:
                call()
                self.refresh()  # show the effect now, not at the next poll
                if done:
                    self.notify(done, 3, "active")
            except MoonrakerError as exc:
                if on_error:
                    on_error(str(exc))
                else:
                    self.notify(self.tr_error(str(exc)))
            finally:
                with self._lock:
                    self.busy -= 1
                    self.dirty = True
        (self.run_urgent if urgent else self.run_async)(work)

    def _check_extrusion_lock(self, cmd):
        """Check if command triggers extrusion lock.
        Returns False if blocked, True if permitted.
        """
        if not getattr(self, "extrusion_lock", False):
            return True
        if self.script_extrudes(cmd):
            first_line = str(cmd).strip().splitlines()[0] if str(cmd).strip() else ""
            self.log_event("Ekstrüzyon engellendi: %s" % (first_line[:60],),
                           severity="warn", source="gcode")
            self.notify(self.tr("Ekstrüzyon kilidi açık"))
            return False
        return True

    @staticmethod
    def _script_homes(script):
        if not script:
            return False
        for raw_line in str(script).splitlines():
            line = raw_line.split(";", 1)[0].split("#", 1)[0].strip()
            if not line:
                continue
            cmd = line.split()[0].upper()
            if cmd == "G28" or (cmd.startswith("G28") and not cmd[3:4].isdigit()):
                return True
        return False

    def gcode(self, script, done=None, on_error=None, urgent=False, timeout=300):
        if getattr(self, "plot_pen_fitted", False) and self._script_homes(script):
            self.notify(self.tr("Kalem takılıyken sıfırlama yapılamaz"))
            return False
        if getattr(self, "plot_active", False):
            if self.script_heats_printer(script) or self.script_extrudes(script):
                self.notify(self.tr("Plotter modu açık"))
                return False
        if not self._check_extrusion_lock(script):
            return False
        if self.state.klippy in ("shutdown", "error"):
            # Moonraker answers G-code in these states with a malformed HTTP header; do not even send it.
            self.notify(self.tr("Klipper hazır değil"))
            return False
        if self.heating_lock and self.script_heats_printer(script):
            self.notify(self.tr("Isıtma kilidi açık"))
            return False

        def _default_err(err):
            synced = self._sync_gcode_errors()
            self.notify(self.tr_error(err), record=not bool(synced))

        self.do(lambda: self.client.gcode(script, timeout=timeout), done, on_error or _default_err, urgent=urgent)
        return True

    def handle_prompt_button(self, gcode_script: str):
        """Handle a button press from an action:prompt dialog.
        Sends the gcode through the normal gcode() path which enforces extrusion_lock.
        """
        if not gcode_script:
            return False
        if gcode_script.strip().upper() == "CANCEL_PRINT":
            # same path as the Stop button: own thread, emergency stop offer if Klipper is stuck
            self.cancel_print()
            return True
        return self.gcode(gcode_script)

    STARTUP_TOOL_MAX_BYTES = 256 * 1024

    def start_print(self, path):
        if getattr(self, "plot_active", False):
            self.notify(self.tr("Plotter modu açık"))
            return False
        if getattr(self, "extrusion_lock", False):
            self.notify(self.tr("Ekstrüzyon kilidi açık"))
            return False
        if self.heating_lock:
            self.notify(self.tr("Isıtma kilidi açık"))
            return False
        if self.printing or self.cal.busy:
            self.notify(self.tr("Yazıcı meşgul"))
            return False
        plan = self.print_tool_plan(path)
        missing = tool_map.unresolved(plan)
        if missing:
            self.notify(self._tool_missing_text(missing[0]))
            return False
        with self._lock:
            self.pages = []
            self.tab = "home"
            self.dirty = True
            bed_mesh, home_z = bool(self.print_bed_mesh), bool(self.print_home_z)
            self.print_bed_mesh = self.print_home_z = True
            self.print_tool_overrides, self.print_tool_overrides_path = {}, None

        def start():
            self._launch_print(path, bed_mesh, home_z, plan)
        self.do(start, self.tr("Baskı başlatıldı"))
        return True

    def _launch_print(self, path, bed_mesh, home_z, plan):
        """Unified print-start sequence shared by internal and USB print flows."""
        known = self.meta.get(path)
        fresh = self.recheck_metadata(path)
        if plan is not None and fresh is not known:  # uploaded again since the page was shown
            plan = self.print_tool_plan(path, meta=fresh)
        if plan is None and self.ace_connected:
            try:
                plan = self.print_tool_plan(path, meta=self.client.metadata(path) or {})
            except MoonrakerError as exc:
                logging.warning("tool map: metadata failed: %s", exc)
        if plan is not None:
            missing = tool_map.unresolved(plan)
            if missing:
                raise MoonrakerError(self._tool_missing_text(missing[0]))
        self._send_print_options(bed_mesh, home_z)
        map_sent = False
        try:
            self._send_startup_tool(path)
            map_sent = bool(self._send_tool_map(path, plan))
            self.client.print_start(path)
        except Exception:
            # A request error does not prove the print did not start (a timeout
            # can come after Moonraker queued it): leave a running print alone.
            if not self._print_running():
                self._reset_g9111_options()
                if map_sent:
                    self._clear_tool_map()
            raise

    def _print_running(self):
        """True when Klipper reports a print in progress, or when that cannot be read (then nothing is cleaned)."""
        try:
            status = self.client.query({"print_stats": ["state"]}).get("print_stats") or {}
        except Exception as exc:  # noqa: BLE001 - never mask the original start error
            logging.warning("print start cleanup skipped: print state query failed: %s", exc)
            return True
        return status.get("state") in ("printing", "paused")

    def _clear_tool_map(self):
        """Best-effort: drop a tool map sent for a print that never started, so another print cannot inherit it."""
        try:
            self.client.gcode("ACE_SET_TOOL_MAP CLEAR=1", timeout=10)
        except Exception as exc:  # noqa: BLE001 - never mask the original start error
            logging.warning("tool map: could not clear after a failed start: %s", exc)

    def _reset_g9111_options(self):
        """Best-effort reset of G9111 one-shot variables after a failed print start."""
        try:
            status = self.client.query({"gcode_macro G9111": None}).get("gcode_macro G9111") or {}
        except Exception as exc:  # noqa: BLE001 - never mask the original start error
            logging.warning("print options reset: query failed: %s", exc)
            return
        defaults = (("bed_mesh", 1), ("home_z", 1), ("initial_tool", -1))
        lines = [
            "SET_GCODE_VARIABLE MACRO=G9111 VARIABLE=%s VALUE=%d" % (name, value)
            for name, value in defaults if name in status
        ]
        if not lines:
            return
        try:
            self.client.gcode("\n".join(lines), timeout=10)
        except Exception as exc:  # noqa: BLE001 - never mask the original start error
            logging.warning("print options reset: could not reset %s: %s", lines, exc)

    def _send_startup_tool(self, path):
        """Tell G9111 which tool the file selects first, reading only a bounded file prefix."""
        tool = None
        try:
            head_fn = getattr(self.client, "download_head", None)
            raw = head_fn(path, max_bytes=self.STARTUP_TOOL_MAX_BYTES) if callable(head_fn) else None
            if not isinstance(raw, (bytes, bytearray)):
                # Fallback only for minimal test stubs that expose download() without download_head().
                fallback = self.client.download(path)
                raw = fallback[:self.STARTUP_TOOL_MAX_BYTES] if isinstance(fallback, (bytes, bytearray)) else None
            tool = tool_map.first_tool(raw) if raw is not None else None
        except Exception as exc:  # noqa: BLE001 - unknown tool must not block a print
            logging.warning("startup tool: could not read first tool from %s: %s", path, exc)
        if tool is None:
            metadata = self.meta.get(path) or {}
            referenced = metadata.get("referenced_tools") or ()
            if len(referenced) == 1 and str(referenced[0]).isdigit():
                tool = int(referenced[0])
        if tool is None:
            tool = -1
        try:
            status = self.client.query({"gcode_macro G9111": None}).get("gcode_macro G9111") or {}
            if "initial_tool" in status:
                self.client.gcode("SET_GCODE_VARIABLE MACRO=G9111 VARIABLE=initial_tool VALUE=%d" % tool, timeout=10)
        except Exception as exc:  # noqa: BLE001
            logging.warning("startup tool: could not set G9111 initial_tool: %s", exc)

    def _tool_missing_text(self, entry):
        return self.tr("ACE: T%d (%s) için dolu yuva yok") % (entry["tool"], entry["material"] or "?")

    def _send_tool_map(self, path, plan):
        """Send the file tool -> ACE slot map before the print. Raises (the print is not started) when a tool
        has no loaded slot or the map cannot be set, so the print never waits on an empty slot."""
        if plan is None and self.ace_connected:
            try:
                plan = self.print_tool_plan(path, meta=self.client.metadata(path) or {})
            except MoonrakerError as exc:
                logging.warning("tool map: metadata failed: %s", exc)
        if plan is None:
            return  # no ACE: external spool, the driver skips T<n>
        missing = tool_map.unresolved(plan)
        if missing:
            raise MoonrakerError(self._tool_missing_text(missing[0]))
        try:
            self.client.gcode(tool_map.map_command(plan), timeout=10)
        except MoonrakerError as exc:
            raise MoonrakerError(self.tr("ACE yuva eşleştirmesi gönderilemedi: %s") % exc)
        return True

    def _send_print_options(self, bed_mesh, home_z):
        """Set the G9111 start options; skipped when the macro lacks them, never blocks the print."""
        try:
            status = self.client.query({"gcode_macro G9111": None}).get("gcode_macro G9111") or {}
        except Exception as exc:  # noqa: BLE001 - an option failure must not stop the print
            logging.warning("print options: query failed: %s", exc)
            return
        lines = ["SET_GCODE_VARIABLE MACRO=G9111 VARIABLE=%s VALUE=%d" % (name, int(value))
                 for name, value in (("bed_mesh", bed_mesh), ("home_z", home_z)) if name in status]
        if not lines:
            return
        try:
            self.client.gcode("\n".join(lines), timeout=10)
        except Exception as exc:  # noqa: BLE001
            logging.warning("print options: could not set %s: %s", lines, exc)

    def resume_print(self):
        if getattr(self, "plot_active", False):
            return self.plot_resume()
        if getattr(self, "extrusion_lock", False):
            self.log_event("Ekstrüzyon engellendi: print_resume", severity="warn", source="gcode")
            self.notify(self.tr("Ekstrüzyon kilidi açık"))
            return False
        if self.heating_lock:
            self.notify(self.tr("Isıtma kilidi açık"))
            return False
        self.do(self.client.print_resume)
        return True

    def heating_started_already(self):
        return self.get("extruder", "target") > 0 or self.get("heater_bed", "target") > 0

    def request_heat(self, targets, done=None):
        """Set heater targets ({"extruder": C, "heater_bed": C}); asks first when this would start heating.

        The question is skipped when the heating lock is on (gcode() refuses anyway), when something is already
        heating, when every target is 0 (switching off) or after "don't ask again" was ticked.
        """
        clean = {}
        for name, value in targets.items():
            limit = self.setting(name, "max_temp", 0)
            clean[name] = max(0, min(limit, int(round(value)))) if limit else max(0, int(round(value)))
        lines = []
        if "extruder" in clean:
            lines.append("M104 S%d" % clean["extruder"])
        if "heater_bed" in clean:
            lines.append("M140 S%d" % clean["heater_bed"])
        script = "\n".join(lines)

        def run():
            return self.gcode(script, done)

        if (not any(clean.values()) or self.heating_lock or self.heating_confirm_skip
                or self.heating_started_already()):
            return run()
        noz, bed = clean.get("extruder", 0), clean.get("heater_bed", 0)
        if noz and bed:
            text = self.tr("Isıtma başlatılsın mı? (nozul %d°C, tabla %d°C)") % (noz, bed)
        elif noz:
            text = self.tr("Isıtma başlatılsın mı? (nozul %d°C)") % noz
        else:
            text = self.tr("Isıtma başlatılsın mı? (tabla %d°C)") % bed
        holder = {}

        def accepted():
            if holder["dialog"].option_state:
                self.set_heating_confirm_skip(True)
            run()

        self.confirm(text, accepted, "primary", yes_label="Isıt",
                     option_label="Bir daha sorma")
        with self._lock:
            holder["dialog"] = self.modal
        return True

    def heat_change_in_print(self, change, action):
        """Switching a heater off or taking a preset: one wrong tap must not cool a running print."""
        if self.printing and change:
            self.confirm(self.tr("Baskı sürüyor. Sıcaklık değişirse baskı bozulabilir. Devam edilsin mi?"),
                         action, "danger")
        else:
            action()

    BED_MESH_REMEASURE_MINUTES = 8  # VARSAYIM: LeviQ duration was not measured on the printer yet

    def request_bed_remeasure(self):
        """"Yeniden ölç": heats the bed and nozzle, so it is locked by the heating lock and needs a confirmation."""
        if getattr(self, "plot_active", False) or getattr(self, "plot_pen_fitted", False):
            self.notify(self.tr("Plotter modu açık"))
            return False
        if self.heating_lock:
            self.notify(self.tr("Isıtma kilidi açık"))
            return False
        if not self.idle:
            return False
        self.confirm(
            self.tr("Tabla ısıtılacak, ölçüm yaklaşık %d dk sürer. Tabla boş ve temiz olsun. Başlatılsın mı?")
            % self.BED_MESH_REMEASURE_MINUTES,
            lambda: self.start_wizard("level"), "primary", yes_label="Başlat")
        return True

    def cancel_print(self):
        """Cancel the print on its own thread so a queued long call cannot hold it back.

        When Klipper is stuck in a long blocking command the cancel request
        times out; then offer the emergency stop, which bypasses the G-code
        queue. It is never sent without the user's confirmation.
        """
        def on_error(msg):
            if "timed out" in msg.lower() or "zaman aşımı" in msg.lower():
                self.confirm(
                    self.tr(
                        "Klipper meşgul, iptal hemen çalışmadı.\n\nAcil durdurma yapılsın mı? "
                        "Yazıcı hemen durur, ısıtıcılar kapanır."
                    ),
                    lambda: self.do(self.client.emergency_stop, self.tr("Acil durdurma gönderildi"), urgent=True),
                    kind="danger",
                    yes_label="Evet, durdur",
                    no_label="Bekle",
                    is_estop=True,
                )
            else:
                self.notify(self.tr_error(msg))
        self.do(self.client.print_cancel, self.tr("Baskı iptal ediliyor"), on_error=on_error, urgent=True)

    def pause_print(self):
        def on_error(msg):
            # behind the start macro or a tool change: PAUSE runs when that is done
            if "timed out" in msg.lower() or "zaman aşımı" in msg.lower():
                self.notify(self.tr("Klipper meşgul. Süren adım bitince duraklayacak."), 8, "warn")
            else:
                self.notify(self.tr_error(msg))
        self.do(self.client.print_pause, on_error=on_error, urgent=True)

    def request_emergency_stop(self):
        with self._lock:
            if isinstance(self.modal, Confirm) and self.modal.is_estop:
                return
        self.confirm(
            self.tr(
                "Acil durdurma yapılsın mı?\n\nYazıcı hemen durur, ısıtıcılar kapanır. "
                "Devam etmek için Klipper yeniden başlatılmalıdır."
            ),
            lambda: self.do(self.client.emergency_stop, self.tr("Acil durdurma gönderildi"), urgent=True),
            kind="danger",
            yes_label="Evet, durdur",
            no_label="Vazgeç",
            is_estop=True,
        )
