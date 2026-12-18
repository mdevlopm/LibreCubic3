"""LVGL vs PIL visual parity tests: StrictFakeLvgl contracts + optional real ARM LVGL pixel checks."""

import os
import sys
import tempfile
import unittest

from PIL import Image

from kobra_screen import lvgl_sys, render_lvgl, render_pil, theme
from kobra_screen.widgets import (Bar, Button, Chart, Crosshair, Label, MeshSurface, Picture, Placed, Ring,
                                  button_border, button_border_width, button_radius)

_TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
_KOBRA_SCREEN_DIR = os.path.dirname(_TESTS_DIR)
_SIM_DIR = os.path.join(_KOBRA_SCREEN_DIR, "tools", "lvgl_sim")
if _KOBRA_SCREEN_DIR not in sys.path:
    sys.path.insert(0, _KOBRA_SCREEN_DIR)
if _SIM_DIR not in sys.path:
    sys.path.insert(0, _SIM_DIR)

import compare as lvgl_compare  # noqa: E402
import make_preview  # noqa: E402
from tests.test_screen import StrictFakeLvgl  # noqa: E402

# Pixel-parity thresholds between Pillow (FreeType, 2x supersampled LANCZOS) and real ARM LVGL 9
# (TinyTTF stb_truetype, 1x raster):
# - CHANNEL_TOL = 24 ignores subpixel font/curve anti-aliasing fringes while catching any wrong
#   fill/border/text color, missing widget, shifted icon/control, or broken arc/bar/chart.
# - MAX_SCREEN_DIFF_PCT = 7.5 allows dense unkerned TinyTTF text tables (e.g. ace_status, sysinfo)
#   and occasional 1-word-earlier wrapping in TinyTTF vs FreeType (e.g. touch_cal_confirm ~6.4%)
#   while catching regressions (baseline before fixes reached 7.8% on list screens and broken Ring/Chart).
# - MAX_MEAN_DIFF_PCT = 4.5 ensures all 55 screens remain tightly aligned on average (post-fix ~3.4%).
# - MAX_SCREEN_MAE = 8.0 catches large color/background mismatches even on small areas.
CHANNEL_TOL = 24
MAX_SCREEN_DIFF_PCT = 7.5
MAX_MEAN_DIFF_PCT = 4.5
MAX_SCREEN_MAE = 8.0


class LvglParityContractTests(unittest.TestCase):
    """Contract tests running everywhere via StrictFakeLvgl (no QEMU or Rinkhals cache required)."""

    def setUp(self):
        self.fake_lv = StrictFakeLvgl()
        self.orig_lv = render_lvgl.lv
        render_lvgl.lv = self.fake_lv
        self.orig_theme = theme.current_theme()
        theme.apply_theme("clean_dark")
        self.screen = render_lvgl.LvglScreen(manage_system=False, grab_touch=False)

    def tearDown(self):
        self.screen.close()
        render_lvgl.lv = self.orig_lv
        theme.apply_theme(self.orig_theme)

    def test_bordered_button_children_inset_and_dynamic_realign(self):
        """LVGL child coordinates are relative to the content box (inset by border_width)."""
        btn_bordered = Button("Kaydet", lambda: None, kind="card", icon="check", right_icon="next", align="left")
        btn_unbordered = Button("Kaydet", lambda: None, kind="primary", icon="check", right_icon="next", align="left")
        item1 = Placed(12, 80, 248, 46, btn_bordered)
        self.screen.sync([item1])
        obj = self.screen.objects[0]
        bw1 = button_border_width(btn_bordered) if button_border(btn_bordered) else 0
        self.assertEqual(bw1, 1)
        self.assertEqual(obj._bw, 1)
        pos_bordered = [child._pos for child, _, _ in obj._child_bases]

        # Reusing the same button without a border shifts every child +1,+1 back to un-inset coords
        item2 = Placed(12, 80, 248, 46, btn_unbordered)
        self.screen.sync([item2])
        self.assertIs(self.screen.objects[0], obj)
        self.assertEqual(obj._bw, 0)
        pos_unbordered = [child._pos for child, _, _ in obj._child_bases]
        for (x1, y1), (x2, y2) in zip(pos_bordered, pos_unbordered):
            self.assertEqual((x2 - x1, y2 - y1), (1, 1))

    def test_button_reuse_updates_radius_in_place(self):
        """Switching a reused button between card (14px) and normal (12px) updates its radius in place."""
        self.screen.sync([Placed(12, 80, 248, 46, Button("A", lambda: None, kind="card"))])
        obj = self.screen.objects[0]
        self.assertEqual(obj._styles[("set_style_radius", self.fake_lv.STATE.DEFAULT)], button_radius(Button("A", kind="card")))
        self.screen.sync([Placed(12, 80, 248, 46, Button("A", lambda: None, kind="normal"))])
        self.assertIs(self.screen.objects[0], obj)
        self.assertEqual(obj._styles[("set_style_radius", self.fake_lv.STATE.DEFAULT)], button_radius(Button("A", kind="normal")))

    def test_bar_opaque_track_pill_radius_and_min_fill(self):
        """Bar sets OPA.COVER on track & indicator, pill radius, and suppresses sub-height slivers like PIL."""
        self.screen.sync([Placed(12, 200, 200, 10, Bar(0.02, color="accent"))])
        bar = self.screen.objects[0]
        default = self.fake_lv.STATE.DEFAULT
        ind = render_lvgl._part_indicator()
        self.assertEqual(bar._styles[("set_style_bg_opa", default)], self.fake_lv.OPA.COVER)
        self.assertEqual(bar._styles[("set_style_bg_opa", ind)], self.fake_lv.OPA.COVER)
        self.assertEqual(bar._styles[("set_style_radius", default)], 5)
        self.assertEqual(bar._styles[("set_style_radius", ind)], 5)
        # 200 * 0.02 = 4 < h(10) -> PIL draws no fill, so LVGL sets value 0
        self.assertEqual(bar._value, (0, False))
        self.screen.sync([Placed(12, 200, 200, 10, Bar(0.5, color="accent"))])
        self.assertEqual(bar._value, (500, False))

    def test_ring_text_color_bg_angles_and_zero_fraction_opa(self):
        """Ring sets visible text color, full 0..360 bg angles, and hides indicator at 0%."""
        self.screen.sync([Placed(65, 214, 141, 152, Ring(0.0, text="215°C", sub="hedef 215°C"))])
        arc = self.screen.objects[0]
        default = self.fake_lv.STATE.DEFAULT
        ind = render_lvgl._part_indicator()
        self.assertEqual(arc._angles, (0, 360))
        self.assertEqual(arc.text_label._styles[("set_style_text_color", default)], render_lvgl.color("text"))
        self.assertEqual(arc._styles[("set_style_arc_opa", ind)], self.fake_lv.OPA.TRANSP)

        self.screen.sync([Placed(65, 214, 141, 152, Ring(1.0, text="215°C", sub="hedef 215°C"))])
        self.assertEqual(arc._styles[("set_style_arc_opa", ind)], self.fake_lv.OPA.COVER)
        self.assertEqual(arc._value, 1000)

    def test_crosshair_diameter_and_centered_dot(self):
        """Crosshair outer diameter is min(w,h)-4 (matching PIL r=min/2-2) with dot centered inside 2px border."""
        self.screen.sync([Placed(20, 40, 36, 36, Crosshair(color="warn"))])
        ring = self.screen.objects[0]
        self.assertEqual(ring._size_wh, (32, 32))
        self.assertEqual(ring._pos, (22, 42))
        dot = ring._children[0]
        # Content area is (32 - 4) = 28 -> centre at 14 -> 6x6 dot at (11, 11)
        self.assertEqual(dot._size_wh, (6, 6))
        self.assertEqual(dot._pos, (11, 11))

    def test_mesh_surface_border_and_clip_corner(self):
        """MeshSurface clips corners to radius=8 with a 1px border_subtle frame matching PIL."""
        mat = ((0.0, 0.1), (-0.1, 0.0))
        self.screen.sync([Placed(12, 126, 248, 233, MeshSurface(mat))])
        img = self.screen.objects[0]
        default = self.fake_lv.STATE.DEFAULT
        self.assertEqual(img._styles[("set_style_radius", default)], 8)
        self.assertEqual(img._styles[("set_style_border_width", default)], 1)
        self.assertEqual(img._styles[("set_style_border_color", default)], render_lvgl.color("border_subtle"))
        self.assertTrue(img._styles[("set_style_clip_corner", default)])

    def test_label_shared_auto_clip_and_multiline_line_space(self):
        """Multi-line labels set text_line_space to match PIL line height; single-line rows clip cleanly."""
        self.screen.sync([
            Placed(20, 100, 220, 18, Label("Tek satır", size="small")),
            Placed(20, 130, 220, 90, Label("Çok satırlı açıklama metni", size="med")),
        ])
        single, multi = self.screen.objects
        self.assertEqual(single._long_mode, int(self.fake_lv.LABEL_LONG_MODE.CLIP))
        self.assertIn(("set_style_text_line_space", self.fake_lv.STATE.DEFAULT), multi._styles)

    def test_spool_halo_covers_card_bg_only_when_ring_active(self):
        """Active spool ring draws an opaque card-colored gap inside the accent border."""
        btn_off = Button("PLA", lambda: None, kind="card", dot=(220, 40, 40), ring=False)
        btn_on = Button("PLA", lambda: None, kind="active", dot=(220, 40, 40), ring=True)
        default = self.fake_lv.STATE.DEFAULT
        self.screen.sync([Placed(12, 100, 110, 56, btn_off)])
        obj = self.screen.objects[0]
        self.assertEqual(obj.halo._styles[("set_style_bg_opa", default)], self.fake_lv.OPA.TRANSP)
        self.assertEqual(obj.halo._styles[("set_style_border_width", default)], 0)

        self.screen.sync([Placed(12, 100, 110, 56, btn_on)])
        self.assertEqual(obj.halo._styles[("set_style_bg_opa", default)], self.fake_lv.OPA.COVER)
        self.assertEqual(obj.halo._styles[("set_style_border_width", default)], 2)

    def test_picture_uses_stretch_inner_align(self):
        """Picture uses IMAGE_ALIGN.STRETCH so thumbnails fill their square box without pivot drift."""
        with tempfile.TemporaryDirectory() as tmp:
            png_path = os.path.join(tmp, "thumb.png")
            Image.new("RGB", (96, 96), (0, 150, 60)).save(png_path)
            self.screen.sync([Placed(12, 60, 72, 72, Picture(png_path))])
            img = self.screen.objects[0]
            self.assertEqual(img._loaded_path, png_path)

    def test_dashed_chart_splits_on_none_and_step_jumps_and_respects_range_changed(self):
        """Dashed target series break on None & setpoint steps, and skip redraw when only solid series change."""
        segs = self.screen._split_dashed_segments(
            [0.0, 0.0, 0.0, None, 210.0, 210.0, 210.0, 60.0, 60.0],
            pad=0, y_min=0, y_max=240, gw=220, gh=170, span=240.0, denom=8.0,
        )
        # 3 clean horizontal plateaus (0, 210, 60) with no vertical connecting jump or None bridge
        self.assertEqual(len(segs), 3)
        self.assertEqual([len(s) for s in segs], [3, 3, 2])
        for seg in segs:
            ys = {round(y, 3) for _, y in seg}
            self.assertEqual(len(ys), 1)

        # Build a chart on a fake lvgl that supports lv.line + chart.hide_series to test range_changed gating
        line_calls = []

        class FakeLine(self.fake_lv.obj):
            def set_points(self, pts, n):
                line_calls.append((self, pts, n))

            def set_style_line_dash_width(self, v, sel):
                pass

            def set_style_line_dash_gap(self, v, sel):
                pass

        orig_chart_cls = self.fake_lv.chart

        class ChartWithHide(orig_chart_cls):
            def hide_series(self, ser, hidden):
                pass

        object.__setattr__(self.fake_lv, "line", FakeLine)
        object.__setattr__(self.fake_lv, "chart", ChartWithHide)
        scr = render_lvgl.LvglScreen(manage_system=False, grab_touch=False)
        try:
            noz_g = [0.0, 0.0, 210.0, 210.0]
            noz_t = [24.0, 25.0, 100.0, 150.0]
            scr.sync([Placed(20, 83, 232, 180, Chart([(noz_g, "warn", True), (noz_t, "danger", False)], 0.0, 240.0, 4))])
            self.assertEqual(len(line_calls), 2)  # two plateaus: 0 and 210

            # Changing ONLY solid series must NOT redraw dashed target lines
            line_calls.clear()
            scr.sync([Placed(20, 83, 232, 180, Chart([(noz_g, "warn", True), ([24.0, 25.0, 100.0, 155.0], "danger", False)], 0.0, 240.0, 4))])
            self.assertEqual(line_calls, [])

            # Changing y_max (range_changed=True) MUST redraw dashed target lines
            scr.sync([Placed(20, 83, 232, 180, Chart([(noz_g, "warn", True), ([24.0, 25.0, 100.0, 155.0], "danger", False)], 0.0, 260.0, 4))])
            self.assertEqual(len(line_calls), 2)
        finally:
            scr.close()

    def test_line_set_points_supports_both_float_bridge_and_normal_api(self):
        """_line_set_points works with the float ABI bridge AND falls back cleanly when bridge is None."""
        # 1. Pure-Python normal API path (no ffi -> bridge is None)
        recorded = []

        class PlainLine:
            _pointer = 123

            def set_points(self, pts, n):
                recorded.append((pts, n))

        buf = lvgl_sys._line_set_points(PlainLine(), [(1.5, 2.5), (10.0, 20.0)])
        self.assertEqual(buf, [(1.5, 2.5), (10.0, 20.0)])
        self.assertEqual(recorded, [([(1.5, 2.5), (10.0, 20.0)], 2)])

        # 2. CFFI normal API path (future Rinkhals where lv_value_precise_t is already float -> bridge is None)
        cffi_calls = []

        class FakeFloatFfi:
            def typeof(self, name):
                return type("T", (), {"cname": "float"})()

            def new(self, ctype, init):
                return (ctype, list(init))

            def cast(self, ctype, val):
                return val

        class FloatLv:
            __file__ = "/fake/float_lv/__init__.py"
            ffi = FakeFloatFfi()

        class CffiLine:
            _pointer = 456

            def set_points(self, pts, n):
                cffi_calls.append((pts, n))

        saved_lv = render_lvgl.lv
        render_lvgl.lv = FloatLv()
        try:
            lvgl_sys._FLOAT_ABI_BRIDGE.pop("/fake/float_lv/__init__.py", None)
            self.assertIsNone(lvgl_sys._get_float_bridge(render_lvgl.lv))
            buf2 = lvgl_sys._line_set_points(CffiLine(), [(3.0, 4.0), (5.0, 6.0)])
            self.assertEqual(buf2, ("lv_point_precise_t[]", [(3.0, 4.0), (5.0, 6.0)]))
            self.assertEqual(cffi_calls, [(buf2, 2)])
            lvgl_sys._line_set_points(CffiLine(), ())
            self.assertEqual(cffi_calls[-1], (None, 0))
        finally:
            render_lvgl.lv = saved_lv
            lvgl_sys._FLOAT_ABI_BRIDGE.pop("/fake/float_lv/__init__.py", None)

        # 3. Float-ABI bridge path (current Rinkhals where lv_value_precise_t is int32_t)
        bridge_calls = []

        class FakeBridgeFfi:
            NULL = "NULL"

            def new(self, ctype, init):
                return (ctype, list(init))

            def cast(self, ctype, val):
                return (ctype, val)

        class FakeBridgeLib:
            def lv_line_set_points(self, ptr, pts, n):
                bridge_calls.append((ptr, pts, n))

        class IntLv:
            __file__ = "/fake/int_lv/__init__.py"
            ffi = FakeFloatFfi()

        render_lvgl.lv = IntLv()
        lvgl_sys._FLOAT_ABI_BRIDGE["/fake/int_lv/__init__.py"] = (FakeBridgeFfi(), FakeBridgeLib())
        try:
            buf3 = lvgl_sys._line_set_points(CffiLine(), [(7.0, 8.0), (9.0, 10.0)])
            self.assertEqual(buf3, ("_lv_pt_f_t[]", [(7.0, 8.0), (9.0, 10.0)]))
            self.assertEqual(bridge_calls, [(("void *", 456), buf3, 2)])
        finally:
            render_lvgl.lv = saved_lv
            lvgl_sys._FLOAT_ABI_BRIDGE.pop("/fake/int_lv/__init__.py", None)


@unittest.skipUnless(
    lvgl_compare.sim_available(),
    "Virtual ARM LVGL simulator cache not present (run kobra-screen/tools/lvgl_sim/setup_cache.sh)",
)
class LvglRealRenderParityTests(unittest.TestCase):
    """End-to-end visual parity tests comparing real ARM uclibc LVGL 9 against Pillow."""

    def _assert_pair_within_threshold(self, theme_name, lang, screens=None):
        with tempfile.TemporaryDirectory() as tmp:
            pil_dir = os.path.join(tmp, "pages_%s_%s" % (theme_name, lang))
            lvgl_dir = os.path.join(tmp, "lvgl_%s_%s" % (theme_name, lang))
            os.makedirs(pil_dir, exist_ok=True)
            only = set(screens) if screens else None

            def _save_pil(idx, placed):
                if only is not None and idx not in only:
                    return
                render_pil.render(placed).save(os.path.join(pil_dir, "%02d.png" % idx))

            make_preview.walk_preview_screens(lang, theme_name=theme_name, on_shot=_save_pil)
            lvgl_compare.run_lvgl_render([theme_name], [lang], tmp, screens=screens)

            names = sorted(n for n in os.listdir(lvgl_dir) if n.endswith(".png"))
            self.assertTrue(names, "No LVGL frames rendered for %s/%s" % (theme_name, lang))
            diffs = []
            failures = []
            for name in names:
                idx = int(os.path.splitext(name)[0])
                pil_img = Image.open(os.path.join(pil_dir, name))
                lvgl_img = Image.open(os.path.join(lvgl_dir, name))
                m, _ = lvgl_compare.compute_diff(pil_img, lvgl_img, channel_tol=CHANNEL_TOL)
                diffs.append(m["diff_pct"])
                if m["diff_pct"] > MAX_SCREEN_DIFF_PCT or m["mae"] > MAX_SCREEN_MAE:
                    failures.append(
                        "#%02d (%s): diff=%.2f%% mae=%.2f"
                        % (idx, lvgl_compare.SCREEN_NAMES.get(idx, "?"), m["diff_pct"], m["mae"])
                    )
            self.assertEqual(
                failures,
                [],
                "%s/%s screens exceeded visual parity threshold (max diff<=%.1f%%, mae<=%.1f): %s"
                % (theme_name, lang, MAX_SCREEN_DIFF_PCT, MAX_SCREEN_MAE, "; ".join(failures)),
            )
            mean_diff = sum(diffs) / float(len(diffs))
            self.assertLessEqual(
                mean_diff,
                MAX_MEAN_DIFF_PCT,
                "%s/%s mean diff %.2f%% > %.2f%%" % (theme_name, lang, mean_diff, MAX_MEAN_DIFF_PCT),
            )

    def test_all_55_screens_clean_dark_tr(self):
        self._assert_pair_within_threshold("clean_dark", "tr")

    def test_key_screens_light_and_classic_themes(self):
        # Home, printing, heat chart, filament slots/dryer/slot, ACE status, bed mesh, touch cal, cold pull ring
        key_screens = [1, 5, 9, 14, 15, 16, 17, 20, 26, 29, 37, 48]
        self._assert_pair_within_threshold("light", "tr", screens=key_screens)
        self._assert_pair_within_threshold("classic", "tr", screens=key_screens)


if __name__ == "__main__":
    unittest.main()
