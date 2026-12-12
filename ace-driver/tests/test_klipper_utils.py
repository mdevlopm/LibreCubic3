"""Tests for klipper_utils.py helper functions."""

import unittest
import tempfile
import os
import sys

# Add parent directory to path to import the module
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

# Import only the function we need, without triggering full module imports
import importlib.util
spec = importlib.util.spec_from_file_location(
    "klipper_utils",
    os.path.join(os.path.dirname(__file__), '../klippy/extras/ace/klipper_utils.py')
)
klipper_utils = importlib.util.module_from_spec(spec)
spec.loader.exec_module(klipper_utils)
detect_initial_tool_from_gcode = klipper_utils.detect_initial_tool_from_gcode
store_initial_tool = klipper_utils.store_initial_tool


class FakePrinter:
    """Fake printer object for testing."""
    
    def __init__(self, file_path=None):
        self.file_path = file_path
    
    def lookup_object(self, name, default=None):
        if name == "virtual_sdcard":
            return FakeVirtualSDCard(self.file_path)
        return default


class FakeVirtualSDCard:
    """Fake virtual_sdcard matching Klipper's `def file_path(self)` method."""

    def __init__(self, file_path):
        self._file_path = file_path

    def file_path(self):
        return self._file_path


class DetectInitialToolTests(unittest.TestCase):
    """Test initial tool detection from G-code files."""
    
    def test_no_virtual_sdcard(self):
        """Returns -1 when virtual_sdcard is not available."""
        printer = FakePrinter(None)
        
        class NoSDCardPrinter:
            def lookup_object(self, name, default=None):
                return None
        
        result = detect_initial_tool_from_gcode(NoSDCardPrinter())
        self.assertEqual(result, -1)
    
    def test_no_file_loaded(self):
        """Returns -1 when no file is loaded."""
        printer = FakePrinter("")
        result = detect_initial_tool_from_gcode(printer)
        self.assertEqual(result, -1)
    
    def test_file_not_found(self):
        """Returns -1 when file doesn't exist."""
        printer = FakePrinter("/nonexistent/file.gcode")
        result = detect_initial_tool_from_gcode(printer)
        self.assertEqual(result, -1)
    
    def test_simple_t0_command(self):
        """Detects T0 as first tool."""
        with tempfile.NamedTemporaryFile(mode='w', suffix='.gcode', delete=False) as f:
            f.write("; Start G-code\n")
            f.write("G28\n")
            f.write("T0\n")
            f.write("G1 X10 Y10\n")
            f.flush()
            
            try:
                printer = FakePrinter(f.name)
                result = detect_initial_tool_from_gcode(printer)
                self.assertEqual(result, 0)
            finally:
                os.unlink(f.name)


    def test_t1_command(self):
        """Detects T1 as first tool."""
        with tempfile.NamedTemporaryFile(mode='w', suffix='.gcode', delete=False) as f:
            f.write("; Multi-material print\n")
            f.write("G28\n")
            f.write("M104 S210\n")
            f.write("T1\n")
            f.write("G1 E5\n")
            f.flush()
            
            try:
                printer = FakePrinter(f.name)
                result = detect_initial_tool_from_gcode(printer)
                self.assertEqual(result, 1)
            finally:
                os.unlink(f.name)
    
    def test_t2_command(self):
        """Detects T2 as first tool."""
        with tempfile.NamedTemporaryFile(mode='w', suffix='.gcode', delete=False) as f:
            f.write("T2\n")
            f.flush()
            
            try:
                printer = FakePrinter(f.name)
                result = detect_initial_tool_from_gcode(printer)
                self.assertEqual(result, 2)
            finally:
                os.unlink(f.name)
    
    def test_t3_command(self):
        """Detects T3 as first tool."""
        with tempfile.NamedTemporaryFile(mode='w', suffix='.gcode', delete=False) as f:
            f.write("; Fourth tool\n")
            f.write("T3\n")
            f.flush()
            
            try:
                printer = FakePrinter(f.name)
                result = detect_initial_tool_from_gcode(printer)
                self.assertEqual(result, 3)
            finally:
                os.unlink(f.name)
    
    def test_no_t_command(self):
        """Returns -1 when no T command is found."""
        with tempfile.NamedTemporaryFile(mode='w', suffix='.gcode', delete=False) as f:
            f.write("; Single extruder print\n")
            f.write("G28\n")
            f.write("M104 S210\n")
            f.write("G1 X10 Y10\n")
            f.write("G1 E5\n")
            f.flush()
            
            try:
                printer = FakePrinter(f.name)
                result = detect_initial_tool_from_gcode(printer)
                self.assertEqual(result, -1)
            finally:
                os.unlink(f.name)
    
    def test_t_command_with_comment(self):
        """Detects T command even with inline comment."""
        with tempfile.NamedTemporaryFile(mode='w', suffix='.gcode', delete=False) as f:
            f.write("T1 ; Select tool 1\n")
            f.flush()
            
            try:
                printer = FakePrinter(f.name)
                result = detect_initial_tool_from_gcode(printer)
                self.assertEqual(result, 1)
            finally:
                os.unlink(f.name)
    
    def test_ignores_t_parameter_mid_line(self):
        """A T parameter on a move is not a standalone tool selection."""
        with tempfile.NamedTemporaryFile(mode='w', suffix='.gcode', delete=False) as f:
            f.write("G1 X10 T2 Y20\nT1\n")
            f.flush()
            
            try:
                printer = FakePrinter(f.name)
                result = detect_initial_tool_from_gcode(printer)
                self.assertEqual(result, 1)
            finally:
                os.unlink(f.name)
    
    def test_lowercase_t_command(self):
        """Detects lowercase t command (normalized to uppercase)."""
        with tempfile.NamedTemporaryFile(mode='w', suffix='.gcode', delete=False) as f:
            f.write("t1\n")
            f.flush()
            
            try:
                printer = FakePrinter(f.name)
                result = detect_initial_tool_from_gcode(printer)
                self.assertEqual(result, 1)
            finally:
                os.unlink(f.name)
    
    def test_detects_tool_after_long_header(self):
        """Does not impose a line-count cutoff on G-code headers."""
        with tempfile.NamedTemporaryFile(mode='w', suffix='.gcode', delete=False) as f:
            # Write 6000 lines of junk
            for i in range(6000):
                f.write(f"G1 X{i}\n")
            f.write("T2 ; initial tool after long header\n")
            f.flush()
            
            try:
                printer = FakePrinter(f.name)
                result = detect_initial_tool_from_gcode(printer)
                self.assertEqual(result, 2)
            finally:
                os.unlink(f.name)
    
    def test_tool_command_with_checksum(self):
        with tempfile.NamedTemporaryFile(mode='w', suffix='.gcode', delete=False) as f:
            f.write("T1*42\n")
            f.flush()
            try:
                self.assertEqual(detect_initial_tool_from_gcode(FakePrinter(f.name)), 1)
            finally:
                os.unlink(f.name)

    def test_numbered_tool_command_with_comment_and_checksum(self):
        """Accepts a line-numbered standalone T command with a checksum."""
        with tempfile.NamedTemporaryFile(mode='w', suffix='.gcode', delete=False) as f:
            f.write("N123 T1*42 ; select initial tool\n")
            f.flush()
            try:
                self.assertEqual(detect_initial_tool_from_gcode(FakePrinter(f.name)), 1)
            finally:
                os.unlink(f.name)

    def test_does_not_treat_parameter_as_tool_command(self):
        with tempfile.NamedTemporaryFile(mode='w', suffix='.gcode', delete=False) as f:
            f.write("G1 X10 T2 Y20\nT1\n")
            f.flush()
            try:
                self.assertEqual(detect_initial_tool_from_gcode(FakePrinter(f.name)), 1)
            finally:
                os.unlink(f.name)

    def test_first_t_command_wins(self):
        """Returns the first T command, ignores later ones."""
        with tempfile.NamedTemporaryFile(mode='w', suffix='.gcode', delete=False) as f:
            f.write("T2\n")
            f.write("G1 X10\n")
            f.write("T1\n")
            f.write("T0\n")
            f.flush()
            
            try:
                printer = FakePrinter(f.name)
                result = detect_initial_tool_from_gcode(printer)
                self.assertEqual(result, 2)
            finally:
                os.unlink(f.name)
    
    def test_ignores_commented_t_command(self):
        """Ignores T commands inside comments."""
        with tempfile.NamedTemporaryFile(mode='w', suffix='.gcode', delete=False) as f:
            f.write("; T2 would be wrong\n")
            f.write("; This is a comment with T1\n")
            f.write("T0\n")
            f.flush()
            
            try:
                printer = FakePrinter(f.name)
                result = detect_initial_tool_from_gcode(printer)
                self.assertEqual(result, 0)
            finally:
                os.unlink(f.name)
    
    def test_whitespace_variations(self):
        """Handles various whitespace around T command."""
        with tempfile.NamedTemporaryFile(mode='w', suffix='.gcode', delete=False) as f:
            f.write("   T1   \n")
            f.flush()
            
            try:
                printer = FakePrinter(f.name)
                result = detect_initial_tool_from_gcode(printer)
                self.assertEqual(result, 1)
            finally:
                os.unlink(f.name)
    
    def test_empty_file(self):
        """Returns -1 for empty file."""
        with tempfile.NamedTemporaryFile(mode='w', suffix='.gcode', delete=False) as f:
            f.flush()
            
            try:
                printer = FakePrinter(f.name)
                result = detect_initial_tool_from_gcode(printer)
                self.assertEqual(result, -1)
            finally:
                os.unlink(f.name)

    def test_stops_at_first_positive_extrusion_move(self):
        """Stops scanning once print body extrusion starts (ignores mid-print T<n>)."""
        with tempfile.NamedTemporaryFile(mode='w', suffix='.gcode', delete=False) as f:
            f.write("; Single color body with late T2\n")
            f.write("G28\n")
            f.write("G1 E-2 F1800\n")  # negative retract must not abort scan
            f.write("G1 X50 Y50 E0.45 F1500\n")  # body extrusion starts
            f.write("T2\n")
            f.flush()
            try:
                self.assertEqual(detect_initial_tool_from_gcode(FakePrinter(f.name)), -1)
            finally:
                os.unlink(f.name)

    def test_allows_pre_tool_retract_before_initial_tool(self):
        """A negative retract in start G-code does not prevent detecting T1."""
        with tempfile.NamedTemporaryFile(mode='w', suffix='.gcode', delete=False) as f:
            f.write("G28\n")
            f.write("G1 E-2 F1800\n")
            f.write("T1\n")
            f.write("G1 X10 Y10 E0.5\n")
            f.flush()
            try:
                self.assertEqual(detect_initial_tool_from_gcode(FakePrinter(f.name)), 1)
            finally:
                os.unlink(f.name)

    def test_enforces_byte_and_line_scan_bounds(self):
        """Large single-color files stop at scan bounds without scanning to EOF."""
        with tempfile.NamedTemporaryFile(mode='w', suffix='.gcode', delete=False) as f:
            for i in range(200):
                f.write(f"G1 X{i} Y{i}\n")
            f.write("T3\n")
            f.flush()
            try:
                # Tight cap stops before T3
                self.assertEqual(
                    detect_initial_tool_from_gcode(FakePrinter(f.name), max_lines=50),
                    -1,
                )
                self.assertEqual(
                    detect_initial_tool_from_gcode(FakePrinter(f.name), max_bytes=200),
                    -1,
                )
                # Default bounds find it
                self.assertEqual(detect_initial_tool_from_gcode(FakePrinter(f.name)), 3)
            finally:
                os.unlink(f.name)

    def test_also_handles_plain_string_file_path_attribute(self):
        """Gracefully supports string file_path attribute in addition to Klipper's method."""
        class StringAttrSD:
            def __init__(self, path):
                self.file_path = path

        class StrPrinter:
            def __init__(self, path):
                self._sd = StringAttrSD(path)

            def lookup_object(self, name, default=None):
                return self._sd if name == "virtual_sdcard" else default

        with tempfile.NamedTemporaryFile(mode='w', suffix='.gcode', delete=False) as f:
            f.write("T2\n")
            f.flush()
            try:
                self.assertEqual(detect_initial_tool_from_gcode(StrPrinter(f.name)), 2)
            finally:
                os.unlink(f.name)


class StoreInitialToolTests(unittest.TestCase):
    def test_stores_integer_directly_on_macro_variables(self):
        class Macro:
            def __init__(self):
                self.variables = {"tool": -1}

        macro = Macro()

        class Printer:
            def lookup_object(self, name, default=None):
                self.name = name
                return macro

        printer = Printer()
        self.assertTrue(store_initial_tool(printer, "2"))
        self.assertEqual(printer.name, "gcode_macro _ACE_DETECTED_TOOL")
        self.assertEqual(macro.variables["tool"], 2)
        self.assertIsInstance(macro.variables["tool"], int)

    def test_returns_false_gracefully_when_macro_is_absent(self):
        class EmptyPrinter:
            def lookup_object(self, name, default=None):
                return default

        self.assertFalse(store_initial_tool(EmptyPrinter(), 1))


if __name__ == '__main__':
    unittest.main()
