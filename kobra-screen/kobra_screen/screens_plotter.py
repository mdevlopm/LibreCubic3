"""Plotter mode step-by-step screens and plotter settings page."""

import os

from .app_plotter import PLOT_CORNER_STEPS, PLOT_FILES_PER_PAGE, PLOT_JOG_STEPS, PLOT_NUDGE_STEPS
from .screens_common import _format_size, duration, section, segmented, status_badge
from .theme import FONT_SIZES
from .widgets import Bar, Button, Card, Col, Icon, Label, Row, Spacer, ellipsize


def _fit_name(name, size="med", max_w=190):
    return ellipsize(str(name or ""), FONT_SIZES[size], max_w)


def _step_header(app, num, title):
    return Row(19, [
        Label(app.tr("Adım %d / %d") % (num, 7), size="small", color="tertiary", weight=0.9),
        Label(app.tr(title), size="small", color="active_text", align="right", weight=1.3),
    ])


def _prep_view(app):
    pen = bool(app.plot_pen_fitted)
    rows = []
    if pen:
        warn_text = (
            app.tr("Sıfır kayboldu. Sıfırlamadan önce kalemi çıkarın.")
            if app.plot_zero_lost
            else app.tr("Kalem takılı. Sıfırlamadan önce vidayı gevşetip kalemi çıkarın.")
        )
        rows.append(Card([
            _step_header(app, 1, "Hazırlık"),
            Row(24, [Icon("warning", "normal", "warn", weight=0.2),
                     Label(app.tr("Kalemi çıkarın"), size="med", color="warn", weight=2.0)]),
            Row(56, [Label(warn_text, size="small", color="muted")]),
        ], color="danger_bg", border="danger_border", pad=10, gap=4))
        rows.append(Row(48, [Button(app.tr("Kalemi çıkardım"),
                                    app.when(not app.plot_busy, app.plot_confirm_pen_removed),
                                    "primary", icon="check")]))
    else:
        rows.append(Card([
            _step_header(app, 1, "Hazırlık"),
            Row(24, [Icon("edit", "normal", "active_icon", weight=0.2),
                     Label(app.tr("Plotter hazırlığı"), size="med", weight=2.0)]),
            Row(56, [Label(app.tr("Kalem takılı olmasın, tabla boş olsun. Kafada filament varsa soğuk kesilir."),
                           size="small", color="muted")]),
        ], pad=10, gap=6))
    rows.append(Row(44, [Button(app.tr("Plotter ayarları"), lambda: app.open("plot_settings"),
                                "card", icon="tune", align="left", right_icon="next")]))
    exit_btn = (
        Button(app.tr("Plotterdan çık"), app.when(not app.plot_busy, app.plot_request_exit),
               "outline_danger", icon="close")
        if app.plot_active
        else Button(app.tr("Vazgeç"), app.back, "normal")
    )
    rows.append(Row(48, [
        Button(app.tr("İleri"), app.when(app.ready and not pen and not app.plot_busy, app.plot_begin_home),
               "primary", icon="play"),
        exit_btn,
    ]))
    return [Card(rows, color="bg", border=None, radius=0, pad=0, gap=6)]


def _home_view(app):
    if app.plot_error:
        return [Card([
            Card([
                _step_header(app, 2, "Sıfırlama"),
                Row(24, [Icon("error", "normal", "danger", weight=0.2),
                         Label(app.tr("Sıfırlama başarısız"), size="med", color="danger_text", weight=2.0)]),
                Row(72, [Label(app.tr_error(app.plot_error), size="small", color="muted")]),
            ], color="danger_bg", border="danger_border", pad=10, gap=4),
            Row(48, [
                Button(app.tr("Yeniden dene"),
                       app.when(app.ready and not app.plot_pen_fitted and not app.plot_busy, app.plot_begin_home),
                       "primary", icon="refresh"),
                Button(app.tr("Çık"), app.when(not app.plot_busy, app.plot_request_exit), "outline_danger"),
            ]),
        ], color="bg", border=None, radius=0, pad=0, gap=6)]
    noz = float(app.get("extruder", "temperature", 0.0) or 0.0)
    if noz > 50.0:
        status_txt = app.tr("Nozül soğuyor: %.0f°C / 50°C") % noz
    else:
        status_txt = app.tr("Tabla ölçülüyor")
    return [Card([
        Card([
            _step_header(app, 2, "Sıfırlama"),
            Row(24, [Icon("level", "normal", "active_icon", weight=0.2),
                     Label(app.tr("Eksenler sıfırlanıyor"), size="med", weight=2.0)]),
            Row(24, [Label(status_txt, size="med", color="warn" if noz > 50.0 else "active_text")]),
            Row(56, [Label(app.tr("Isıtıcılar kapalı. Eksenler sıfırlanır, 5x5 tabla haritası alınır."),
                           size="small", color="muted")]),
        ], pad=10, gap=6),
    ], color="bg", border=None, radius=0, pad=0, gap=6)]


def _pen_view(app):
    body = (
        app.tr("Kalemi değiştirip vidayla sıkın; nozül kâğıda değmesin. Kâğıda dokunmayın.")
        if app.plot_paused_change
        else app.tr("Kâğıdı ayarladığınız yazı alanına koyup sabitleyin. Kalemi vidayla sıkın; ucu nozülden aşağıda kalsın.")
        if app.plot_area_mode == "points"
        else app.tr("Kâğıdı tablanın sağ ön köşesine yaslayıp sabitleyin. Kalemi vidayla sıkın; ucu nozülden aşağıda kalsın.")
        if app.plot_area_mode == "corner"
        else app.tr("Kâğıdı tablanın ortasını kapatacak şekilde sabitleyin. Kalemi vidayla sıkın; ucu nozülden aşağıda kalsın.")
    )
    note = app.plot_offset_note
    last = (
        Row(23, [Label(app.tr("Kalem yeri: X %.1f, Y %.1f mm") % note, size="small", color="ok")])
        if note
        else Row(23, [status_badge(app.tr("Kalem takılı"), "warn", weight=1.0), Spacer(0.4)])
    )
    rows = [
        Card([
            _step_header(app, 3, "Kâğıt ve kalem"),
            Row(24, [Icon("edit", "normal", "active_icon", weight=0.2),
                     Label(app.tr("Kalemi geri takın" if note else "Kalemi takın"), size="med", weight=2.0)]),
            Row(84, [Label(body, size="small", color="muted")]),
            last,
        ], pad=10, gap=5),
        Row(48, [Button(app.tr("İleri"), app.when(app.ready and not app.plot_busy, app.plot_pen_ready),
                        "primary", icon="next")]),
    ]
    if app.plot_paused_change:
        rows.append(Row(44, [Button(app.tr("Vazgeç"), app.plot_cancel_pen_change, "normal")]))
    else:
        rows.append(Row(44, [Button(app.tr("Plotterdan çık"),
                                    app.when(not app.plot_busy, app.plot_request_exit),
                                    "outline_danger", icon="close")]))
    return [Card(rows, color="bg", border=None, radius=0, pad=0, gap=6)]


def _zero_view(app):
    pos = app.get("gcode_move", "position", None)
    if not (isinstance(pos, (list, tuple)) and len(pos) > 2):
        pos = app.get("toolhead", "position", [0.0, 0.0, 0.0, 0.0])
    z_val = float(pos[2]) if isinstance(pos, (list, tuple)) and len(pos) > 2 else 0.0
    step = app.plot_jog_step

    def set_step(v):
        app.plot_jog_step = v
        app.dirty = True

    step_btns = [
        Button("%g" % s, lambda v=s: set_step(v), "segment" if step == s else "segment_off")
        for s in PLOT_JOG_STEPS
    ]
    hint = (
        app.tr("Kalem X/Y değişti. Kalemi çıkarmadan sıfırı yeniden alın.")
        if app.plot_offset_changed
        else app.tr("Kalem ucu kâğıda değene kadar indirin. Nozül kâğıda değmesin.")
    )
    rows = [
        Card([
            _step_header(app, 4, "Kalem sıfırı"),
            Row(36, [Label("Z %.2f mm" % z_val, size="big", align="center")]),
            Row(58, [Label(hint, size="small", color="warn" if app.plot_offset_changed else "muted",
                           align="center")]),
        ], pad=8, gap=4),
        segmented(step_btns, height=38),
        Row(50, [
            Button("+%g mm" % step, app.when(app.ready and not app.plot_busy, lambda: app.plot_jog(step)),
                   "normal", icon="up"),
            Button("-%g mm" % step, app.when(app.ready and not app.plot_busy, lambda: app.plot_jog(-step)),
                   "normal", icon="down"),
        ]),
        Row(46, [Button(app.tr("Kâğıda değdi"),
                        app.when(app.ready and not app.plot_busy and not app._plot_jog_inflight, app.plot_set_zero),
                        "primary", icon="check")]),
    ]
    if app.plot_paused_change:
        rows.append(Row(44, [Button(app.tr("Vazgeç"), app.plot_cancel_pen_change, "normal")]))
    return [Card(rows, color="bg", border=None, radius=0, pad=0, gap=5)]


CORNER_TEXTS = (
    "Kalemi yazı alanının SOL ÖN köşesine getirin.",
    "Kalemi yazı alanının SAĞ ÖN köşesine getirin.",
    "Kalemi yazı alanının SAĞ ARKA köşesine getirin.",
    "Kalemi yazı alanının SOL ARKA köşesine getirin.",
)


def _area_view(app):
    ok = app.ready and not app.plot_busy and not app.printing and not app._plot_zero_invalid()
    num = app.plot_corner_index
    step = app.plot_corner_step

    def set_step(value):
        app.plot_corner_step = value
        app.dirty = True

    def arrow(axis, sign, icon):
        return Button("%s%s" % (axis, "+" if sign > 0 else "-"),
                      app.when(ok, lambda: app.plot_corner_move(axis, sign)), icon=icon)

    return _measure_page([
        Card([
            Row(19, [Label(app.tr("Yazılabilir alan"), size="small", color="active_text", weight=1.6),
                     Label("%d / 4" % (num + 1), size="small", color="tertiary", align="right", weight=0.5)]),
            Row(40, [Label(app.tr(CORNER_TEXTS[num]), size="small")]),
        ], pad=8, gap=4),
        Card([
            Row(46, [Spacer(), arrow("Y", 1, "up"), Spacer()]),
            Row(46, [arrow("X", -1, "left"), Spacer(), arrow("X", 1, "right")]),
            Row(46, [Spacer(), arrow("Y", -1, "down"), Spacer()]),
        ], pad=5, gap=3),
        segmented([Button("%g" % s, lambda v=s: set_step(v), "segment" if step == s else "segment_off")
                   for s in PLOT_CORNER_STEPS], height=38),
        Row(48, [
            Button(app.tr("Geri"), app.when(ok and (num > 0 or app.plot_area_mode), app.plot_corner_back), "normal"),
            Button(app.tr("Bu köşe"), app.when(ok, app.plot_corner_set), "primary", weight=1.5),
            Button(app.tr("Atla"), app.when(not app.plot_busy, app.plot_area_skip), "normal", weight=1.25),
        ]),
    ])


def _measure_card(app, num, text, extra=()):
    return Card([
        Row(19, [Label(app.tr("Kalem yeri"), size="small", color="active_text", weight=1.6),
                 Label("%d / 4" % num, size="small", color="tertiary", align="right", weight=0.5)]),
        Row(84, [Label(app.tr(text), size="small")]),
    ] + list(extra), pad=10, gap=6)


def _measure_page(rows):
    return [Card(rows, color="bg", border=None, radius=0, pad=0, gap=6)]


def _cancel_row(app, ok):
    return Row(44, [Button(app.tr("Vazgeç"), app.when(ok, app.plot_measure_cancel), "normal")])


def _mark_view(app):
    ok = app.ready and not app.plot_busy and not app.printing
    zero_invalid = app._plot_zero_invalid()
    extra = []
    if zero_invalid:
        extra.append(Row(44, [
            Label(app.tr("Önce kalem sıfırı alın"), size="small", color="warn", weight=1.4),
            Button(app.tr("Sıfır al"), app.when(ok, app.plot_rezero), "primary", weight=1.0),
        ]))
    return _measure_page([
        _measure_card(app, 1, "Deneme kâğıdı koyun. Yazıcı küçük bir + çizip kalemin yerini öğrenir. Bir kez yapılır.",
                      extra),
        Row(48, [Button(app.tr("+ çiz"),
                        app.when(ok and app.plot_pen_fitted and not zero_invalid, app.plot_measure_mark),
                        "primary", icon="edit")]),
        Row(44, [Button(app.tr("Atla"), app.when(not app.plot_busy, app.plot_measure_skip), "normal")]),
    ])


def _unpen_view(app):
    ok = app.ready and not app.plot_busy and not app.printing
    return _measure_page([
        _measure_card(app, 2, "+ çizildi. Kalemi çıkarın."),
        Row(48, [Button(app.tr("Kalemi çıkardım"), app.when(ok, app.plot_ask_pen_removed),
                        "primary", icon="check")]),
        _cancel_row(app, ok),
    ])


def _lower_view(app):
    ok = app.ready and not app.plot_busy and not app.printing
    return _measure_page([
        _measure_card(app, 3, "Nozül inecek. Kalem takılı olmasın."),
        Row(48, [Button(app.tr("Nozülü indir"), app.when(ok, app.plot_measure_down), "primary", icon="down")]),
        _cancel_row(app, ok),
    ])


def _align_view(app):
    ok = app.ready and not app.plot_busy and not app.printing
    step = app.plot_nudge_step

    def set_step(value):
        app.plot_nudge_step = value
        app.dirty = True

    def arrow(axis, sign, icon):  # same labels and directions as Control > Move
        return Button("%s%s" % (axis, "+" if sign > 0 else "-"),
                      app.when(ok, lambda: app.plot_nudge(axis, sign)), icon=icon)

    return _measure_page([
        Card([
            Row(19, [Label(app.tr("Kalem yeri"), size="small", color="active_text", weight=1.6),
                     Label("4 / 4", size="small", color="tertiary", align="right", weight=0.5)]),
            Row(40, [Label(app.tr("Oklarla nozülü + işaretinin ortasına getirin."), size="small")]),
        ], pad=8, gap=4),
        Card([
            Row(46, [Spacer(), arrow("Y", 1, "up"), Spacer()]),
            Row(46, [arrow("X", -1, "left"), Spacer(), arrow("X", 1, "right")]),
            Row(46, [Spacer(), arrow("Y", -1, "down"), Spacer()]),
        ], pad=6, gap=4),
        segmented([Button("%g" % s, lambda v=s: set_step(v), "segment" if step == s else "segment_off")
                   for s in PLOT_NUDGE_STEPS], height=38),
        Row(46, [
            Button(app.tr("Tamam"), app.when(ok and not app._plot_nudge_inflight, app.plot_measure_save),
                   "primary", icon="check"),
            Button(app.tr("Vazgeç"), app.when(ok, app.plot_measure_cancel), "normal"),
        ]),
    ])


def _file_view(app):
    if app.plot_converting:
        return [Card([
            Card([
                _step_header(app, 5, "Dosya"),
                Row(24, [Icon("file", "normal", "active_icon", weight=0.2),
                         Label(app.tr("Dosya çevriliyor..."), size="med", weight=2.0)]),
                Row(24, [Label(_fit_name(os.path.basename(app.plot_src_path or ""), "small", 190),
                               size="small", color="muted")]),
            ], pad=10, gap=6),
        ], color="bg", border=None, radius=0, pad=0, gap=6)]

    is_usb = app.plot_file_source == "usb"
    items = list(app.plot_usb_files or ()) if is_usb else app.plot_printer_files()
    per_page = 3 if app.plot_error else PLOT_FILES_PER_PAGE
    pages = max(1, -(-len(items) // per_page))
    app.plot_file_page = max(0, min(app.plot_file_page, pages - 1))
    start = app.plot_file_page * per_page

    rows = [_step_header(app, 5, "Dosya")]
    if app.plot_error:
        rows.append(Card([
            Row(40, [Icon("error", "small", "danger", weight=0.16),
                     Label(app.plot_error, size="small", color="danger_text", weight=1.9)]),
        ], color="danger_bg", border="danger_border", pad=6, gap=2))

    if is_usb and app.usb_scanning:
        rows.append(Card([Row(44, [Label(app.tr("Taranıyor…"), size="med", color="muted", align="center")])], pad=8))
    elif is_usb and not app.usb_mount:
        rows.append(Card([Row(44, [Label(app.tr("USB bellek takılı değil"), size="small", color="muted", align="center")])], pad=8))
    elif not items:
        rows.append(Card([Row(48, [Label(app.tr("Dosya yok"), size="med", color="muted", align="center")])], pad=8))
    else:
        for item in items[start:start + per_page]:
            p = item["path"]
            rows.append(Row(44, [Button(
                p,
                lambda path=p, usb=is_usb: app.plot_convert_file(path, is_usb=usb),
                "card",
                icon="file",
                align="left",
                sub=_format_size(item.get("size")),
                right_icon="next",
            )]))

    def toggle_src():
        app.plot_file_source = "printer" if is_usb else "usb"
        app.plot_file_page = 0
        app.plot_error = ""
        app.dirty = True
        if app.plot_file_source == "usb":
            app.run_async(app.refresh_plot_usb_files)
        else:
            app.run_async(app.refresh_files)

    def turn(delta):
        app.plot_file_page += delta
        app.dirty = True

    rows.append(Row(44, [
        Button("", app.when(app.plot_file_page > 0, lambda: turn(-1)), icon="prev", weight=0.65),
        Label("%d / %d" % (app.plot_file_page + 1, pages), size="small", color="muted", align="center", weight=0.85),
        Button("", app.when(app.plot_file_page < pages - 1, lambda: turn(1)), icon="next", weight=0.65),
        Button("USB", toggle_src, "active" if is_usb else "normal", icon="usb", weight=1.15),
        Button("", lambda: app.open("plot_settings"), "card", icon="tune", weight=0.65),
    ]))
    return [Card(rows, color="bg", border=None, radius=0, pad=0, gap=4)]


def _frame_view(app):
    res = app.plot_result or {}
    busy = app.plot_busy or app.plot_converting
    zero_invalid = app._plot_zero_invalid()
    ready_file = not busy and bool(app.plot_dst_rel) and not zero_invalid
    w = float(res.get("width") or 0.0)
    h = float(res.get("height") or 0.0)
    sec = float(res.get("seconds") or 0.0)
    strokes = int(res.get("strokes") or 0)
    changes = int(res.get("pen_changes") or 0)
    name = _fit_name(os.path.basename(app.plot_src_path or app.plot_dst_rel or ""), "med", 190)
    kept = app.plot_placement != "center"
    moved = kept and res.get("placed") == "center"
    place_txt = app.tr("Dosyadaki yer") if kept and not moved else app.tr("Ortala")
    info_rows = [
        _step_header(app, 6, "Çerçeve"),
        Row(22, [Label(name, size="med")]),
        Row(19, [Label(app.tr("Boyut"), size="small", color="muted", weight=0.7),
                 Label("%.1f x %.1f mm" % (w, h), size="small", align="right", weight=1.3)]),
        Row(19, [Label(app.tr("Tahmini süre"), size="small", color="muted", weight=1.0),
                 Label(duration(sec, app.lang), size="small", align="right", weight=1.0)]),
        Row(19, [Label(app.tr("Çizgi sayısı"), size="small", color="muted", weight=1.0),
                 Label("%d" % strokes, size="small", align="right", weight=1.0)]),
    ]
    scale = float(res.get("scale") or 1.0)
    if scale < 0.9995:
        info_rows[-1] = Row(19, [  # in place of the stroke count: the card is full with a pen change and a lost zero
            Label(app.tr("Alana sığdırıldı"), size="small", color="muted", weight=1.3),
            Label("%%%.0f" % (scale * 100.0), size="small", color="warn", align="right", weight=0.7)])
    if changes > 0:
        info_rows.append(
            Row(19, [Label(app.tr("Kalem değişimi"), size="small", color="muted", weight=1.2),
                     Label("%d" % changes, size="small", align="right", weight=0.8)])
        )
    if zero_invalid and not app.plot_converting:
        info_rows = info_rows + [
            Row(44, [
                Label(app.tr("Önce kalem sıfırı alın"), size="small", color="warn", weight=1.4),
                Button(app.tr("Sıfır al"),
                       app.when(app.ready and not busy and app.plot_pen_fitted, app.plot_rezero),
                       "primary", weight=1.0),
            ]),
        ]
    if app.plot_converting:
        info_rows = [
            _step_header(app, 6, "Çerçeve"),
            Row(22, [Label(name, size="med")]),
            Row(24, [Label(app.tr("Dosya çevriliyor..."), size="med", color="warn")]),
        ]
    rows = [
        Card(info_rows, pad=8, gap=3),
        Row(44, [
            Button(place_txt, app.when(not busy, app.plot_toggle_placement),
                   "card", icon="move", align="left", weight=1.25),
            Button(app.tr("Dosya seç"), app.when(not busy, lambda: _set_step(app, "file")),
                   "normal", icon="folder", weight=1.0),
        ]),
        Row(44, [Button(app.tr("Çerçeveyi göster"),
                        app.when(app.ready and ready_file, app.plot_show_frame),
                        "normal", icon="level")]),
        Row(48, [Button(app.tr("Çizimi başlat"),
                        app.when(app.ready and ready_file, app.plot_start),
                        "primary", icon="play")]),
    ]
    return [Card(rows, color="bg", border=None, radius=0, pad=0, gap=6)]


def plot_run_view(app):
    state = app.print_state
    progress = float(app.get("virtual_sdcard", "progress", 0.0) or 0.0)
    elapsed = float(app.get("print_stats", "print_duration", 0.0) or 0.0)
    est = float((app.plot_result or {}).get("seconds") or 0.0)
    if progress > 0.02 and elapsed > 10:
        remaining = max(0.0, elapsed / progress - elapsed)
    else:
        remaining = max(0.0, est * (1.0 - progress))
    percent = "%d%%" % round(progress * 100)
    bar_color = "warn" if state == "paused" else "accent"
    chip = app.tr("Duraklatıldı") if state == "paused" else app.tr("Çiziliyor")
    chip_color = "warn" if state == "paused" else "ok"
    fname = _fit_name(os.path.basename(app.plot_src_path or app.get("print_stats", "filename", "") or ""), "small", 190)
    ho = app.get("gcode_move", "homing_origin", [0.0, 0.0, 0.0, 0.0])
    z_adj = float(ho[2]) if isinstance(ho, (list, tuple)) and len(ho) > 2 else 0.0
    ok = app.ready
    zero_invalid = state == "paused" and app._plot_zero_invalid()

    rows = [
        Card([
            Row(23, [status_badge(chip, chip_color, weight=1.05), status_badge("PLOTTER", "warn", weight=0.85)]),
            Row(22, [Label(fname, size="small", color="muted")]),
            Row(38, [
                Label(percent, size="big", weight=0.8),
                Col([
                    Row(19, [Label(app.tr("Kalan %s") % duration(remaining, app.lang), size="small", align="right")]),
                    Row(18, [Label(app.tr("Geçen %s") % duration(elapsed, app.lang), size="tab", color="muted", align="right")]),
                ], weight=1.3, gap=1),
            ]),
            Row(8, [Bar(progress, color=bar_color)]),
        ], pad=8, gap=4),
        Card([
            section(app.tr("Z ince ayar"), "%+.2f mm" % z_adj, color="text"),
            Row(44, [Button("%+.2f" % s, app.when(ok, lambda step=s: app.gcode(
                "SET_GCODE_OFFSET Z_ADJUST=%.2f MOVE=1" % step))) for s in (-0.05, -0.01, 0.01, 0.05)]),
        ], pad=6, gap=3),
    ]
    if zero_invalid:
        rows.append(Row(19, [Label(app.tr("Devam için kalem sıfırı alın"), size="small", color="warn", align="center")]))
    if state == "paused":
        rows.append(Row(44, [Button(app.tr("Kalem değiştir"),
                                    app.when(ok and not app.plot_busy, app.plot_change_pen_paused),
                                    "card", icon="edit", align="left", right_icon="next")]))
        if zero_invalid:
            first = Button(app.tr("Devam"), None, "normal", icon="lock")
        else:
            first = Button(app.tr("Devam"), app.when(ok and not app.plot_busy, app.plot_resume),
                           "primary", icon="play")
    else:
        first = Button(app.tr("Duraklat"), app.when(ok, app.pause_print), "normal", icon="pause")
    stop = Button(
        app.tr("Durdur"),
        lambda: app.confirm(app.tr("Çizim iptal edilsin mi?"), app.cancel_print, "danger"),
        "danger",
        icon="stop",
    )
    rows.append(Row(48, [first, stop]))
    return [Card(rows, color="bg", border=None, radius=0, pad=0, gap=5 if zero_invalid else 6)]


def _next_job_buttons(app):
    return [
        Row(48, [Button(app.tr("Yeni kâğıt"), app.plot_new_sheet, "primary", icon="file", align="left", right_icon="next")]),
        Row(46, [Button(app.tr("Kalem değiştir"), app.when(app.ready and not app.plot_busy, app.plot_change_pen),
                        "card", icon="edit", align="left", right_icon="next")]),
        Row(46, [Button(app.tr("Plotterdan çık"), app.when(not app.plot_busy, app.plot_request_exit),
                        "outline_danger", icon="close", align="left")]),
    ]


def _starting_view(app):
    return [Card([
        Card([
            _step_header(app, 7, "Başlat"),
            Row(24, [Icon("edit", "normal", "active_icon", weight=0.2),
                     Label(app.tr("Başlatılıyor…"), size="med", weight=2.0)]),
            Row(19, [Label(_fit_name(os.path.basename(app.plot_src_path or ""), "small", 190),
                           size="small", color="muted")]),
        ], pad=10, gap=6),
    ], color="bg", border=None, radius=0, pad=0, gap=6)]


def _idle_view(app):
    rows = [Card([
        _step_header(app, 7, "Başlat"),
        Row(24, [Icon("warning", "normal", "warn", weight=0.2),
                 Label(app.tr("Çizim sürmüyor"), size="med", weight=2.0)]),
    ], pad=10, gap=6)]
    return [Card(rows + _next_job_buttons(app), color="bg", border=None, radius=0, pad=0, gap=6)]


def _done_view(app):
    live = app.print_state
    st = app.plot_last_state or (live if live in ("complete", "cancelled", "error") else "complete")
    if st == "cancelled":
        title, icon, col = "Çizim iptal edildi", "close", "muted"
    elif st == "error":
        title, icon, col = "Çizim hatası", "error", "danger"
    else:
        title, icon, col = "Çizim tamamlandı", "check", "ok"
    fname = _fit_name(os.path.basename(app.plot_src_path or app.get("print_stats", "filename", "") or ""), "small", 190)
    elapsed = (app.plot_last_duration if app.plot_last_state
               else float(app.get("print_stats", "print_duration", 0.0) or 0.0))
    card_rows = [
        Row(24, [Icon(icon, "normal", col, weight=0.2),
                 Label(app.tr(title), size="med", color="danger_text" if st == "error" else "text", weight=2.0)]),
        Row(19, [Label(fname, size="small", color="muted")]),
    ]
    if st == "error":
        err_msg = str(app.plot_last_error or app.get("print_stats", "message", "") or "").strip()
        if err_msg:
            card_rows.append(Row(44, [Label(app.tr_error(err_msg), size="small", color="danger_text")]))
    card_rows.append(Row(19, [Label(app.tr("Süre %s") % duration(elapsed, app.lang), size="small", color="tertiary")]))
    rows = [
        Card(
            card_rows,
            color="danger_bg" if st == "error" else "card",
            border="danger_border" if st == "error" else "border_subtle",
            pad=8,
            gap=3,
        ),
    ]
    return [Card(rows + _next_job_buttons(app), color="bg", border=None, radius=0, pad=0, gap=6)]


def _set_step(app, step):
    with app._lock:
        app.plot_step = step
        app.plot_error = ""
        app.dirty = True


def plotter_page(app, arg):
    step = app.plot_step
    if step == "home":
        return _home_view(app)
    if step == "pen":
        return _pen_view(app)
    if step == "zero":
        return _zero_view(app)
    if step == "area":
        return _area_view(app)
    if step == "mark":
        return _mark_view(app)
    if step == "unpen":
        return _unpen_view(app)
    if step == "lower":
        return _lower_view(app)
    if step == "align":
        return _align_view(app)
    if step == "file":
        return _file_view(app)
    if step == "frame":
        return _frame_view(app)
    if step == "run":
        if app.printing:
            return plot_run_view(app)
        return _starting_view(app) if app._plot_watch and app.ready else _idle_view(app)
    if step == "done":
        return _done_view(app)
    return _prep_view(app)


def plot_settings_page(app, arg):
    place_txt = app.tr("Ortala") if app.plot_placement == "center" else app.tr("Dosyadaki yer")

    def unlocked(action):
        return app.when(not app.plot_converting, action)

    def edit_num(title, lo, hi, field_name, allow_float=True, digits=4):
        cur = getattr(app, field_name)
        app.keypad(
            app.tr(title),
            lo,
            hi,
            lambda val, fn=field_name: app.set_plot_setting(fn, val),
            digits=digits,
            allow_float=allow_float,
            initial=cur,
        )

    rows = [
        Row(44, [Button(app.tr("Kaldırma yüksekliği"),
                        unlocked(lambda: edit_num("Kaldırma (mm)", 0.5, 30.0, "plot_lift")),
                        "card", align="left", sub="%.1f mm" % app.plot_lift, right_icon="edit")]),
        Row(44, [Button(app.tr("Çizim hızı"),
                        unlocked(lambda: edit_num("Çizim hızı (mm/s)", 5, 200, "plot_draw_speed", allow_float=False, digits=3)),
                        "card", align="left", sub="%.0f mm/s" % app.plot_draw_speed, right_icon="edit")]),
        Row(44, [Button(app.tr("Boşta hız"),
                        unlocked(lambda: edit_num("Boşta hız (mm/s)", 10, 300, "plot_travel_speed", allow_float=False, digits=3)),
                        "card", align="left", sub="%.0f mm/s" % app.plot_travel_speed, right_icon="edit")]),
        Row(44, [
            Button(app.tr("Kalem X"),
                   unlocked(lambda: edit_num("Kalem X (mm)", -90.0, 90.0, "plot_offset_x")),
                   "card", align="left", sub="%.1f mm" % app.plot_offset_x),
            Button(app.tr("Kalem Y"),
                   unlocked(lambda: edit_num("Kalem Y (mm)", -90.0, 90.0, "plot_offset_y")),
                   "card", align="left", sub="%.1f mm" % app.plot_offset_y),
        ]),
        Row(44, [Button(app.tr("Kalem yerini ölç"),
                        app.when(not app.plot_converting and not app.plot_busy and not app.printing,
                                 app.plot_start_measure),
                        "card", icon="move", align="left", right_icon="next")]),
        Row(44, [
            Button(app.tr("Yazı alanı"),
                   app.when(not app.plot_converting and not app.plot_busy and not app.printing, app.plot_start_area),
                   "card", align="left", sub=app.plot_area_label()),
            Button(app.tr("Yerleşim"), unlocked(app.plot_toggle_placement), "card",
                   align="left", sub=place_txt),
        ]),
    ]
    return [Card(rows, color="bg", border=None, radius=0, pad=0, gap=6)]
