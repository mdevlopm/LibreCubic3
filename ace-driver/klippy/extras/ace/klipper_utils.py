"""Small helpers for talking to Klipper from driver code that is NOT running
inside a G-code command (reactor callbacks, timers)."""

import re


_CHECKSUM_RE = re.compile(r'\*\s*\d+\s*$')
_TOOL_RE = re.compile(r'^(?:N\d+\s+)?T(\d+)(?:\s|$)')
_MOVE_E_RE = re.compile(r'^(?:N\d+\s+)?G0?[01]\b.*\bE([+-]?(?:\d+(?:\.\d*)?|\.\d+))')

# Hard bounds so a large single-color G-code without T<n> can never stall
# Klipper's single-threaded reactor (ARM Cortex-A7). 512 KiB comfortably covers
# multi-thumbnail slicer headers while keeping scan latency to a few ms.
MAX_INITIAL_TOOL_SCAN_BYTES = 524288
MAX_INITIAL_TOOL_SCAN_LINES = 10000


def detect_initial_tool_from_gcode(
    printer,
    max_bytes=MAX_INITIAL_TOOL_SCAN_BYTES,
    max_lines=MAX_INITIAL_TOOL_SCAN_LINES,
):
    """
    Parse the current G-code file header to detect the first tool (T command).

    Returns:
        int: Tool number (0-based) or -1 if not found or no file loaded.
    """
    try:
        virtual_sdcard = printer.lookup_object("virtual_sdcard", None)
        if virtual_sdcard is None:
            return -1

        # In Klipper's VirtualSD (klippy/extras/virtual_sdcard.py), file_path is
        # a method (`def file_path(self)`), not a string attribute.
        file_path = getattr(virtual_sdcard, "file_path", None)
        if callable(file_path):
            file_path = file_path()
        if not isinstance(file_path, str) or not file_path:
            return -1

        bytes_read = 0
        cmd_lines = 0
        with open(file_path, 'r', encoding='utf-8', errors='ignore') as f:
            for line in f:
                bytes_read += len(line)
                if max_bytes and bytes_read > max_bytes:
                    break
                # Fast-path skip blank/comment lines (including base64 thumbnails)
                # before invoking regexes.
                lead = line.lstrip()
                if not lead or lead[0] == ';':
                    continue
                stripped = lead.split(';', 1)[0].strip().upper()
                if '*' in stripped:
                    stripped = _CHECKSUM_RE.sub('', stripped).strip()
                if not stripped:
                    continue
                cmd_lines += 1
                if max_lines and cmd_lines > max_lines:
                    break
                # Klipper/slicers issue tool changes as standalone Tn
                # commands. Some senders add an N line number and/or a
                # RepRap checksum. Do not mistake a T parameter on G1/M-code
                # for a tool selection.
                match = _TOOL_RE.match(stripped)
                if match:
                    return int(match.group(1))
                # Stop once real print extrusion begins: initial tool selection
                # always precedes body extrusion moves.
                ext_match = _MOVE_E_RE.match(stripped)
                if ext_match and float(ext_match.group(1)) > 0.0:
                    return -1

        return -1  # No T command found
    except Exception:
        return -1  # File read error or any other issue


def store_initial_tool(printer, tool_num):
    """Synchronously publish the detected tool to the startup macro.

    This is called from ACE_DETECT_INITIAL_TOOL while the G-code command
    processor is already executing.  Mutating the macro's variables directly
    avoids injecting a nested SET_GCODE_VARIABLE command whose ordering would
    depend on run_script_from_command semantics.
    """
    macro = printer.lookup_object("gcode_macro _ACE_DETECTED_TOOL", None)
    if macro is None or not hasattr(macro, "variables"):
        return False
    macro.variables["tool"] = int(tool_num)
    return True


def sync_gcode_position(printer):
    """After toolhead.move(): without this the next G1 also drives the extruder back by the same length."""
    gcode_move = printer.lookup_object('gcode_move', None)
    if gcode_move is not None:
        gcode_move.reset_last_position()


def pause_print_from_event(printer, gcode):
    """Pause the print the way Klipper's own filament_switch_sensor does.

    ``gcode.run_script_from_command()`` does not take ``gcode.mutex`` (it is
    meant for use from inside a G-code handler). Called from a reactor callback
    it would run PAUSE in the middle of whatever command currently holds the
    mutex (a move sequence, ``M109``, a macro), corrupting the saved PAUSE
    state. From an event the correct sequence is:

    1. ``pause_resume.send_pause_command()`` - stops virtual_sdcard reading
       immediately (the current line finishes);
    2. ``gcode.run_script("PAUSE")`` - queued behind the running command via
       the G-code mutex.

    Must be called from its own greenlet (``reactor.register_callback``): the
    mutex wait pauses the calling greenlet.
    """
    pause_resume = printer.lookup_object("pause_resume", None)
    send = getattr(pause_resume, "send_pause_command", None)
    if callable(send):
        send()
    runner = getattr(gcode, "run_script", None) or gcode.run_script_from_command
    runner("PAUSE")
