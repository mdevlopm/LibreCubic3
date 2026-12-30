"""Unit tests for T1:
(a) ACE Pro dryer display bug (diagnostic firmware fan_speed bitfield + invalid raw values)
(b) File deletion with confirmation dialog (Moonraker DELETE /server/files/gcodes/<path>)
(c) USB drive detection (/mnt/udisk), G-code listing, streaming copy, and direct print.
"""

import os
import tempfile
import unittest
from unittest import mock

from fake_moonraker import FakePrinter, serve
from kobra_screen import i18n, render_pil, screens, usb_files
from kobra_screen.app import App
from kobra_screen.moonraker import Moonraker, MoonrakerError
from kobra_screen.render_pil import SCALE, font, render, text_line_height, text_width, wrap
from kobra_screen.widgets import (
    HEIGHT, WIDTH, Button, Crosshair, Label, Panel, button_parts, button_sub_text_size,
    button_text_size, label_unit_size,
)


def _assert_layout_fits(test_case, app, name):
    """Same strict 272x480 vertical/horizontal/overlap check used by test_i18n.py."""
    from PIL import Image, ImageDraw

    draw = ImageDraw.Draw(Image.new("L", (1, 1)))
    placed = app.layout()
    test_case.assertLessEqual(
        app.content_bottom, app.content_limit,
        "%s overflows vertically (%d > %d)" % (name, app.content_bottom, app.content_limit),
    )
    fg = []
    for item in placed:
        test_case.assertGreaterEqual(item.x, 0, name)
        test_case.assertLessEqual(item.x + item.w, WIDTH, name)
        test_case.assertLessEqual(item.y + item.h, HEIGHT, name)
        widget = item.widget
        if isinstance(widget, Button):
            test_case.assertGreaterEqual(item.h, 28, "%s: %r too short" % (name, widget.text))
            _, box = button_parts(item)
            if box and widget.text:
                if widget.sub:
                    test_case.assertGreaterEqual(box[3], 36, "%s: %r sub box too short" % (name, widget.text))
                    test_case.assertLessEqual(
                        text_width(widget.sub, "small") * 1.15, box[2],
                        "%s: sub %r overflows button" % (name, widget.sub),
                    )
                    sz = button_sub_text_size(item, box[2])
                    if not str(widget.text).endswith((".gcode", ".gco", ".g")):
                        test_case.assertLessEqual(
                            text_width(widget.text, sz) * 1.15, box[2],
                            "%s: %r overflows button" % (name, widget.text),
                        )
                else:
                    sz = button_text_size(item)
                    lh = text_line_height(sz)
                    test_case.assertLessEqual(lh, box[3] + 0.5, "%s: %r line height overflow" % (name, widget.text))
                    if "\n" not in widget.text and box[3] < 2 * lh:
                        test_case.assertLessEqual(
                            text_width(widget.text, sz) * 1.15, box[2],
                            "%s: %r overflows button (%.1f > %d)" % (
                                name, widget.text, text_width(widget.text, sz) * 1.15, box[2]),
                        )
                    else:
                        lines = wrap(draw, widget.text, font(sz), (box[2] / 1.15) * SCALE)
                        test_case.assertLessEqual(len(lines) * lh, box[3] + 1.0, "%s: %r wrapped overflow" % (name, widget.text))
        elif isinstance(widget, Label) and widget.text:
            lh = text_line_height(widget.size)
            test_case.assertLessEqual(lh, item.h + 0.5, "%s: %r line height overflow" % (name, widget.text))
            if widget.unit:
                total_w = text_width(widget.text, widget.size) + 2 + text_width(widget.unit, label_unit_size(widget.size))
                test_case.assertLessEqual(total_w * 1.15, item.w, "%s: %r%s overflow" % (name, widget.text, widget.unit))
            elif "\n" not in widget.text and item.h < 2 * lh:
                if not str(widget.text).endswith((".gcode", ".gco", ".g")):
                    test_case.assertLessEqual(
                        text_width(widget.text, widget.size) * 1.15, item.w,
                        "%s: %r overflows label (%.1f > %d)" % (
                            name, widget.text, text_width(widget.text, widget.size) * 1.15, item.w),
                    )
            else:
                lines = wrap(draw, widget.text, font(widget.size), (item.w / 1.15) * SCALE)
                test_case.assertLessEqual(len(lines) * lh, item.h + 1.5, "%s: %r wrapped overflow" % (name, widget.text))
        if not isinstance(widget, (Panel, Crosshair)):
            is_toast = (
                bool(app.message)
                and isinstance(widget, Button)
                and item.x == 12
                and item.w == WIDTH - 24
                and item.h == 44
                and item.y in (HEIGHT - 64 - 52, HEIGHT - 52)
            )
            if not is_toast:
                fg.append(item)
    for i in range(len(fg)):
        a = fg[i]
        for j in range(i + 1, len(fg)):
            b = fg[j]
            ox = min(a.x + a.w, b.x + b.w) - max(a.x, b.x)
            oy = min(a.y + a.h, b.y + b.h) - max(a.y, b.y)
            test_case.assertFalse(ox > 1 and oy > 1, "%s: sibling overlap" % name)
    test_case.assertEqual(render(placed).size, (WIDTH, HEIGHT))


class AceDryerDisplayTests(unittest.TestCase):
    """(a) ACE Pro dryer display must not render diagnostic fan_speed bitfields or garbage values."""

    def setUp(self):
        self.printer = FakePrinter()
        self.httpd = serve(self.printer, simulate=False)
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.app = App(
            Moonraker("127.0.0.1", self.httpd.server_address[1]),
            cache_dir=self.tmp.name,
            rinkhals_home=self.tmp.name,
        )
        self.app.refresh()

    def texts(self):
        return [item.widget.text for item in self.app.layout() if hasattr(item.widget, "text")]

    def test_diagnostic_fan_speed_bitfield_hidden_during_drying_and_status(self):
        """tools/ace-fw/patch_diag.py packs reset flags into fan_speed (bit 23 set); must never show as RPM."""
        # Example values from patch_diag.py: power-on (0x02800000 = 41943040), watchdog+HardFault (0x0890c1f4 = 143704564)
        for diag_word in (1 << 23, 0x02800000, 0x03800000, 0x0890C1F4):
            self.assertTrue(screens._is_diag_fan_speed(diag_word))
            self.assertIsNone(screens._ace_fan_rpm({"fan_speed": diag_word}))

            ace = self.printer.status["ace_instance_0"]
            ace["fan_speed"] = diag_word
            ace["dryer_status"] = {"status": "drying", "target_temp": 45, "duration": 240, "remain_time": 14400}
            self.app.refresh()

            # Filament tab, dryer segment (drying active)
            self.app.select_tab("filament")
            self.app.filament_seg = "dry"
            texts = self.texts()
            self.assertIn("Kurutuyor", texts)
            self.assertIn("Kalan 4sa 00dk", texts)
            self.assertIn("26° / 45°C", texts)
            self.assertFalse(any("rpm" in t for t in texts), "diag word leaked as rpm: %r" % (texts,))
            self.assertFalse(any(str(diag_word) in t for t in texts))

            # ACE Pro settings -> Status tab (Kabin / Fan row)
            self.app.open("ace")
            status_texts = self.texts()
            self.assertIn("26°C", status_texts)
            self.assertFalse(any("rpm" in t for t in status_texts), "diag word leaked in status: %r" % (status_texts,))
            self.assertFalse(any(str(diag_word) in t for t in status_texts))
            self.app.back()

    def test_stock_fixed_fan_speed_labeled_and_garbage_values_sanitized(self):
        # Stock firmware constant 7000 is not a measured RPM: hidden as rpm, labeled fixed in status
        self.assertTrue(screens._is_stock_fixed_fan_speed(7000))
        self.assertFalse(screens._is_stock_fixed_fan_speed(5200))
        self.assertIsNone(screens._ace_fan_rpm({"fan_speed": 7000}))
        self.assertEqual(screens._ace_fan_rpm({"fan_speed": 5200}), 5200)
        self.assertEqual(screens._ace_fan_rpm({"fan_speed": 0}), 0)

    def test_dryer_progress_guards_corrupt_duration_and_remain_values(self):
        self.assertAlmostEqual(screens._dryer_progress({"duration": 60}, 1800), 0.5)
        for bad_dur in ("invalid", float("inf"), float("-inf"), float("nan"), True, False, -10, None):
            val = screens._dryer_progress({"duration": bad_dur}, 600)
            self.assertGreaterEqual(val, 0.0)
            self.assertLessEqual(val, 1.0)
        for bad_rem in ("invalid", float("inf"), float("nan"), True, -5):
            val = screens._dryer_progress({"duration": 60}, bad_rem)
            self.assertGreaterEqual(val, 0.0)
            self.assertLessEqual(val, 1.0)
        self.assertIsNone(screens._ace_fan_rpm({"fan_speed": -100}))
        self.assertIsNone(screens._ace_fan_rpm({"fan_speed": 999999}))
        self.assertIsNone(screens._ace_fan_rpm({"fan_speed": float("nan")}))
        self.assertIsNone(screens._ace_fan_rpm({"fan_speed": True}))

        # Temperature and remain_time sanitization
        self.assertEqual(screens._format_ace_temp(26.400000000000002), "26")
        self.assertEqual(screens._format_ace_temp(None), "?")
        self.assertEqual(screens._format_ace_temp(float("nan")), "?")
        self.assertEqual(screens._format_ace_temp(65535), "?")
        self.assertEqual(screens._format_ace_temp(-999), "?")
        self.assertEqual(screens._dryer_remain_seconds({"remain_time": 4294967295}), 0)  # uint32 underflow
        self.assertEqual(screens._dryer_remain_seconds({"remain_time": -5}), 0)
        self.assertEqual(screens._dryer_remain_seconds({"remain_time": float("nan")}), 0)
        self.assertEqual(screens._dryer_remain_seconds({"remain_time": "bad"}), 0)
        self.assertEqual(screens._dryer_remain_seconds({"remain_time": 2400}), 2400)

        # Transient None target_temp & float temp while drying must never render "None°C" or fake "7000 rpm"
        ace = self.printer.status["ace_instance_0"]
        ace["temp"] = 28.400000000000002
        ace["fan_speed"] = 7000
        ace["dryer_status"] = {"status": "drying", "target_temp": None, "duration": 60, "remain_time": 4294967295}
        self.app.refresh()
        self.app.select_tab("filament")
        self.app.filament_seg = "dry"
        texts = self.texts()
        self.assertIn("28° / ?°C", texts)
        self.assertIn("Kalan 0sn", texts)
        self.assertNotIn("7000 rpm", texts)
        self.assertFalse(any("None" in t for t in texts))

        # Status page labels stock fixed 7000 as "sabit" (TR) / "fixed" (EN) instead of "7000 rpm"
        self.app.open("ace")
        self.assertIn("28°C · sabit", self.texts())
        self.assertFalse(any("7000 rpm" in t for t in self.texts()))
        self.app.set_language("en", persist=False)
        self.assertIn("28°C · fixed", self.texts())
        self.app.set_language("tr", persist=False)
        self.app.back()

        # Non-7000 measured fan speed still displays as RPM
        ace["fan_speed"] = 5200
        self.app.refresh()
        self.assertIn("5200 rpm", self.texts())
        self.app.open("ace")
        self.assertIn("28°C · 5200 rpm", self.texts())
        self.app.back()

    @unittest.skipUnless(render_pil.ui_font_available(), "needs AlibabaSans-Regular.ttf")
    def test_drying_with_diagnostic_fan_speed_fits_both_languages(self):
        ace = self.printer.status["ace_instance_0"]
        ace["fan_speed"] = 0x02800000
        ace["dryer_status"] = {"status": "drying", "target_temp": 45, "duration": 240, "remain_time": 14400}
        for lang in i18n.language_codes():
            self.app.set_language(lang, persist=False)
            self.app.refresh()
            self.app.select_tab("filament")
            self.app.filament_seg = "dry"
            _assert_layout_fits(self, self.app, "%s:filament_diag_drying" % lang)
            self.app.open("ace")
            _assert_layout_fits(self, self.app, "%s:ace_status_diag" % lang)
            self.app.back()


class FileDeleteTests(unittest.TestCase):
    """(b) File deletion with confirmation modal via Moonraker DELETE /server/files/gcodes/<path>."""

    def setUp(self):
        self.printer = FakePrinter()
        self.httpd = serve(self.printer, simulate=False)
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.app = App(
            Moonraker("127.0.0.1", self.httpd.server_address[1]),
            cache_dir=self.tmp.name,
            rinkhals_home=self.tmp.name,
        )
        self.app.extrusion_lock = False
        self.app.refresh()

    def press(self, *texts, icon=None):
        for text in texts:
            self.assertTrue(self.app.press(text, icon), "basılabilir düğme yok: %r" % text)
        self.app.refresh()

    def texts(self):
        return [item.widget.text for item in self.app.layout() if hasattr(item.widget, "text")]

    def enabled(self, text, icon=None):
        return any(
            isinstance(i.widget, Button) and i.widget.text == text and i.widget.action
            and (icon is None or i.widget.icon == icon)
            for i in self.app.layout()
        )

    def test_delete_requires_confirm_and_removes_file(self):
        self.press("Yazdır", "kutu_08.gcode")
        # Thumbnail & metadata cached on open
        self.assertIn("kutu_08.gcode", self.app.meta)
        thumb_path = self.app.meta["kutu_08.gcode"].get("thumbnail")
        self.assertTrue(thumb_path and os.path.exists(thumb_path))

        # Press Delete -> opens Confirm modal; Cancel keeps file intact
        self.press("Sil")
        self.assertIsNotNone(self.app.modal)
        self.assertIn("kutu_08.gcode dosyası kalıcı olarak silinsin mi?", self.texts())
        self.press("Vazgeç")
        self.assertIsNone(self.app.modal)
        self.assertTrue(any(f["path"] == "kutu_08.gcode" for f in self.printer.files))

        # Confirm Delete -> removes from Moonraker, cleans cache, navigates back to files list
        self.press("Sil")
        self.press("Sil")  # confirm yes_label="Sil"
        self.assertIsNone(self.app.modal)
        self.assertFalse(any(f["path"] == "kutu_08.gcode" for f in self.printer.files))
        self.assertFalse(any(f["path"] == "kutu_08.gcode" for f in self.app.state.files))
        self.assertNotIn("kutu_08.gcode", self.app.meta)
        self.assertFalse(os.path.exists(thumb_path))
        self.assertEqual(self.app.pages[-1][0], "files")
        self.assertIn("Dosya silindi", self.app.message)

    def test_delete_blocked_for_currently_printing_file(self):
        self.press("Yazdır", "kutu_08.gcode")
        self.printer.status["print_stats"].update(state="printing", filename="kutu_08.gcode")
        self.app.refresh()
        self.assertFalse(self.enabled("Sil"))
        self.assertFalse(self.app.delete_file("kutu_08.gcode"))
        self.assertIn("Yazdırılan dosya silinemez", self.app.message)
        self.assertTrue(any(f["path"] == "kutu_08.gcode" for f in self.printer.files))

    def test_delete_error_stays_on_file_page_and_reports_error(self):
        self.press("Yazdır", "kutu_08.gcode")
        # Remove behind the screen's back so Moonraker returns 404
        self.printer.files = [f for f in self.printer.files if f["path"] != "kutu_08.gcode"]
        self.press("Sil")
        self.press("Sil")
        self.assertEqual(self.app.pages[-1], ("file", "kutu_08.gcode"))
        self.assertIn("Not Found", self.app.message)

    def test_delete_file_with_spaces_and_subdir(self):
        special = "klasor/benim parcam.gcode"
        self.printer.files.append({"path": special, "modified": 1763999999, "size": 512})
        client = Moonraker("127.0.0.1", self.httpd.server_address[1])
        self.addCleanup(client.close)
        res = client.delete_file(special)
        self.assertEqual(res["item"]["path"], special)
        self.assertFalse(any(f["path"] == special for f in self.printer.files))


class UsbDetectionAndTransferTests(unittest.TestCase):
    """(c) USB mount detection (/mnt/udisk), file listing, streaming upload, and direct print."""

    def setUp(self):
        self.printer = FakePrinter()
        self.httpd = serve(self.printer, simulate=False)
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.usb_dir = os.path.join(self.tmp.name, "udisk")
        os.makedirs(self.usb_dir, exist_ok=True)
        self.app = App(
            Moonraker("127.0.0.1", self.httpd.server_address[1]),
            cache_dir=self.tmp.name,
            rinkhals_home=self.tmp.name,
            usb_root=self.usb_dir,
        )
        self.app.extrusion_lock = False
        self.app.refresh()

    def _write_usb(self, rel_path, content=b"G28\nG1 X10 Y10\n", mtime=None):
        full = os.path.join(self.usb_dir, rel_path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "wb") as fh:
            fh.write(content)
        if mtime is not None:
            os.utime(full, (mtime, mtime))
        return full

    def press(self, *texts, icon=None):
        for text in texts:
            self.assertTrue(self.app.press(text, icon), "basılabilir düğme yok: %r" % text)
        self.app.refresh()

    def texts(self):
        return [item.widget.text for item in self.app.layout() if hasattr(item.widget, "text")]

    def test_detect_usb_mount_proc_mounts_and_chroot_fallback(self):
        fake_udisk = os.path.join(self.tmp.name, "mnt", "udisk")
        os.makedirs(fake_udisk, exist_ok=True)
        mounts_file = os.path.join(self.tmp.name, "mounts")

        # 1. Empty /mnt/udisk directory on rootfs (not mounted) -> None
        with open(mounts_file, "w", encoding="utf-8") as fh:
            fh.write("/dev/root / ext4 rw 0 0\ntmpfs /tmp tmpfs rw 0 0\n")
        with mock.patch.object(usb_files, "DEFAULT_MOUNT_POINT", fake_udisk), \
             mock.patch.object(usb_files, "FALLBACK_MOUNT_POINTS", ()):
            self.assertIsNone(usb_files.detect_usb_mount(mounts_path=mounts_file, env={}))

        # 2. Mounted as vfat on /dev/sda1 -> detected!
        with open(mounts_file, "a", encoding="utf-8") as fh:
            fh.write("/dev/sda1 %s vfat rw,nosuid 0 0\n" % fake_udisk)
        with mock.patch.object(usb_files, "DEFAULT_MOUNT_POINT", fake_udisk), \
             mock.patch.object(usb_files, "FALLBACK_MOUNT_POINTS", ()):
            self.assertEqual(usb_files.detect_usb_mount(mounts_path=mounts_file, env={}), fake_udisk)

        # 3. Stacked mount: tmpfs mounted over /mnt/udisk is NOT treated as USB
        with open(mounts_file, "a", encoding="utf-8") as fh:
            fh.write("tmpfs %s tmpfs rw 0 0\n" % fake_udisk)
        with mock.patch.object(usb_files, "DEFAULT_MOUNT_POINT", fake_udisk), \
             mock.patch.object(usb_files, "FALLBACK_MOUNT_POINTS", ()):
            self.assertIsNone(usb_files.detect_usb_mount(mounts_path=mounts_file, env={}))

        # 4. ORIGINAL_ROOT chroot fallback: /userdata/rinkhals/root/mnt/udisk mounted as exfat
        orig_root = os.path.join(self.tmp.name, "orig_root")
        chroot_udisk = os.path.join(orig_root, "mnt", "udisk")
        os.makedirs(chroot_udisk, exist_ok=True)
        with open(mounts_file, "w", encoding="utf-8") as fh:
            fh.write("/dev/sda1 %s exfat rw 0 0\n" % chroot_udisk)
        with mock.patch.object(usb_files, "FALLBACK_MOUNT_POINTS", ()):
            found = usb_files.detect_usb_mount(mounts_path=mounts_file, env={"ORIGINAL_ROOT": orig_root})
            self.assertEqual(found, chroot_udisk)

    def test_list_usb_files_filters_hidden_system_and_symlinks(self):
        self._write_usb("benchy.gcode", b"G28\n", mtime=1763300200)
        self._write_usb("models/clip.GCO", b"G28\n", mtime=1763300100)
        self._write_usb("old.g", b"G28\n", mtime=1763300000)
        self._write_usb("notes.txt", b"ignore me")
        self._write_usb(".hidden.gcode", b"ignore macos ._")
        self._write_usb("aGVscF9zb3Nf/update.gcode", b"ignore swu dir")
        outside = os.path.join(self.tmp.name, "secret.gcode")
        with open(outside, "wb") as fh:
            fh.write(b"SECRET")
        link_path = os.path.join(self.usb_dir, "escape.gcode")
        os.symlink(outside, link_path)

        found = usb_files.list_usb_files(self.usb_dir)
        paths = [f["path"] for f in found]
        self.assertEqual(paths, ["benchy.gcode", "models/clip.GCO", "old.g"])
        # Path traversal and symlink resolution rejected
        self.assertIsNone(usb_files.resolve_usb_file(self.usb_dir, "../secret.gcode"))
        self.assertIsNone(usb_files.resolve_usb_file(self.usb_dir, "escape.gcode"))
        self.assertIsNone(usb_files.resolve_usb_file(self.usb_dir, "notes.txt"))
        self.assertIsNotNone(usb_files.resolve_usb_file(self.usb_dir, "models/clip.GCO"))

    def test_usb_unmounted_empty_copy_overwrite_and_direct_print(self):
        # 1. Unmounted USB shows clean prompt
        app_unmounted = App(
            Moonraker("127.0.0.1", self.httpd.server_address[1]),
            cache_dir=self.tmp.name,
            rinkhals_home=self.tmp.name,
            usb_root=os.path.join(self.tmp.name, "missing_udisk"),
        )
        app_unmounted.refresh()
        app_unmounted.open("files")
        self.assertTrue(app_unmounted.press("USB"))
        u_texts = [item.widget.text for item in app_unmounted.layout() if hasattr(item.widget, "text")]
        self.assertIn("USB bellek takılı değil", u_texts)

        # 2. Mounted but empty USB
        self.press("Yazdır")
        self.assertIn("Dosyalar", self.texts())
        self.press("USB")
        self.assertIn("USB dosyaları", self.texts())
        self.assertIn("USB'de G-code dosyası yok", self.texts())
        # Toggle USB back off -> returns to printer files
        self.press("USB")
        self.assertIn("Dosyalar", self.texts())
        self.assertIn("kutu_08.gcode", self.texts())
        self.press("USB")

        # 3. Populate USB with >128KB G-code (exercises multi-chunk streaming upload!)
        payload = b"; multi-chunk gcode\n" + (b"G1 X10 Y10 E0.1\n" * 10000)
        self.assertGreater(len(payload), 128 * 1024)
        self._write_usb("models/usb_benchy.gcode", payload, mtime=1763400000)
        self.press("", icon="refresh")
        self.assertIn("models/usb_benchy.gcode", self.texts())

        # 4. Open USB file -> Copy to printer storage
        self.press("models/usb_benchy.gcode")
        self.assertIn("usb_benchy.gcode", self.texts())
        self.assertIn("Yazıcıya kopyalanır", self.texts())
        self.press("Kopyala")
        self.assertIn("usb_benchy.gcode", self.printer.gcode_files)
        self.assertEqual(self.printer.gcode_files["usb_benchy.gcode"], payload)
        self.assertTrue(any(f["path"] == "usb_benchy.gcode" for f in self.app.state.files))
        self.assertIn("Yazıcıya kopyalandı: usb_benchy.gcode", self.app.message)
        self.assertIn("Yazıcıda zaten mevcut", self.texts())

        # 5. Copying again asks overwrite confirmation
        self.press("Kopyala")
        self.assertIsNotNone(self.app.modal)
        self.assertIn("usb_benchy.gcode yazıcıda zaten var. Üzerine yazılsın mı?", self.texts())
        self.press("Vazgeç")
        self.assertIsNone(self.app.modal)

        # 6. Direct print from USB: copies (after overwrite confirm) and starts print with G9111 + ACE tool map
        self.press("Yazdır")
        self.assertIsNotNone(self.app.modal)  # already exists -> overwrite confirm
        self.press("Üzerine yaz")
        self.assertEqual(self.printer.status["print_stats"]["state"], "printing")
        self.assertEqual(self.printer.status["print_stats"]["filename"], "usb_benchy.gcode")
        self.assertEqual(self.app.tab, "home")
        self.assertEqual(self.app.pages, [])

    def test_usb_direct_print_respects_locks_while_copy_allowed(self):
        self._write_usb("locked_test.gcode", b"G28\nG1 E5\n", mtime=1763400000)
        self.app.extrusion_lock = True
        self.app.open("files")
        self.press("USB")
        self.press("locked_test.gcode")

        # Direct print blocked by extrusion_lock (no upload, no print start)
        self.press("Yazdır")
        self.assertIn("Ekstrüzyon kilidi açık", self.app.message)
        self.assertEqual(self.printer.status["print_stats"]["state"], "standby")
        self.assertNotIn("locked_test.gcode", self.printer.gcode_files)

        # Copy-only IS allowed while extrusion_lock is on
        self.press("Kopyala")
        self.assertIn("locked_test.gcode", self.printer.gcode_files)
        self.assertEqual(self.printer.status["print_stats"]["state"], "standby")

    @unittest.skipUnless(render_pil.ui_font_available(), "needs AlibabaSans-Regular.ttf")
    def test_files_delete_and_usb_views_fit_in_both_languages(self):
        self._write_usb("usb_part.gcode", b"G28\n", mtime=1763400000)
        for lang in i18n.language_codes():
            self.app.set_language(lang, persist=False)
            self.app.file_source = "printer"
            self.app.pages = []
            self.app.select_tab("home")
            self.app.open("files")
            _assert_layout_fits(self, self.app, "%s:files_printer" % lang)

            # Printer file detail + Delete confirm modal
            self.app.open("file", "kutu_08.gcode")
            _assert_layout_fits(self, self.app, "%s:file_with_delete" % lang)
            self.assertTrue(self.app.press(i18n.tr("Sil", lang)))
            _assert_layout_fits(self, self.app, "%s:file_delete_confirm" % lang)
            self.app.close_modal()
            self.app.back()

            # USB mounted list + USB file detail
            self.app.file_source = "usb"
            self.app.refresh_usb_files()
            _assert_layout_fits(self, self.app, "%s:files_usb_populated" % lang)
            self.app.open("usb_file", "usb_part.gcode")
            _assert_layout_fits(self, self.app, "%s:usb_file_new" % lang)
            self.app.back()

            # USB unmounted view
            orig_mount = self.app.usb_mount
            self.app.usb_mount = None
            self.app.usb_files = []
            _assert_layout_fits(self, self.app, "%s:files_usb_unmounted" % lang)
            self.app.usb_mount = orig_mount

            # USB scanning view
            self.app.usb_scanning = True
            _assert_layout_fits(self, self.app, "%s:files_usb_scanning" % lang)
            self.app.usb_scanning = False

    def test_usb_first_open_shows_scanning_until_async_scan_completes(self):
        pending = []
        app = App(
            Moonraker("127.0.0.1", self.httpd.server_address[1]),
            run_async=lambda fn: pending.append(fn),
            cache_dir=self.tmp.name,
            rinkhals_home=self.tmp.name,
            usb_root=self.usb_dir,
        )
        app.refresh()
        self._write_usb("scan_part.gcode", b"G28\n")
        app.open("files")
        for fn in list(pending):
            fn()
        pending.clear()
        # Tap USB: scan is queued asynchronously, must show "Taranıyor…" instead of "USB bellek takılı değil"
        self.assertTrue(app.press("USB"))
        texts_scanning = [i.widget.text for i in app.layout() if hasattr(i.widget, "text")]
        self.assertIn("Taranıyor…", texts_scanning)
        self.assertNotIn("USB bellek takılı değil", texts_scanning)
        # Complete queued scan -> file appears, scanning clears
        for fn in list(pending):
            fn()
        texts_done = [i.widget.text for i in app.layout() if hasattr(i.widget, "text")]
        self.assertNotIn("Taranıyor…", texts_done)
        self.assertIn("scan_part.gcode", texts_done)

    def test_file_source_resets_to_printer_when_reopening_files_from_home(self):
        self._write_usb("stick_only.gcode", b"G28\n")
        self.app.open("files")
        self.press("USB")
        self.assertEqual(self.app.file_source, "usb")
        self.app.select_tab("home")
        self.press("Yazdır")
        self.assertEqual(self.app.file_source, "printer")
        texts = self.texts()
        self.assertIn("kutu_08.gcode", texts)
        self.assertNotIn("stick_only.gcode", texts)

    def test_usb_read_oserror_reports_usb_error_not_moonraker_unreachable(self):
        from unittest import mock

        src = self._write_usb("io_fail.gcode", b"G28\nG1 X10\n")
        client = Moonraker("127.0.0.1", self.httpd.server_address[1])

        class FailingReader:
            def __init__(self, real_fh):
                self._fh = real_fh

            def fileno(self):
                return self._fh.fileno()

            def read(self, n=-1):
                raise OSError("Input/output error")

            def close(self):
                self._fh.close()

        real_open = open

        def fake_open(path, mode="r", *args, **kwargs):
            fh = real_open(path, mode, *args, **kwargs)
            if path == src and "b" in mode:
                return FailingReader(fh)
            return fh

        with mock.patch("builtins.open", side_effect=fake_open):
            with self.assertRaises(MoonrakerError) as ctx:
                client.upload_gcode_file("io_fail.gcode", src)
        self.assertIn("USB dosyası okunamadı", str(ctx.exception))
        self.assertNotIn("Moonraker'a ulaşılamıyor", str(ctx.exception))

    def test_usb_direct_print_runs_low_filament_warning_after_upload(self):
        self._write_usb("heavy_part.gcode", b"G28\n")
        # The red PLA file goes to slot 3, which has very little filament left (5 g); FakePrinter metadata uses 14200 mm (~42 g)
        self.app.set_spool_amount("2", 5.0)
        self.app.open("files")
        self.press("USB")
        self.press("heavy_part.gcode")
        self.press("Yazdır")
        # File uploaded, print NOT started yet, low-filament warning confirmation modal shown
        self.assertIn("heavy_part.gcode", self.printer.gcode_files)
        self.assertEqual(self.printer.status["print_stats"]["state"], "standby")
        self.assertIsNotNone(self.app.modal)
        self.assertIn("kalan miktardan", self.app.modal.text)
        # Confirming starts the print
        self.press("Evet")
        self.assertEqual(self.printer.status["print_stats"]["state"], "printing")
        self.assertEqual(self.printer.status["print_stats"]["filename"], "heavy_part.gcode")

    def test_download_head_uses_range_and_caps_response_when_server_ignores_range(self):
        from http.server import BaseHTTPRequestHandler, HTTPServer
        import threading

        # 1. Server supporting Range (FakePrinter): returns 206 with exact prefix
        big_gcode = b"; header\n" + (b"; pad\n" * 40000) + b"T3\n"
        self.printer.gcode_files["big.gcode"] = big_gcode
        client = Moonraker("127.0.0.1", self.httpd.server_address[1])
        self.addCleanup(client.close)
        head = client.download_head("big.gcode", max_bytes=1024)
        self.assertEqual(len(head), 1024)
        self.assertEqual(head, big_gcode[:1024])

        # Empty file -> 416 handled cleanly as b""
        self.printer.gcode_files["empty.gcode"] = b""
        self.assertEqual(client.download_head("empty.gcode", max_bytes=1024), b"")

        # 2. Server that ignores Range and returns 200 OK with a 1 MiB body -> still capped at max_bytes
        seen_ranges = []

        class IgnoreRangeHandler(BaseHTTPRequestHandler):
            def do_GET(self):
                seen_ranges.append(self.headers.get("Range"))
                body = b"G28\nT1\n" + (b"G1 X0 Y0\n" * 120000)
                self.send_response(200)
                self.send_header("Content-Type", "text/plain")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                try:
                    self.wfile.write(body)
                except OSError:
                    pass

            def log_message(self, *args):
                pass

        srv = HTTPServer(("127.0.0.1", 0), IgnoreRangeHandler)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)

        c2 = Moonraker("127.0.0.1", srv.server_address[1])
        self.addCleanup(c2.close)
        # Hold c2._lock to prove download_head uses an isolated connection and does not deadlock
        with c2._lock:
            chunk = c2.download_head("huge.gcode", max_bytes=512)
        self.assertEqual(seen_ranges, ["bytes=0-511"])
        self.assertEqual(len(chunk), 512)
        self.assertTrue(chunk.startswith(b"G28\nT1\n"))

    def test_usb_direct_print_rechecks_locks_and_idle_after_upload(self):
        # 1. Heating lock enabled mid-upload -> file copied, print NOT started, no G9111/ACE/print_start sent
        self._write_usb("mid_lock.gcode", b"G28\nT1\n")
        orig_upload = self.app.client.upload_gcode_file
        sent_gcodes = []
        orig_gcode = self.app.client.gcode

        def spy_gcode(script, *a, **k):
            sent_gcodes.append(script)
            return orig_gcode(script, *a, **k)

        def upload_then_lock(dest, src):
            res = orig_upload(dest, src)
            self.app.heating_lock = True
            return res

        with mock.patch.object(self.app.client, "upload_gcode_file", side_effect=upload_then_lock), \
             mock.patch.object(self.app.client, "gcode", side_effect=spy_gcode):
            self.assertTrue(self.app.copy_usb_file("mid_lock.gcode", start_print=True))
        self.assertIn("mid_lock.gcode", self.printer.gcode_files)
        self.assertEqual(self.printer.status["print_stats"]["state"], "standby")
        self.assertEqual(sent_gcodes, [])
        self.assertIn("baskı başlatılamadı", self.app.message)
        self.app.heating_lock = False

        # 2. Another client starts a print mid-upload -> file copied, running print NOT disturbed
        self._write_usb("mid_busy.gcode", b"G28\nT0\n")

        def upload_then_busy(dest, src):
            res = orig_upload(dest, src)
            self.printer.status["print_stats"].update(state="printing", filename="other.gcode")
            return res

        with mock.patch.object(self.app.client, "upload_gcode_file", side_effect=upload_then_busy), \
             mock.patch.object(self.app.client, "gcode", side_effect=spy_gcode):
            self.assertTrue(self.app.copy_usb_file("mid_busy.gcode", start_print=True))
        self.assertIn("mid_busy.gcode", self.printer.gcode_files)
        self.assertEqual(self.printer.status["print_stats"]["filename"], "other.gcode")
        self.assertEqual(sent_gcodes, [])
        self.assertIn("baskı başlatılamadı", self.app.message)

    def test_usb_direct_print_sends_startup_tool_and_overwrite_clears_overrides(self):
        # Overwriting an existing file must clear stale print_tool_overrides for that file
        self._write_usb("kutu_08.gcode", b"; comment\nG28\nT2\n")
        self.app.set_print_tool_override("kutu_08.gcode", 0, 1)
        self.assertEqual(self.app.print_tool_overrides, {0: 1})
        self.assertTrue(self.app.copy_usb_file("kutu_08.gcode", start_print=False))
        self.assertEqual(self.app.print_tool_overrides, {})
        self.assertIsNone(self.app.print_tool_overrides_path)

        # Direct USB print must run _send_startup_tool (setting G9111 initial_tool via download_head)
        self._write_usb("direct_t2.gcode", b"; T3 ignored\nG28\nT2\nT0\n")
        sent_gcodes = []
        orig_gcode = self.app.client.gcode
        orig_query = self.app.client.query

        def spy_query(objects):
            res = orig_query(objects)
            if "gcode_macro G9111" in objects:
                res["gcode_macro G9111"] = {"bed_mesh": 1, "home_z": 1, "initial_tool": -1}
            return res

        def spy_gcode(script, *a, **k):
            sent_gcodes.append(script)
            return orig_gcode(script, *a, **k)

        with mock.patch.object(self.app.client, "query", side_effect=spy_query), \
             mock.patch.object(self.app.client, "gcode", side_effect=spy_gcode):
            self.assertTrue(self.app.copy_usb_file("direct_t2.gcode", start_print=True))
        self.assertIn("SET_GCODE_VARIABLE MACRO=G9111 VARIABLE=initial_tool VALUE=2", sent_gcodes)
        self.assertEqual(self.printer.status["print_stats"]["state"], "printing")
        self.assertEqual(self.printer.status["print_stats"]["filename"], "direct_t2.gcode")

    def test_files_paging_label_fits_ten_plus_pages(self):
        # Create 60 files -> 10 pages (FILES_PER_PAGE = 6), navigate to page 10 ("10 / 10")
        self.printer.files = [
            {"path": "part_%02d.gcode" % i, "modified": 1763000000 + i, "size": 1000}
            for i in range(60)
        ]
        self.app.refresh()
        self.app.open("files")
        self.app.file_page = 9
        placed = self.app.layout()
        page_items = [i for i in placed if isinstance(i.widget, Label) and i.widget.text == "10 / 10"]
        self.assertEqual(len(page_items), 1)
        item = page_items[0]
        from kobra_screen.widgets import FONT_SIZES, text_width as widget_text_width
        txt_w = widget_text_width(item.widget.text, FONT_SIZES[item.widget.size])
        self.assertLessEqual(txt_w + 4, item.w, "10 / 10 clipped: text=%s box=%s" % (txt_w, item.w))
        _assert_layout_fits(self, self.app, "files_10_pages")


if __name__ == "__main__":
    unittest.main()
