"""The simplified, Bambu-style interface: four sections, grouped Settings, quiet emergency stop, three themes.

These tests lock the *information architecture* (where every feature lives) rather than pixel positions: a feature
that moves must move here too, and nothing may disappear.
"""

import tempfile
import unittest

from fake_moonraker import FakePrinter, FakeWifiManager, serve
from kobra_screen import i18n, render_pil, screens, theme
from kobra_screen.app import App
from kobra_screen.moonraker import Moonraker
from kobra_screen.widgets import HEIGHT, TABS_H, WIDTH, Button, Panel, estop_colors
from test_t1_features import _assert_layout_fits

MAIN_TABS = ("home", "control", "filament", "settings")


def _luminance(rgb):
    def channel(value):
        value /= 255.0
        return value / 12.92 if value <= 0.03928 else ((value + 0.055) / 1.055) ** 2.4

    r, g, b = rgb
    return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)


def contrast(a, b):
    la, lb = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


class UiCase(unittest.TestCase):
    def setUp(self):
        self.addCleanup(lambda: theme.apply_theme(theme.DEFAULT_THEME))
        self.printer = FakePrinter()
        self.httpd = serve(self.printer, simulate=False)
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.app = self.make_app()

    def make_app(self, **kwargs):
        kwargs.setdefault("lang", "tr")
        app = App(Moonraker("127.0.0.1", self.httpd.server_address[1]), cache_dir=self.tmp.name,
                  wifi=FakeWifiManager(), rinkhals_home=self.tmp.name, **kwargs)
        app.refresh()
        return app

    def buttons(self, app=None):
        return {i.widget.text: i.widget for i in (app or self.app).layout()
                if isinstance(i.widget, Button) and i.widget.text}

    def texts(self, app=None):
        return [i.widget.text for i in (app or self.app).layout() if hasattr(i.widget, "text")]

    def press(self, *labels):
        for label in labels:
            self.assertTrue(self.app.press(label), "no enabled button %r in %r" % (label, self.texts()))
        self.app.refresh()


class SectionTests(UiCase):
    def test_exactly_four_main_sections_in_the_tab_bar(self):
        self.assertEqual([tab for _, tab, _ in App.TABS], list(MAIN_TABS))
        self.assertEqual(sorted(screens.TABS), sorted(MAIN_TABS))
        bar = [i for i in self.app.layout() if isinstance(i.widget, Button) and i.widget.kind in ("tab", "tab_active")]
        self.assertEqual(len(bar), 4)
        for item in bar:
            self.assertGreaterEqual(item.w, 64)
            self.assertGreaterEqual(item.h, 44)
        # the old fifth section is gone for good
        self.assertNotIn("tools", screens.TABS)
        self.assertNotIn("Araçlar", [name for name, _, _ in App.TABS])

    def test_every_section_fits_and_has_no_tiny_text_buttons(self):
        for tab in MAIN_TABS:
            self.app.select_tab(tab)
            _assert_layout_fits(self, self.app, tab)
            for item in self.app.layout():
                widget = item.widget
                if isinstance(widget, Button) and item.y < HEIGHT - TABS_H and widget.kind != "estop":
                    # segmented controls are 40 px buttons inside a 44 px pill; everything else is at least 44
                    floor = 40 if widget.kind in ("segment", "segment_off") else 44
                    self.assertGreaterEqual(item.h, floor, "%s: %r is %d px high" % (tab, widget.text, item.h))
                    self.assertGreaterEqual(item.w, 44, "%s: %r is %d px wide" % (tab, widget.text, item.w))

    def test_home_idle_is_status_temperatures_filament_and_one_big_print_button(self):
        texts = self.texts()
        for expected in ("Hazır", "Nozul", "Tabla", "ACE Pro", "Yazdır"):
            self.assertIn(expected, texts)
        primary = [i for i in self.app.layout() if isinstance(i.widget, Button) and i.widget.kind == "primary"]
        self.assertEqual([i.widget.text for i in primary], ["Yazdır"])
        self.assertGreaterEqual(primary[0].h, 50)
        # four filament circles (one per ACE slot), each opens its slot
        circles = [i for i in self.app.layout() if isinstance(i.widget, Button) and i.widget.vertical
                   and i.widget.kind not in ("tab", "tab_active")]
        self.assertEqual(len(circles), 4)
        # the old crowd of shortcuts is gone from the home screen
        for gone in ("Tabla seviyeleme", "Ön ısıtma", "Baskı ayarı", "Nesneler"):
            self.assertNotIn(gone, texts)

    def test_home_printing_is_preview_progress_and_three_actions(self):
        self.press("Yazdır", "kutu_08.gcode", "Yazdır")
        for _ in range(5):
            self.printer.tick()
        self.app.refresh()
        buttons = self.buttons()
        for label in ("Duraklat", "Durdur", "Baskı ayarı"):
            self.assertIn(label, buttons)
            self.assertIsNotNone(buttons[label].action)
        self.assertNotIn("Yazdır", buttons)
        self.assertTrue(any("%" in t for t in self.texts()))
        _assert_layout_fits(self, self.app, "printing")
        # speed, fan, Z fine tune and the objects list are one tap away
        self.press("Baskı ayarı")
        for expected in ("Baskı hızı", "Parça fanı", "Z ince ayar", "Nesneler"):
            self.assertIn(expected, self.texts())

    def test_control_has_heat_motion_and_the_rest_with_lights_first(self):
        self.press("Kontrol")
        self.assertEqual([t for t in ("Isı", "Hareket", "Diğer") if t in self.buttons()], ["Isı", "Hareket", "Diğer"])
        for expected in ("Nozul", "Tabla", "Hepsini kapat", "PLA", "PETG", "ABS", "ASA", "TPU"):
            self.assertIn(expected, self.texts())
        self.press("Hareket")
        self.assertIn("XY sıfırla", self.buttons())
        self.press("Diğer")
        order = [i.widget.text for i in sorted(self.app.layout(), key=lambda i: (i.y, i.x))
                 if hasattr(i.widget, "text") and i.widget.text in ("Işık", "Parça fanı", "Ekstruder")]
        self.assertEqual(order, ["Işık", "Parça fanı", "Ekstruder"])
        for expected in ("Nozul", "Logo", "Ekstrüde", "Geri çek"):
            self.assertIn(expected, self.texts())

    def test_filament_has_slots_external_spool_and_drying_in_one_place(self):
        self.press("Filament")
        texts = self.texts()
        for expected in ("Yuvalar", "Kurutma", "Harici makara", "Elle yükle", "Elle çıkar", "ACE Pro ayarları"):
            self.assertIn(expected, texts)
        self.press("Kurutma")
        for name, _, _ in screens.DRY_PRESETS:
            self.assertIn(name, self.texts())
        self.assertIn("Özel", self.texts())
        self.assertIn("Durdur", self.texts())

    def test_external_spool_is_reachable_without_ace_too(self):
        del self.printer.status["ace_instance_0"]
        self.app.refresh()
        self.press("Filament")
        self.assertIn("Harici makara", self.buttons())
        self.press("Harici makara")
        self.assertEqual(self.app.pages[-1], ("spool", "external"))


class SettingsTests(UiCase):
    def test_settings_is_a_short_grouped_list(self):
        self.press("Ayarlar")
        rows = [i for i in self.app.layout() if isinstance(i.widget, Button) and i.widget.kind in ("card", "active")
                and i.y < HEIGHT - TABS_H]
        self.assertEqual([i.widget.text for i in rows],
                         ["Yazıcı", "Kalibrasyon", "Wi-Fi", "Ekran", "Bakım ve geçmiş", "Gelişmiş", "Sistem"])
        for item in rows:
            self.assertGreaterEqual(item.h, 44)
            self.assertEqual(item.widget.right_icon, "next")

    # where each feature of the old Araçlar / Ayar / Sistem screens lives now
    LOCATIONS = (
        (("Ayarlar", "Yazıcı"), ("Otomatik Z-offset", "Isıtma kilidi", "Ekstrüzyon kilidi", "Isıtmadan önce sor")),
        (("Ayarlar", "Kalibrasyon"), ("Yazıcı kalibrasyonu", "Tabla seviyele", "Z-offset ölç", "PID ayarı",
                                      "Titreşim ayarı", "Tabla haritası")),
        (("Ayarlar", "Ekran"), ("Parlaklık ve uyku", "Tema", "Dil / Language", "Ses", "Ekranı kalibre et")),
        (("Ayarlar", "Bakım ve geçmiş"), ("Baskı geçmişi", "Olay geçmişi", "Bakım", "Cold pull", "Nozul temizle")),
        (("Ayarlar", "Gelişmiş"), ("Sınırlar", "Sistem izleme")),
        (("Ayarlar", "Sistem"), ("Güncelleme", "Klipper'ı yeniden başlat", "Yazıcıyı yeniden başlat", "Stok moda dön",
                                 "Acil durdurma")),
        (("Filament",), ("Elle yükle", "Elle çıkar", "Harici makara", "ACE Pro ayarları")),
    )

    def test_every_feature_has_a_place(self):
        for path, expected in self.LOCATIONS:
            self.press(*path)
            _assert_layout_fits(self, self.app, "/".join(path))
            for label in expected:
                self.assertIn(label, self.buttons(), "%s is missing under %s" % (label, "/".join(path)))
            self.assertIsNone(self.app.modal)

    def test_old_tools_entries_open_their_pages(self):
        for path, page in (
            (("Ayarlar", "Bakım ve geçmiş", "Baskı geçmişi"), "history"),
            (("Ayarlar", "Bakım ve geçmiş", "Olay geçmişi"), "events"),
            (("Ayarlar", "Bakım ve geçmiş", "Bakım"), "maintenance"),
            (("Ayarlar", "Kalibrasyon", "Tabla haritası"), "bed_mesh"),
            (("Ayarlar", "Gelişmiş", "Sistem izleme"), "sysinfo"),
            (("Ayarlar", "Gelişmiş", "Sınırlar"), "limits"),
            (("Ayarlar", "Sistem", "Güncelleme"), "updates"),
            (("Ayarlar", "Wi-Fi"), "wifi"),
            (("Ayarlar", "Ekran", "Tema"), "theme"),
            (("Ayarlar", "Ekran", "Dil / Language"), "language"),
            (("Ayarlar", "Ekran", "Ses"), "sound"),
            (("Ayarlar", "Ekran", "Parlaklık ve uyku"), "display"),
            (("Ayarlar", "Kalibrasyon", "Yazıcı kalibrasyonu"), "calibration"),
        ):
            self.press(*path)
            self.assertEqual(self.app.pages[-1][0], page, path)
            self.assertIn(page, screens.PAGES)

    def test_manual_wizards_still_start_from_their_new_home(self):
        self.app.active_spool_key = lambda: "external"      # "Elle çıkar" is for filament without the ACE
        for path, key in ((("Ayarlar", "Kalibrasyon", "Tabla seviyele"), "level"),
                          (("Ayarlar", "Kalibrasyon", "Z-offset ölç"), "zoffset"),
                          (("Ayarlar", "Kalibrasyon", "PID ayarı"), "pid"),
                          (("Ayarlar", "Kalibrasyon", "Titreşim ayarı"), "shaper"),
                          (("Ayarlar", "Bakım ve geçmiş", "Cold pull"), "cold_pull"),
                          (("Ayarlar", "Bakım ve geçmiş", "Nozul temizle"), "clean"),
                          (("Filament", "Elle yükle"), "load"),
                          (("Filament", "Elle çıkar"), "unload")):
            self.press(*path)
            self.assertEqual(self.app.wizard.wizard.key, key)
            self.app.end_wizard(cancelled=True)
            self.printer.gcodes.clear()

    def test_group_pages_have_no_duplicates_of_each_other(self):
        seen = {}
        for path, expected in self.LOCATIONS[:6]:
            for label in expected:
                self.assertNotIn(label, seen, "%s appears under %s and %s" % (label, seen.get(label), path))
                seen[label] = path

    def test_limits_are_categories_not_a_pager(self):
        self.press("Ayarlar", "Gelişmiş", "Sınırlar")
        self.assertEqual(self.app.pages[-1], ("limits", None))
        labels = self.buttons()
        for title in ("Sıcaklık", "Hareket", "Nozul ısı denetimi", "Tabla ısı denetimi", "ACE Isı ve Besleme",
                      "ACE Algılama"):
            self.assertIn(title, labels)
        self.assertFalse([t for t in self.texts() if " / " in t and t.replace(" / ", "").isdigit()])  # no "1 / 6"


class EmergencyStopTests(UiCase):
    def estop(self, app=None):
        return next(i for i in (app or self.app).layout()
                    if isinstance(i.widget, Button) and i.widget.kind == "estop")

    def test_quiet_at_rest_red_while_something_runs(self):
        self.assertFalse(self.estop().widget.ring)
        self.assertEqual(estop_colors(self.estop().widget)[0], "surface2")
        self.printer.status["extruder"]["target"] = 210.0
        self.app.refresh()
        self.assertTrue(self.estop().widget.ring)
        self.assertEqual(estop_colors(self.estop().widget)[0], "danger")
        self.printer.status["extruder"]["target"] = 0.0
        self.printer.status["print_stats"]["state"] = "printing"
        self.app.refresh()
        self.assertTrue(self.estop().widget.ring)

    def test_red_while_the_ace_dryer_heats(self):
        self.assertFalse(self.estop().widget.ring)
        self.printer.status["ace_instance_0"]["dryer_status"] = {
            "status": "drying", "target_temp": 55, "duration": 240, "remain_time": 12000}
        self.app.refresh()
        self.assertTrue(self.estop().widget.ring)
        self.printer.status["ace_instance_0"]["dryer_status"] = {
            "status": "stop", "target_temp": 0, "duration": 0, "remain_time": 0}
        self.app.refresh()
        self.assertFalse(self.estop().widget.ring)
        self.printer.status["ace_instance_0"]["dryer_status"] = None  # driver reports nothing: no crash, no alarm
        self.app.refresh()
        self.assertFalse(self.estop().widget.ring)

    def test_reachable_everywhere_with_a_big_target_and_from_the_system_menu(self):
        for tab in MAIN_TABS:
            self.app.select_tab(tab)
            item = self.estop()
            self.assertGreaterEqual(item.w, 44)
            self.assertGreaterEqual(item.h, 44)
        self.press("Ayarlar", "Sistem", "Acil durdurma")
        self.assertTrue(self.app.modal.is_estop)
        self.assertEqual(self.printer.klippy, "ready")  # only asks


class ThemeTests(UiCase):
    PAIRS = (  # foreground, background, minimum contrast ratio
        ("text", "bg", 4.5), ("text", "card", 4.5), ("muted", "bg", 4.5), ("muted", "card", 4.5),
        ("tertiary", "bg", 3.0), ("tertiary", "card", 3.0), ("on_accent", "primary", 4.0),
        ("active_text", "active", 4.5), ("danger_text", "danger_bg", 4.5), ("warn", "card", 3.0),
        ("ok", "card", 3.0), ("accent", "bg", 3.0), ("on_danger", "danger", 3.0), ("text", "button", 4.5),
        ("text", "surface2", 4.5), ("icon_normal", "button", 3.0), ("icon_card", "card", 3.0),
        ("icon_tab", "nav_bg", 3.0), ("icon_ghost", "bg", 3.0),
    )

    def test_three_themes_in_the_documented_order(self):
        self.assertEqual(theme.theme_codes(), ["clean_dark", "light", "classic"])
        self.assertEqual([name for _, name, _ in theme.available_themes()], ["Koyu tema", "Açık tema", "Klasik tema"])
        self.assertEqual(theme.THEMES["classic"]["desc"], "Önceki sürümün görünümü")
        self.assertEqual(theme.THEMES["classic"]["colors"]["bg"], (11, 13, 12))  # the old palette, untouched
        self.assertEqual(theme.DEFAULT_THEME, "clean_dark")

    def test_themes_only_swap_colours_and_style_numbers(self):
        keys = set(theme.THEMES["clean_dark"]["colors"])
        style_keys = set(theme.THEMES["clean_dark"]["style"])
        for code in theme.theme_codes():
            self.assertEqual(set(theme.THEMES[code]["colors"]), keys, code)
            self.assertEqual(set(theme.THEMES[code]["style"]), style_keys, code)

    def test_every_theme_is_readable(self):
        for code in theme.theme_codes():
            colors = theme.THEMES[code]["colors"]
            for fg, bg, minimum in self.PAIRS:
                self.assertGreaterEqual(contrast(colors[fg], colors[bg]), minimum, "%s: %s on %s" % (code, fg, bg))

    def test_light_theme_is_light_and_the_default_stays_dark(self):
        light, dark = theme.THEMES["light"]["colors"], theme.THEMES["clean_dark"]["colors"]
        self.assertGreater(_luminance(light["bg"]), 0.5)
        self.assertGreater(_luminance(light["card"]), _luminance(light["bg"]) - 0.001)
        self.assertLess(_luminance(dark["bg"]), 0.05)

    def test_same_layout_in_every_theme(self):
        layouts = {}
        for code in theme.theme_codes():
            app = self.make_app(theme_name=code)
            shapes = []
            for tab in MAIN_TABS:
                app.select_tab(tab)
                shapes.append([(i.x, i.y, i.w, i.h, type(i.widget).__name__) for i in app.layout()])
            layouts[code] = shapes
        self.assertEqual(layouts["clean_dark"], layouts["light"])
        self.assertEqual(layouts["clean_dark"], layouts["classic"])

    @unittest.skipUnless(render_pil.ui_font_available(), "needs AlibabaSans-Regular.ttf")
    def test_main_screens_fit_in_every_theme_and_language(self):
        for code in theme.theme_codes():
            for lang in i18n.language_codes():
                app = self.make_app(theme_name=code, lang=lang)
                for tab in MAIN_TABS:
                    app.select_tab(tab)
                    _assert_layout_fits(self, app, "%s/%s/%s" % (code, lang, tab))
                    self.assertEqual(render_pil.render(app.layout()).size, (WIDTH, HEIGHT))

    def test_theme_page_shows_each_theme_in_its_own_colours(self):
        self.press("Ayarlar", "Ekran", "Tema")
        tiles = [i for i in self.app.layout() if isinstance(i.widget, Panel) and isinstance(i.widget.color, tuple)]
        self.assertEqual([i.widget.color for i in tiles],
                         [theme.THEMES[c]["colors"]["bg"] for c in theme.theme_codes()])
        self.assertEqual(len({i.widget.border for i in tiles}), 3)
        _assert_layout_fits(self, self.app, "theme page")

    def test_choosing_the_light_theme_from_settings(self):
        self.press("Ayarlar", "Ekran", "Tema", "Açık tema")
        self.assertEqual(self.app.theme_name, "light")
        self.assertEqual(theme.current_theme(), "light")
        self.assertEqual(render_pil.render(self.app.layout()).getpixel((2, 2)), theme.THEMES["light"]["colors"]["bg"])


class ScreenCostTests(UiCase):
    def test_main_screens_stay_small(self):
        """The screen CPU is weak: a section is a few dozen widgets, not hundreds."""
        for tab in MAIN_TABS:
            self.app.select_tab(tab)
            self.assertLess(len(self.app.layout()), 60, tab)
            panels = [i for i in self.app.layout() if isinstance(i.widget, Panel)]
            self.assertLess(len(panels), 20, tab)


if __name__ == "__main__":
    unittest.main()
