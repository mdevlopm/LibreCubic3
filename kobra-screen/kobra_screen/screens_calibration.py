"""Settings > Calibration page: pick steps, follow the run, read the result (one page, four states)."""

from . import calibration, wizards
from .calibration import CANCELLED, DONE, FAILED, INTERRUPTED, RESTARTING, RUNNING, UNKNOWN
from .screens_common import blank, duration
from .theme import FONT_SIZES
from .widgets import Bar, Button, Card, Icon, Label, Row, ellipsize


def _minutes_text(app, minutes):
    return app.tr("yak. %d dk") % minutes


def _confirm_text(app, keys):
    if keys == (calibration.FLOW_STEP.key,):
        return app.tr("Nozul ısınır ve tablaya basınç ilerletme (PA) test kulesi basılır; sonucu siz "
                      "değerlendirirsiniz. Tabla boş ve temiz olsun. Başlatılsın mı?")
    return app.tr("Tabla boş ve temiz olsun. Nozul ve tabla ısınır, yazıcı hareket eder. "
                  "Yaklaşık %d dk sürer. Başlatılsın mı?") % calibration.total_minutes(keys)


def _ask_start(app, keys):
    keys = calibration.ordered(keys)
    app.confirm(_confirm_text(app, keys), lambda: app.cal_start(keys), "primary", yes_label="Başlat")


def _select_view(app):
    cal = app.cal
    macros = app.cal_macros_present()
    available = [step.key for step in calibration.STEPS if step.macro in macros]
    chosen = calibration.ordered(key for key in cal.selected if key in available)
    all_in_full = calibration.FULL_MACRO in macros
    blocker = app.cal_blocker(chosen)
    if not macros:
        blocker = app.tr("Yazıcıda kalibrasyon makrosu yok")
    can_run = not blocker

    def step_row(step):
        here = step.macro in macros
        if step.key == calibration.FLOW_STEP.key:
            return Row(44, [Button(
                app.tr(step.name), app.when(here and can_run, lambda: _ask_start(app, (step.key,))),
                "card", icon=step.icon, align="left", right_icon="play",
                sub="%s · %s" % (app.tr("test kulesi"), _minutes_text(app, step.minutes)) if here
                else app.tr("makro yok"))])
        on = step.key in cal.selected and here
        return Row(44, [
            Button(app.tr(step.name), app.when(here, lambda key=step.key: app.cal_toggle(key)), "card",
                   icon=step.icon, align="left", toggle=on, weight=4.0,
                   sub=_minutes_text(app, step.minutes) if here else app.tr("makro yok")),
            Button("", app.when(here and can_run, lambda key=step.key: _ask_start(app, (key,))), "card", icon="play",
                   weight=0.7),
        ])

    count, minutes = len(chosen), calibration.total_minutes(chosen)
    everything = count == len(calibration.STEPS)
    group_ok = bool(chosen) and (count == 1 or all_in_full)
    start_label = app.tr("Hepsini başlat") if everything else app.tr("Seçilenleri başlat")
    summary = (app.tr("%d adım · ~%d dk") % (count, minutes)) if chosen else app.tr("Adım seçin")
    rows = [step_row(step) for step in calibration.STEPS]
    rows.append(step_row(calibration.FLOW_STEP))
    out = [Card(rows, color="bg", border=None, radius=0, pad=0, gap=2)]
    if blocker:
        out.append(Row(19, [Label(blocker, size="small", color="warn", align="center")]))
    else:
        out.append(Row(19, [Label(summary, size="small", color="muted", align="center")]))
    out.append(Row(44, [Button(start_label, app.when(can_run and group_ok, lambda: _ask_start(app, chosen)),
                               "primary", icon="play")]))
    return out


def _step_icon(cal, key):
    if key in cal.done_keys:
        return "check", "ok"
    if key == cal.stage:
        return "play", "warn"
    return "remove", "tertiary"


def _activity(app):
    """Two short lines: what the printer is doing now."""
    cal = app.cal
    if cal.phase == RESTARTING:
        return app.tr("Ayarlar kaydediliyor"), app.tr("Klipper yeniden başlıyor")
    if cal.phase == UNKNOWN:
        if cal.unknown_reason == "recovered":
            detail = app.tr("Ekran yeniden başladı")
        elif cal.unknown_reason == "restart":
            detail = app.tr("Klipper durumu doğrulanamadı")
        else:
            detail = app.tr("Bağlantı koptu; iş sürebilir")
        return app.tr("Durum belirsiz"), detail
    title = app.tr(calibration.BY_KEY[cal.stage].name) if cal.stage else app.tr("Kalibrasyon sürüyor")
    temp, target = app.get("extruder", "temperature"), app.get("extruder", "target") or 0
    bed, bed_target = app.get("heater_bed", "temperature"), app.get("heater_bed", "target") or 0
    if target > 0 and abs(temp - target) > 3:
        text = app.tr("Nozul ısınıyor: %.0f°C / %.0f°C") if temp < target else app.tr("Nozul soğuyor: %.0f°C / %.0f°C")
        return title, text % (temp, target)
    if bed_target > 0 and bed < bed_target - 2:
        return title, app.tr("Tabla ısınıyor: %.0f°C / %.0f°C") % (bed, bed_target)
    if cal.stage in (None, "zoffset", "mesh"):
        phase = wizards.leviq_phase_text(app)
        if phase != app.tr("Çalışıyor..."):
            return title, phase
    return title, app.tr("Çalışıyor...")


def _running_view(app):
    cal = app.cal
    now = app._clock()
    title, detail = _activity(app)
    total = calibration.total_minutes(cal.keys)
    rows = [Card([
        Row(22, [Label(title, size="med", color="active_icon")]),
        Row(19, [Label(detail, size="small", color="muted")]),
        Row(8, [Bar(cal.fraction(now))]),
        Row(19, [Label("%s · %s" % (app.tr("Geçen %s") % duration(app.cal_elapsed(), app.lang),
                                    app.tr("yak. %d dk") % total), size="small", color="muted")]),
    ], pad=10, gap=4)]
    steps = []
    for key in cal.keys:
        icon, color = _step_icon(cal, key)
        step = calibration.BY_KEY[key]
        steps.append(Row(22, [Icon(icon, "small", color, weight=0.2),
                              Label(app.tr(step.name), size="small", color="text" if key == cal.stage else "muted",
                                    weight=1.4),
                              Label(_minutes_text(app, step.minutes), size="small", color="tertiary", align="right",
                                    weight=0.8)]))
    rows.append(Card(steps, pad=8, gap=2))
    rows.append(Row(19, [Label(app.tr("Nozul %.0f°C") % app.get("extruder", "temperature"), size="small"),
                         Label(app.tr("Tabla %.0f°C") % app.get("heater_bed", "temperature"), size="small",
                               align="right")]))
    width = 272 - 24 - 6
    message = ellipsize(cal.last_message, FONT_SIZES["small"], width / 1.15) if cal.last_message else " "
    rows.append(Row(19, [Label(message, size="small", color="tertiary")]))
    rows.append(blank(2))
    rows.append(Row(48, [Button(app.tr("Durdur"), app.when(cal.phase in (RUNNING, UNKNOWN), app.cal_request_cancel),
                                "outline_danger", icon="stop")]))
    if cal.phase == UNKNOWN:
        rows.append(Row(44, [Button(app.tr("Kilidi bırak"), app.cal_request_release, "normal")]))
    return rows


def _done_view(app):
    cal = app.cal
    rows = [Card([
        Row(26, [Icon("check", "normal", "ok", weight=0.2),
                 Label(app.tr("Kalibrasyon tamamlandı"), size="med", color="ok", weight=2.0)]),
        Row(19, [Label(app.tr("Süre %s") % duration(app.cal_elapsed(), app.lang), size="small", color="muted")]),
    ], pad=10, gap=4)]
    cards = []
    for key in cal.keys:
        lines = app.cal_result_lines(key)
        step = calibration.BY_KEY[key]
        if not lines:
            lines = [app.tr("Değer okunamadı")]
        cards.append(Row(20 * len(lines) + 1, [Label(app.tr(step.name), size="small", color="muted", weight=1.0),
                                           Label("\n".join(lines), size="small", align="right", weight=1.45)]))
    rows.append(Card(cards, pad=8, gap=5))
    if cal.save_pending:
        rows.append(Row(19, [Label(app.tr("Sonuçlar henüz kaydedilmedi"), size="small", color="warn",
                                   align="center")]))
        rows.append(Row(48, [Button(app.tr("Kaydet"), app.when(app.ready, app.cal_save_config), "primary",
                                    icon="check", weight=1.5),
                             Button(app.tr("Sonra"), app.cal_finish, "normal")]))
    else:
        rows.append(Row(48, [Button(app.tr("Bitir"), app.cal_finish, "primary")]))
    return rows


def _failed_view(app):
    cal = app.cal
    rows = [Card([
        Row(26, [Icon("error", "normal", "danger", weight=0.2),
                 Label(app.tr("Kalibrasyon başarısız"), size="med", color="danger_text", weight=2.0)]),
        Row(76, [Label(app.tr_error(cal.error), size="small", color="muted")]),
    ], color="danger_bg", border="danger_border", pad=10, gap=4)]
    rows.append(Row(19, [Label(app.tr("Isıtıcılar açık kalmış olabilir"), size="small", color="warn",
                               align="center")]))
    rows.append(Row(44, [Button(app.tr("Isıtıcıları kapat"), app.when(app.ready, app.cal_heaters_off),
                                "outline_danger", icon="power")]))
    if calibration.FLOW_STEP.key in cal.keys:
        # the PA tower changes pressure advance, acceleration and corner velocity for its run: put them back
        rows.append(Row(44, [Button(app.tr("Ayarları geri al"),
                                    app.when(app.ready and app.cal_flow_restore_available(), app.cal_flow_restore),
                                    "card", icon="refresh")]))
    rows.append(Row(48, [Button(app.tr("Yeniden dene"),
                                app.when(not app.cal_blocker(cal.keys), lambda: _ask_start(app, cal.keys)),
                                "primary", icon="refresh"),
                         Button(app.tr("Tamam"), app.cal_finish, "normal")]))
    return rows


def _cancelled_view(app):
    rows = [Card([
        Row(26, [Icon("warning", "normal", "warn", weight=0.2),
                 Label(app.tr("Kalibrasyon durduruldu"), size="med", color="warn", weight=2.0)]),
        Row(76, [Label(app.tr("Acil durdurma gönderildi, ısıtıcılar kapandı. Devam etmek için Klipper'ı "
                              "yeniden başlatın."), size="small", color="muted")]),
    ], pad=10, gap=4)]
    rows.append(Row(48, [Button(app.tr("Klipper'ı yeniden başlat"),
                                lambda: app.do(app.restart_klipper, app.tr("Klipper yeniden başlatıldı")),
                                "primary", icon="refresh")]))
    rows.append(Row(44, [Button(app.tr("Tamam"), app.cal_finish, "normal")]))
    return rows


def _interrupted_view(app):
    rows = [Card([
        Row(26, [Icon("warning", "normal", "warn", weight=0.2),
                 Label(app.tr("Kalibrasyon kesildi"), size="med", color="warn", weight=2.0)]),
        Row(76, [Label(app.tr("Klipper yeniden başladı; sonuçları kontrol edin"), size="small", color="muted")]),
    ], pad=10, gap=4)]
    rows.append(Row(44, [Button(app.tr("Tamam"), app.cal_finish, "primary")]))
    return rows


def calibration_page(app, arg):
    phase = app.cal.phase
    if phase in (RUNNING, RESTARTING, UNKNOWN):
        return _running_view(app)
    if phase == DONE:
        return _done_view(app)
    if phase == FAILED:
        return _failed_view(app)
    if phase == CANCELLED:
        return _cancelled_view(app)
    if phase == INTERRUPTED:
        return _interrupted_view(app)
    return _select_view(app)
