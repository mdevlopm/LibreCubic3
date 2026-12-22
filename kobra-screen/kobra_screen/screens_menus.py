"""Settings: the grouped list (root) and its group pages.

Settings is the one place for everything that is not a daily action:

    Yazıcı            Z-offset, safety locks
    Kalibrasyon       automatic printer calibration + the manual wizards + bed mesh
    Wi-Fi             (opens the Wi-Fi page directly)
    Ekran             brightness and sleep, theme, language, sound, touch calibration
    Bakım ve geçmiş   print history, event log, maintenance reminders, cold pull, nozzle cleaning
    Gelişmiş          limits, system monitor
    Sistem            versions, update, restart, stock mode, emergency stop
"""

from . import i18n, theme, wizards
from .screens_common import group_label, menu_row, stack, toggle_row, LIST_H
from .widgets import Button, Row


def _wifi_summary(app):
    st = app.wifi_status
    if (st.state or "").upper() == "COMPLETED" and st.ssid:
        return st.ssid
    return app.tr("Bağlı değil")


def settings(app):
    due = app.due_maintenance_items()
    theme_txt = app.tr(theme.theme_name(getattr(app, "theme_name", theme.current_theme())))
    rows = [
        menu_row(app, "Yazıcı", "grp_printer", "print", app.tr("Z-offset, güvenlik kilitleri")),
        menu_row(app, "Kalibrasyon", "grp_calibration", "level", app.tr("Otomatik ve elle ayar")),
        menu_row(app, "Wi-Fi", "wifi", "wifi", _wifi_summary(app)),
        menu_row(app, "Ekran", "grp_screen", "palette", "%s · %s" % (theme_txt, i18n.language_name(app.lang))),
        menu_row(app, "Bakım ve geçmiş", "grp_service", "time",
                 (app.tr("Bakım (%d)") % len(due)) if due else app.tr("Baskı geçmişi, bakım"),
                 icon_color="warn" if due else None),
        menu_row(app, "Gelişmiş", "grp_advanced", "build", app.tr("Sınırlar, sistem izleme")),
        menu_row(app, "Sistem", "system", "settings", app.tr("Sürümler, yeniden başlat")),
    ]
    return stack(rows, gap=4)


def printer_group(app, arg):
    state = app.state
    auto = int(app.get("leviq3", "auto_zoffset_on_off"))
    has_leviq = bool(state.status.get("leviq3"))
    locked = bool(app.heating_lock)
    ext_locked = bool(getattr(app, "extrusion_lock", False))

    def on_ext_toggle():
        if getattr(app, "extrusion_lock", False):
            app.confirm(app.tr("Hotend soğutma fanı takılı mı?"), lambda: app.set_extrusion_lock(False), "danger")
        else:
            app.set_extrusion_lock(True)

    rows = [
        group_label(app, "Z-offset", "%.3f mm" % app.get("leviq3", "z_offset")),
        toggle_row(app, "Otomatik Z-offset", "zoffset", auto,
                   app.when(app.ready and has_leviq,
                            lambda: app.gcode("LEVIQ_AUTO_ZOFFSET_ON_OFF ON_OFF=%d" % (0 if auto else 1)))),
        group_label(app, "Güvenlik", app.tr("Açık") if (locked or ext_locked) else app.tr("Kapalı")),
        toggle_row(app, "Isıtma kilidi", "lock", locked, lambda: app.toggle_heating_lock()),
        toggle_row(app, "Ekstrüzyon kilidi", "lock", ext_locked, on_ext_toggle),
        toggle_row(app, "Isıtmadan önce sor", "warning", not app.heating_confirm_skip,
                   lambda: app.set_heating_confirm_skip(not app.heating_confirm_skip)),
    ]
    return stack(rows)


def calibration_group(app, arg):
    cal_ok = app.calibration_available()
    plot_block = bool(getattr(app, "plot_active", False)) or bool(getattr(app, "plot_pen_fitted", False))
    locked = bool(app.heating_lock)

    def wizard_tile(key):
        w = wizards.WIZARDS[key]
        is_locked = plot_block or (locked and app.wizard_heats(key))
        return Button(app.tr_short(w.name), app.when(app.idle and not is_locked, lambda k=key: app.start_wizard(k)),
                      "card", icon="lock" if is_locked else w.icon, align="left", size="small")

    cal_enabled = cal_ok and app.ready and not plot_block
    rows = [
        group_label(app, "Otomatik"),
        menu_row(app, "Yazıcı kalibrasyonu", app.when(cal_enabled, app.open_calibration),
                 "lock" if plot_block else "level",
                 sub=app.tr("Plotter modu açık") if plot_block else ("" if cal_ok else app.tr("Yazıcıda makro yok")),
                 enabled=cal_enabled,
                 right="next" if cal_enabled else None),
        group_label(app, "Elle ayar"),
        Row(LIST_H, [wizard_tile("level"), wizard_tile("zoffset")]),
        Row(LIST_H, [wizard_tile("pid"), wizard_tile("shaper")]),
        menu_row(app, "Tabla haritası", "bed_mesh", "chart", app.tr("Ölçülen yüzey")),
    ]
    return stack(rows)


def screen_group(app, arg):
    theme_txt = app.tr(theme.theme_name(getattr(app, "theme_name", theme.current_theme())))
    rows = [
        menu_row(app, "Parlaklık ve uyku", "display", "light", "%d%%" % app.display_brightness),
        menu_row(app, "Tema", "theme", "palette", theme_txt),
        menu_row(app, "Dil / Language", "language", "extension", i18n.language_name(app.lang)),
        menu_row(app, "Ses", "sound", "info", app.tr("Açık") if app.beep_enabled else app.tr("Kapalı")),
        menu_row(app, "Ekranı kalibre et", lambda: app.open_touch_calibration(), "move", app.tr("Dokunmatik")),
    ]
    return stack(rows)


def service_group(app, arg):
    due = app.due_maintenance_items()
    plot_block = bool(getattr(app, "plot_active", False)) or bool(getattr(app, "plot_pen_fitted", False))
    locked = bool(app.heating_lock)

    def wizard_row(key, sub):
        w = wizards.WIZARDS[key]
        is_locked = plot_block or (locked and app.wizard_heats(key))
        return menu_row(app, w.name, app.when(app.idle and not is_locked, lambda k=key: app.start_wizard(k)),
                        "lock" if is_locked else w.icon, sub, enabled=app.idle and not is_locked, right=None)

    rows = [
        menu_row(app, "Baskı geçmişi", "history", "time", app.tr("Yapılan baskılar")),
        menu_row(app, "Olay geçmişi", "events", "info", app.tr("Hata ve bildirimler")),
        menu_row(app, "Bakım", "maintenance", "warning" if due else "heal",
                 (app.tr("%d zamanı geldi") % len(due)) if due else app.tr("Hatırlatıcılar"),
                 kind="active" if due else "card"),
        wizard_row("cold_pull", app.tr("Tıkanıklık temizliği")),
        wizard_row("clean", app.tr("Silme pedinde silinir")),
    ]
    return stack(rows)


def advanced_group(app, arg):
    rows = [
        menu_row(app, "Sınırlar", "limits", "lock", app.tr("Sıcaklık, hareket, ACE")),
        menu_row(app, "Sistem izleme", "sysinfo", "chart", app.tr("İşlemci, bellek, MCU")),
    ]
    return stack(rows)
