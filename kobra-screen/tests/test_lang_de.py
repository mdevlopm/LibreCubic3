"""German (lang_de.py): every English key is translated with the same placeholders, the UI font has the glyphs."""

import ast
import os
import re
import struct
import tempfile
import unittest

from fake_moonraker import FakePrinter, FakeWifiManager, serve
from kobra_screen import font_metrics, i18n, lang_de, lang_en
from kobra_screen.app import App
from kobra_screen.moonraker import Moonraker
import test_i18n

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FONT = os.path.join(ROOT, "fonts", "AlibabaSans-Regular.ttf")
PLACEHOLDER = re.compile(r"%(?:\.\d+)?[sdfi]|%0\d[sd]|%%|\{[^{}]*\}")
UMLAUTS = "äöüßÄÖÜ"


def font_codepoints(path):
    """Every code point the TTF's cmap maps to a glyph (formats 4 and 12; no font library needed)."""
    with open(path, "rb") as handle:
        data = handle.read()
    count = struct.unpack(">H", data[4:6])[0]
    tables = {}
    for i in range(count):
        tag, _, offset, length = struct.unpack(">4sIII", data[12 + 16 * i:28 + 16 * i])
        tables[tag.decode()] = (offset, length)
    base = tables["cmap"][0]
    n_sub = struct.unpack(">H", data[base + 2:base + 4])[0]
    points = set()
    for i in range(n_sub):
        _, _, sub_off = struct.unpack(">HHI", data[base + 4 + 8 * i:base + 12 + 8 * i])
        sub = base + sub_off
        fmt = struct.unpack(">H", data[sub:sub + 2])[0]
        if fmt == 4:
            segx2 = struct.unpack(">H", data[sub + 6:sub + 8])[0]
            segs = segx2 // 2
            ends = struct.unpack(">%dH" % segs, data[sub + 14:sub + 14 + segx2])
            starts = struct.unpack(">%dH" % segs, data[sub + 16 + segx2:sub + 16 + 2 * segx2])
            deltas = struct.unpack(">%dh" % segs, data[sub + 16 + 2 * segx2:sub + 16 + 3 * segx2])
            range_off_at = sub + 16 + 3 * segx2
            offsets = struct.unpack(">%dH" % segs, data[range_off_at:range_off_at + segx2])
            for s in range(segs):
                for code in range(starts[s], ends[s] + 1):
                    if code == 0xFFFF:
                        continue
                    if offsets[s] == 0:
                        glyph = (code + deltas[s]) & 0xFFFF
                    else:
                        pos = range_off_at + 2 * s + offsets[s] + 2 * (code - starts[s])
                        glyph = struct.unpack(">H", data[pos:pos + 2])[0]
                        if glyph:
                            glyph = (glyph + deltas[s]) & 0xFFFF
                    if glyph:
                        points.add(code)
        elif fmt == 12:
            groups = struct.unpack(">I", data[sub + 12:sub + 16])[0]
            for g in range(groups):
                start, end, glyph = struct.unpack(">III", data[sub + 16 + 12 * g:sub + 28 + 12 * g])
                if glyph:
                    points.update(range(start, end + 1))
    return points


def all_german_text():
    text = "".join(lang_de.STRINGS.values()) + "".join(repl for _, repl in lang_de.ERROR_PATTERNS)
    return text


class GermanCatalogTests(unittest.TestCase):
    def test_german_is_discovered_and_named(self):
        i18n.reload_languages()
        self.assertIn("de", i18n.language_codes())
        self.assertEqual(i18n.language_name("de"), "Deutsch")
        self.assertEqual(i18n.available_languages()[-1], ("de", "Deutsch"))
        self.assertEqual(i18n.normalize_lang("DE"), "de")

    def test_every_english_key_is_translated(self):
        missing = [k for k in lang_en.STRINGS if not isinstance(lang_de.STRINGS.get(k), str) or not lang_de.STRINGS[k]]
        self.assertEqual(missing, [], "lang_de lacks %d keys: %r" % (len(missing), missing[:10]))
        extra = [k for k in lang_de.STRINGS if k not in lang_en.STRINGS]
        self.assertEqual(extra, [], "lang_de has keys lang_en does not: %r" % (extra[:10],))
        self.assertEqual(i18n.missing_keys("de", lang_en.STRINGS), [])

    def test_every_key_used_by_the_code_is_translated(self):
        missing = i18n.missing_keys("de", test_i18n._collect_static_tr_keys())
        self.assertEqual(missing, [], "Missing German translations: %r" % (missing,))

    def test_placeholders_match_the_turkish_source(self):
        for key, value in lang_de.STRINGS.items():
            self.assertEqual(sorted(PLACEHOLDER.findall(key)), sorted(PLACEHOLDER.findall(value)),
                             "placeholders differ: %r -> %r" % (key, value))

    def test_german_values_actually_differ_from_the_turkish_keys(self):
        """A copy-pasted source text would pass every other check, so allow only international terms to stay."""
        same = sorted(k for k, v in lang_de.STRINGS.items() if k == v and re.search(r"[a-zçğıöşüÇĞİÖŞÜ]{4,}", k))
        allowed = {"Dil / Language", "ace-driver", "Klipper", "Normal", "Sport", "Wi-Fi", "Model", "G-code", "ABS/ASA",
                   "PA/PC", "ACE Pro", "PETG", "Hotend", "USB port", "Silikon", "T%d · Feed assist: %s",
                   "Filament"}
        self.assertEqual([k for k in same if k not in allowed], [])

    def test_no_duplicate_keys_in_the_source_file(self):
        path = os.path.join(ROOT, "kobra_screen", "lang_de.py")
        with open(path, encoding="utf-8") as handle:
            tree = ast.parse(handle.read())
        for node in tree.body:
            if isinstance(node, ast.Assign) and any(getattr(t, "id", "") == "STRINGS" for t in node.targets):
                keys = [k.value for k in node.value.keys if isinstance(k, ast.Constant)]
                self.assertEqual(sorted({k for k in keys if keys.count(k) > 1}), [])

    def test_error_patterns_translate_runtime_errors(self):
        self.assertEqual(i18n.tr_error("Moonraker'a ulaşılamıyor: timed out", "de"),
                         "Moonraker nicht erreichbar: timed out")
        self.assertEqual(i18n.tr_error("Ayar kaydedilemedi: disk dolu", "de"), "Einstellung nicht gespeichert: disk dolu")
        self.assertEqual(i18n.tr_error("Klipper: shutdown", "de"), "Klipper: shutdown")
        self.assertEqual(i18n.tr_error("Isıtma kilidi açıldı", "de"), "Heizsperre aktiviert")
        for pattern, _ in lang_de.ERROR_PATTERNS:
            re.compile(pattern)
        self.assertEqual(len(lang_de.ERROR_PATTERNS), len(lang_en.ERROR_PATTERNS))

    def test_german_has_the_typical_words(self):
        s = lang_de.STRINGS
        self.assertEqual(s["Nozul"], "Düse")
        self.assertEqual(s["Tabla"], "Bett")
        self.assertEqual(s["Z-offset"], "Z-Versatz")
        self.assertEqual(s["Yazıcı kalibrasyonu"], "Druckerkalibrierung")
        self.assertIn("Filament", s["Filament yükle"])
        self.assertEqual(s["Tabla ağı"], "Bett-Mesh")

    def test_text_for_the_tab_bar_is_short(self):
        from kobra_screen.widgets import text_width
        for name, _, _ in App.TABS:
            self.assertLessEqual(text_width(lang_de.STRINGS[name], 11) * 1.15, 272 / len(App.TABS) - 4, name)


class FontGlyphTests(unittest.TestCase):
    @unittest.skipUnless(os.path.exists(FONT), "fonts/AlibabaSans-Regular.ttf missing")
    def test_ui_font_has_every_character_the_german_texts_use(self):
        points = font_codepoints(FONT)
        for ch in UMLAUTS + "„“–·…°":
            self.assertIn(ord(ch), points, "UI font has no glyph for %r" % ch)
        used = {ch for ch in all_german_text() if ch not in "\n" and ord(ch) >= 0x20}
        self.assertEqual(sorted(ch for ch in used if ord(ch) not in points), [])

    def test_layout_metrics_have_the_german_characters(self):
        """text_width() falls back to a default advance for unknown glyphs; every German one must be measured."""
        for ch in UMLAUTS:
            self.assertIn(ch, font_metrics.ADVANCES, ch)
        used = {ch for ch in all_german_text() if ch not in "\n" and ord(ch) >= 0x20}
        self.assertEqual(sorted(ch for ch in used if ch not in font_metrics.ADVANCES), [])
        self.assertGreater(font_metrics.ADVANCES["ß"], 400)

    @unittest.skipUnless(os.path.exists(FONT), "fonts/AlibabaSans-Regular.ttf missing")
    def test_renderer_draws_umlauts_not_boxes(self):
        from PIL import Image, ImageDraw, ImageFont
        font = ImageFont.truetype(FONT, 64)
        notdef = Image.new("L", (80, 80), 0)
        ImageDraw.Draw(notdef).text((4, 4), "￿", font=font, fill=255)
        for ch in UMLAUTS:
            img = Image.new("L", (80, 80), 0)
            ImageDraw.Draw(img).text((4, 4), ch, font=font, fill=255)
            self.assertIsNotNone(img.getbbox(), ch)
            self.assertNotEqual(img.tobytes(), notdef.tobytes(), "%r is drawn as the missing-glyph box" % ch)


class GermanUiTests(unittest.TestCase):
    def setUp(self):
        from unittest import mock
        # choosing a language writes KOBRA_LANGUAGE into os.environ: keep that away from the other tests
        patch = mock.patch.dict(os.environ, os.environ.copy(), clear=True)
        patch.start()
        self.addCleanup(patch.stop)
        self.printer = FakePrinter()
        self.httpd = serve(self.printer, simulate=False)
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.app = App(Moonraker("127.0.0.1", self.httpd.server_address[1]), cache_dir=self.tmp.name,
                       wifi=FakeWifiManager(), rinkhals_home=self.tmp.name, lang="tr")
        self.app.refresh()

    def test_deutsch_is_in_the_language_list_and_switches_the_whole_ui(self):
        app = self.app
        app.select_tab("settings")
        self.assertTrue(app.press("Ekran"))
        self.assertTrue(app.press("Dil / Language"))
        self.assertTrue(app.press("Deutsch"))
        self.assertEqual(app.lang, "de")
        self.assertEqual(i18n.load_language(rinkhals_home=self.tmp.name), "de")
        app.back()
        labels = [item.widget.text for item in app.layout() if hasattr(item.widget, "text")]
        for expected in ("Touch kalibrieren", "Setup", "Start"):
            self.assertIn(expected, labels)
        self.assertTrue(app.press("Setup"))
        self.assertTrue(app.press("Kalibrierung"))
        labels = [item.widget.text for item in app.layout() if hasattr(item.widget, "text")]
        self.assertIn("Druckerkalibrierung", labels)
        self.assertTrue(app.press("Druckerkalibrierung"))
        labels = [item.widget.text for item in app.layout() if hasattr(item.widget, "text")]
        self.assertIn("Alle starten", labels)
        self.assertIn("Düsen-PID", labels)

    def test_home_screen_is_german(self):
        self.app.lang = "de"
        self.app.select_tab("home")
        labels = [item.widget.text for item in self.app.layout() if hasattr(item.widget, "text")]
        self.assertIn("Drucken", labels)
        self.assertIn("Düse", labels)
        self.assertIn("Bett", labels)

    def test_walk_of_every_view_fits_in_german(self):
        """Home to limits, every wizard step, dialogs and error states: the strict layout check of test_i18n."""
        suite = unittest.TestSuite()
        suite.addTest(test_i18n.I18nTests("test_every_view_and_wizard_step_fits_in_both_languages"))
        result = unittest.TestResult()
        suite.run(result)
        self.assertEqual(result.failures + result.errors, [], [str(f[1])[-400:] for f in result.failures + result.errors])


if __name__ == "__main__":
    unittest.main()
