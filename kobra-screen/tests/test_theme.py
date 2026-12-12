"""Theme system unit tests: clean_dark & classic palettes, icons, persistence, LVGL live switch, and 272x480 fit."""

import json
import os
import tempfile
import unittest
from unittest import mock

from fake_moonraker import FakePrinter, FakeWifiManager, serve
from kobra_screen import bed_mesh, i18n, render_lvgl, render_pil, theme, touch_cal
from kobra_screen.app import App
from kobra_screen.moonraker import Moonraker
from kobra_screen.render_pil import render
from kobra_screen.widgets import (Button, Placed, Ring, button_border, button_icon_color, button_radius)
from test_screen import StrictFakeLvgl
from test_t1_features import _assert_layout_fits


class ThemeTests(unittest.TestCase):
    def setUp(self):
        env_patch = mock.patch.dict(os.environ, os.environ.copy(), clear=True)
        env_patch.start()
        self.addCleanup(env_patch.stop)
        self.addCleanup(lambda: theme.apply_theme(theme.DEFAULT_THEME))
        theme.apply_theme(theme.DEFAULT_THEME)

        self.printer = FakePrinter()
        self.httpd = serve(self.printer, simulate=False)
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.wifi = FakeWifiManager()

    def _make_app(self, lang="tr", theme_name=None, rinkhals_home=None, config_path=None):
        app = App(
            Moonraker("127.0.0.1", self.httpd.server_address[1]),
            cache_dir=self.tmp.name,
            wifi=self.wifi,
            rinkhals_home=rinkhals_home or self.tmp.name,
            config_path=config_path,
            lang=lang,
            theme_name=theme_name,
        )
        app.refresh()
        return app

    def test_default_theme_and_normalization(self):
        self.assertEqual(theme.DEFAULT_THEME, "clean_dark")
        self.assertEqual(theme.theme_codes(), ["clean_dark", "light", "classic"])
        self.assertTrue(theme.is_supported_theme("clean_dark"))
        self.assertTrue(theme.is_supported_theme("CLASSIC"))
        self.assertFalse(theme.is_supported_theme("unknown"))
        self.assertFalse(theme.is_supported_theme(None))
        self.assertEqual(theme.normalize_theme("  classic "), "classic")
        self.assertEqual(theme.normalize_theme("invalid"), theme.DEFAULT_THEME)

        # Every theme name and description has an English translation
        theme_keys = []
        for _, name, desc in theme.available_themes():
            theme_keys.extend([name, desc])
        self.assertEqual(i18n.missing_keys("en", theme_keys), [])

    def test_theme_palette_icons_and_style_tokens_match_each_theme(self):
        card_btn = Button("Ayar", lambda: None, "card", icon="settings")
        norm_btn = Button("Yenile", lambda: None, "normal", icon="refresh")
        ghost_btn = Button("", lambda: None, "ghost", icon="back")
        tab_btn = Button("Ana", lambda: None, "tab", icon="home")
        seg_btn = Button("Isı", lambda: None, "segment")

        theme.apply_theme("clean_dark")
        clean_bg = theme.COLORS["bg"]
        clean_text = theme.COLORS["text"]
        clean_accent = theme.COLORS["accent"]
        clean_icon_card = theme.COLORS[button_icon_color(card_btn)]
        clean_icon_norm = theme.COLORS[button_icon_color(norm_btn)]
        clean_icon_ghost = theme.COLORS[button_icon_color(ghost_btn)]
        clean_icon_tab = theme.COLORS[button_icon_color(tab_btn)]
        self.assertEqual(button_radius(card_btn), 14)
        self.assertEqual(button_radius(norm_btn), 12)
        self.assertEqual(button_radius(seg_btn), 9)
        self.assertEqual(button_border(norm_btn), "border_subtle")
        self.assertEqual(theme.STYLE["tab_bar_height"], 2)
        self.assertEqual(theme.STYLE["ring_width"], 6)
        # Soft dark charcoal background, off-white text, green accent
        self.assertGreater(clean_bg[0], 11)
        self.assertGreater(clean_text[0], 220)
        self.assertGreater(clean_accent[1], clean_accent[0] + 100)
        self.assertGreater(clean_accent[1], clean_accent[2] + 80)

        theme.apply_theme("classic")
        self.assertEqual(theme.COLORS["bg"], (11, 13, 12))
        self.assertEqual(theme.COLORS["text"], (243, 246, 244))
        self.assertEqual(theme.COLORS["accent"], (0, 174, 66))
        self.assertEqual(button_radius(card_btn), 12)
        self.assertEqual(button_radius(norm_btn), 10)
        self.assertEqual(button_radius(seg_btn), 8)
        self.assertEqual(button_border(norm_btn), "border_default")
        self.assertEqual(theme.STYLE["tab_bar_height"], 3)
        self.assertEqual(theme.STYLE["ring_width"], 7)
        # Classic and clean_dark have distinct bg and themed icon colors
        self.assertNotEqual(theme.COLORS["bg"], clean_bg)
        self.assertNotEqual(theme.COLORS[button_icon_color(card_btn)], clean_icon_card)
        self.assertNotEqual(theme.COLORS[button_icon_color(norm_btn)], clean_icon_norm)
        self.assertNotEqual(theme.COLORS[button_icon_color(ghost_btn)], clean_icon_ghost)
        self.assertNotEqual(theme.COLORS[button_icon_color(tab_btn)], clean_icon_tab)

    def test_settings_theme_switch_persists_across_restarts_and_preserves_other_keys(self):
        rh = os.path.join(self.tmp.name, "rh")
        cfg_path = os.path.join(rh, "apps", "kobra-screen.config")
        os.makedirs(os.path.dirname(cfg_path), exist_ok=True)
        with open(cfg_path, "w", encoding="utf-8") as f:
            json.dump({"language": "tr", "moonraker_host": "127.0.0.1", "touch_calibration": "25,235,460,25"}, f)

        app = self._make_app(rinkhals_home=rh)
        self.assertEqual(app.theme_name, "clean_dark")
        self.assertEqual(theme.current_theme(), "clean_dark")

        # Navigate Settings -> Tema -> Klasik
        self.assertTrue(app.press("Ayarlar"))
        self.assertTrue(app.press("Ekran"))
        self.assertTrue(app.press("Tema"))
        texts = [i.widget.text for i in app.layout() if hasattr(i.widget, "text")]
        for name in ("Koyu tema", "Açık tema", "Klasik tema"):
            self.assertIn(name, texts)
        self.assertTrue(app.press("Klasik tema"))

        self.assertEqual(app.theme_name, "classic")
        self.assertEqual(theme.current_theme(), "classic")


        self.assertEqual(theme.COLORS["bg"], (11, 13, 12))

        with open(cfg_path, "r", encoding="utf-8") as f:
            saved = json.load(f)
        self.assertEqual(saved["theme"], "classic")
        self.assertEqual(saved["language"], "tr")
        self.assertEqual(saved["moonraker_host"], "127.0.0.1")
        self.assertEqual(saved["touch_calibration"], "25,235,460,25")

        # Touch calibration save preserves theme setting
        touch_cal.save_touch_config((20, 240, 465, 20), False, env={}, config_path=cfg_path)
        with open(cfg_path, "r", encoding="utf-8") as f:
            self.assertEqual(json.load(f)["theme"], "classic")

        # Reset in-memory theme, then create a new App instance: must restore "classic"
        theme.apply_theme("clean_dark")
        app2 = self._make_app(rinkhals_home=rh)
        self.assertEqual(app2.theme_name, "classic")
        self.assertEqual(theme.current_theme(), "classic")

        # Switch back to Clean Dark via English UI
        app2.set_language("en", persist=False)
        self.assertTrue(app2.press("Settings"))
        self.assertTrue(app2.press("Display"))
        self.assertTrue(app2.press("Theme"))
        self.assertTrue(app2.press("Dark"))
        self.assertEqual(app2.theme_name, "clean_dark")
        self.assertEqual(theme.current_theme(), "clean_dark")
        with open(cfg_path, "r", encoding="utf-8") as f:
            self.assertEqual(json.load(f)["theme"], "clean_dark")

    def test_load_theme_env_fallback_and_save_error_handling(self):
        rh = os.path.join(self.tmp.name, "empty_rh")
        self.assertEqual(theme.load_theme(env={"KOBRA_THEME": "classic"}, rinkhals_home=rh), "classic")
        self.assertEqual(theme.load_theme(env={"KOBRA_THEME": "bogus"}, rinkhals_home=rh), "clean_dark")

        app = self._make_app(rinkhals_home=rh)
        with mock.patch.object(theme, "save_theme", side_effect=OSError("read-only fs")):
            ok = app.set_theme("classic", persist=True)
        self.assertFalse(ok)
        self.assertEqual(app.theme_name, "clean_dark")
        self.assertIn("Tema ayarı kaydedilemedi", app.message)

    def test_set_theme_rejects_unsupported_codes_without_persisting_or_switching(self):
        app = self._make_app()
        config_path = os.path.join(self.tmp.name, "invalid-theme.config")
        with open(config_path, "w", encoding="utf-8") as f:
            json.dump({"language": "tr"}, f)
        app.config_path = config_path

        with mock.patch.object(theme, "save_theme") as save_spy:
            self.assertFalse(app.set_theme("unsupported"))
            self.assertFalse(app.set_theme(None))
        save_spy.assert_not_called()
        self.assertEqual(app.theme_name, "clean_dark")
        self.assertEqual(theme.current_theme(), "clean_dark")
        with open(config_path, "r", encoding="utf-8") as f:
            self.assertNotIn("theme", json.load(f))

    def test_lvgl_live_theme_switch_rebuilds_once_and_stays_zero_overhead_when_idle(self):
        fake_lv = StrictFakeLvgl()
        old_lv = render_lvgl.lv
        render_lvgl.lv = fake_lv
        self.addCleanup(lambda: setattr(render_lvgl, "lv", old_lv))

        app = self._make_app(theme_name="clean_dark")
        screen = render_lvgl.LvglScreen(manage_system=False, grab_touch=False)

        app.select_tab("settings")
        app.open("theme")
        with mock.patch.object(screen, "_prune_lv_objects", wraps=screen._prune_lv_objects) as prune_spy:
            screen.sync(app.layout())
            self.assertEqual(prune_spy.call_count, 1)
            first_objects = list(screen.objects)
            self.assertEqual(
                screen.root._styles[("set_style_bg_color", fake_lv.STATE.DEFAULT)],
                theme.THEMES["clean_dark"]["colors"]["bg"],
            )

            # Normal frame with same theme & shape must NOT clean/rebuild
            screen.sync(app.layout())
            self.assertEqual(prune_spy.call_count, 1)
            self.assertEqual(screen.objects, first_objects)

            # Switch theme live -> next sync updates root bg and rebuilds exactly once
            app.set_theme("classic", persist=False)
            screen.sync(app.layout())
            self.assertEqual(prune_spy.call_count, 2)
            classic_objects = list(screen.objects)
            self.assertIsNot(classic_objects[0], first_objects[0])
            self.assertEqual(
                screen.root._styles[("set_style_bg_color", fake_lv.STATE.DEFAULT)],
                theme.THEMES["classic"]["colors"]["bg"],
            )

            # Subsequent frame in classic theme must NOT rebuild again
            screen.sync(app.layout())
            self.assertEqual(prune_spy.call_count, 2)
            self.assertEqual(screen.objects, classic_objects)

        # Ring widget picks up theme ring_width
        ring_item = Placed(10, 10, 80, 80, Ring(0.5, "50%"))
        screen.sync([ring_item])
        arc_obj = screen.objects[0]
        self.assertEqual(arc_obj._styles[("set_style_arc_width", fake_lv.STATE.DEFAULT)], 7)
        app.set_theme("clean_dark", persist=False)
        screen.sync([ring_item])
        arc_obj2 = screen.objects[0]
        self.assertEqual(arc_obj2._styles[("set_style_arc_width", fake_lv.STATE.DEFAULT)], 6)

    def test_pil_render_and_bed_mesh_cache_differ_between_themes(self):
        app = self._make_app(theme_name="clean_dark")
        app.select_tab("settings")
        img_clean = render(app.layout())
        app.set_theme("classic", persist=False)
        img_classic = render(app.layout())
        self.assertNotEqual(img_clean.getpixel((2, 2)), img_classic.getpixel((2, 2)))
        self.assertEqual(img_clean.getpixel((2, 2)), theme.THEMES["clean_dark"]["colors"]["bg"])
        self.assertEqual(img_classic.getpixel((2, 2)), theme.THEMES["classic"]["colors"]["bg"])

        matrix = ((0.0, 0.1, 0.0), (-0.1, 0.0, 0.1), (0.0, -0.1, 0.0))
        mesh_dir = os.path.join(self.tmp.name, "mesh")
        theme.apply_theme("clean_dark")
        p_clean = bed_mesh.render_mesh_surface_png(matrix, 120, 100, cache_dir=mesh_dir)
        theme.apply_theme("classic")
        p_classic = bed_mesh.render_mesh_surface_png(matrix, 120, 100, cache_dir=mesh_dir)
        self.assertNotEqual(p_clean, p_classic)
        self.assertTrue(os.path.isfile(p_clean))
        self.assertTrue(os.path.isfile(p_classic))

    @unittest.skipUnless(render_pil.ui_font_available(), "needs AlibabaSans-Regular.ttf")
    def test_key_screens_and_theme_page_fit_in_both_themes_and_languages(self):
        for th in theme.theme_codes():
            for lang in i18n.language_codes():
                app = self._make_app(lang=lang, theme_name=th)
                for tab in ("home", "control", "filament", "settings"):
                    app.select_tab(tab)
                    _assert_layout_fits(self, app, "%s:%s:%s" % (th, lang, tab))
                app.open("theme")
                _assert_layout_fits(self, app, "%s:%s:theme" % (th, lang))
                app.back()
                app.open("files")
                _assert_layout_fits(self, app, "%s:%s:files" % (th, lang))


class InvalidThemeInputTests(unittest.TestCase):
    def test_set_theme_rejects_unsupported_codes_without_persisting_or_switching(self):
        app = App.__new__(App)
        app.rinkhals_home = "/unused"
        app.app_name = "kobra-screen"
        app.config_path = None
        app.lang = "tr"
        app.theme_name = "clean_dark"
        app.dirty = False
        app._lock = __import__("threading").RLock()
        app.notify = lambda _message: self.fail("invalid theme should not notify or save")

        with mock.patch.object(theme, "save_theme") as save_spy:
            self.assertFalse(app.set_theme("unsupported"))
            self.assertFalse(app.set_theme(None))
        save_spy.assert_not_called()
        self.assertEqual(app.theme_name, "clean_dark")
        self.assertEqual(theme.current_theme(), "clean_dark")
        self.assertFalse(app.dirty)


if __name__ == "__main__":
    unittest.main()
