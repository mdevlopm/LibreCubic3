"""Settings tab and system, language, calibration, Wi-Fi, display and sound pages."""

import math

from . import i18n, theme
from .screens_common import (BRIGHTNESS_STEPS, LIST_H, SLEEP_TIMEOUTS, WIFI_PER_PAGE, blank, menu_row, section,
                             stack)
from .widgets import Bar, Button, Card, Icon, Label, Row


def _screen_version(app):
    """kobra-screen version from app.json or .open-kobra-version ("?" when neither is readable)."""
    import json
    import os
    version = "?"
    if app.app_root:
        for path in (os.path.join(app.app_root, "app.json"), "/useremain/home/rinkhals/.open-kobra-version"):
            try:
                with open(path) as f:
                    version = json.load(f).get("version", "?") if path.endswith(".json") else (f.read().strip() or "?")
            except (OSError, ValueError, KeyError):
                continue
            if version != "?":
                break
    return version


def system_page(app, arg):
    confirm_stock = lambda: app.confirm(
        app.tr("Kobra Screen ve Vanilla Klipper devre dışı bırakılıp yazıcı stok moda yeniden başlatılsın mı?"),
        app.return_to_stock,
        "primary",
    )
    state = app.state
    return stack([
        Card([
            Row(19, [Label(state.hostname or "Kobra 3", size="small", color="muted", weight=1.0),
                     Label("kobra-screen " + (app.app_version or _screen_version(app)), size="small", color="tertiary", align="right",
                           weight=1.4)]),
        ], pad=8, gap=0),
        menu_row(app, "Güncelleme", "updates", "refresh", app.tr("Sürümler, güncellemeler")),
        menu_row(app, "Klipper'ı yeniden başlat", lambda: app.confirm(
            app.tr("Süren baskı iptal olur. Klipper yeniden başlatılsın mı?") if app.printing
            else app.tr("Klipper yeniden başlatılsın mı?"),
            lambda: app.do(app.restart_klipper, app.tr("Klipper yeniden başlatıldı")),
            "danger" if app.printing else "primary"), "refresh", right=None),
        menu_row(app, "Yazıcıyı yeniden başlat", app.when(not app.printing, lambda: app.confirm(
            app.tr("Yazıcı yeniden başlatılsın mı?"), lambda: app.do(app.client.machine_reboot), "danger")),
            "power", enabled=not app.printing, right=None),
        menu_row(app, "Stok moda dön", app.when(not app.printing, confirm_stock), "back",
                 enabled=not app.printing, right=None),
        Row(LIST_H, [Button(app.tr("Acil durdurma"), app.request_emergency_stop, "outline_danger", icon="stop",
                            align="left")]),
    ])


def language_page(app, arg):
    langs = i18n.available_languages()
    rows = [
        Card([section(app.tr("Geçerli dil"), i18n.language_name(app.lang), color="ok", w1=1.25, w2=0.85)], pad=10, gap=4),
    ]
    for code, name in langs:
        selected = (code == app.lang)
        rows.append(Row(44, [Button(
            name,
            lambda c=code: app.set_language(c),
            "active" if selected else "card",
            icon="check" if selected else None,
            align="left",
        )]))
    return rows


def theme_page(app, arg):
    current = getattr(app, "theme_name", theme.current_theme())
    rows = []
    for code, name, desc in theme.available_themes():
        selected = (code == current)
        rows.append(Row(52, [Button(
            app.tr(name),
            lambda c=code: app.set_theme(c),
            "active" if selected else "card",
            icon="check" if selected else "palette",
            align="left",
            sub=app.tr(desc),
        )]))
    rows.append(Card([
        section(app.tr("Önizleme"), app.tr("Seçim kalıcıdır"), color="tertiary", w1=0.85, w2=1.15),
        Row(34, [
            Card([Row(22, [Label(app.tr("Vurgu"), size="small", color="on_accent", align="center")])],
                 color="primary", border=None, radius=10, pad=6, gap=0),
            Card([Row(22, [Label(app.tr("Aktif"), size="small", color="active_text", align="center")])],
                 color="active", border="accent", radius=10, pad=6, gap=0),
            Card([Row(22, [Label(app.tr("Kart"), size="small", color="text", align="center")])],
                 color="surface2", border="border_subtle", radius=10, pad=6, gap=0),
        ]),
        # every theme drawn with its own colours, so the difference is visible whichever one is active
        Row(34, [Card([Row(22, [Label(app.tr(name).split()[0], size="small", color=theme.THEMES[code]["colors"]["text"],
                                      align="center")])],
                      color=theme.THEMES[code]["colors"]["bg"], border=theme.THEMES[code]["colors"]["accent"],
                      radius=8, pad=4, gap=0)
                 for code, name, _ in theme.available_themes()]),
        Row(8, [Bar(0.68, color="accent")]),
    ], pad=10, gap=8))
    return stack(rows, gap=6)


def touch_calibration_view(app):
    cal = app.touch_cal
    if cal.stage == "corners":
        name, _, _ = cal.targets[cal.step]
        return [
            blank(90),
            Card([
                section(app.tr("Köşe kalibrasyonu"), "%d / %d" % (cal.step + 1, len(cal.targets)), color="warn", w1=1.3, w2=0.8),
                Row(30, [Label(app.tr("%s hedefine dokunun") % app.tr(name), size="med", align="center")]),
                Row(40, [Label(app.tr("Sarı halkanın ortasına tek kez dokunun ve parmağınızı kaldırın."),
                               size="small", color="muted", align="center")]),
                Row(19, [Label(app.tr("30 sn dokunulmazsa iptal edilir"), size="small", color="tertiary", align="center")]),
            ], pad=12, gap=6),
        ]

    if cal.stage == "verify":
        return [
            Card([
                section(app.tr("Doğrulama"), app.tr("Orta hedef"), color="accent"),
                Row(70, [Label(app.tr("Yeni kalibrasyonu doğrulamak için ortadaki sarı hedefe dokunun."),
                               size="med", align="center")]),
                Row(19, [Label(app.tr("En çok %d px sapma kabul edilir") % round(cal.verify_threshold),
                               size="small", color="tertiary", align="center")]),
            ], pad=12, gap=6),
        ]

    if cal.stage == "confirm":
        rem = max(0, int(math.ceil(cal.deadline - app._clock()))) if cal.deadline > 0 else int(cal.confirm_timeout)
        cal_txt = "%d, %d, %d, %d" % tuple(cal.new_cal)
        err_txt = ("%.1f px" % cal.verify_error_px) if cal.verify_error_px is not None else "-"
        return [
            Card([
                section(app.tr("Yeni kalibrasyon"), app.tr("Test ediliyor"), color="ok"),
                Row(19, [Label(app.tr("Değerler"), size="small", color="muted", weight=0.6),
                         Label(cal_txt, size="small", align="right", weight=1.6)]),
                Row(19, [Label(app.tr("Eksen takası"), size="small", color="muted", weight=0.9),
                         Label(app.tr("Evet") if cal.new_swap else app.tr("Hayır"), size="small", align="right", weight=1.1)]),
                Row(19, [Label(app.tr("Merkez sapma"), size="small", color="muted", weight=1.0),
                         Label(err_txt, size="small", color="ok", align="right", weight=1.0)]),
            ], pad=10, gap=4),
            Card([
                Row(70, [Label(app.tr("Yeni ayar uygulanıyor. Kaydetmek için Onayla düğmesine dokunun."),
                               size="med", align="center")]),
                Row(24, [Label(app.tr("Otomatik geri dönüş: %d sn") % rem, size="med", color="warn", align="center")]),
            ], color="surface2", border="border_default", pad=10, gap=6),
            Row(50, [Button(app.tr("Onayla"), app.confirm_touch_calibration, "primary", icon="check")]),
            Row(44, [Button(app.tr("Vazgeç"), lambda: app.cancel_touch_calibration(False))]),
        ]

    # stage == "intro"
    cur_txt = "%d, %d, %d, %d" % tuple(cal.prev_cal)
    rows = [
        Card([
            section(app.tr("Mevcut ayar"), "Kobra 3" if not cal.prev_swap else app.tr("Takaslı")),
            Row(19, [Label(app.tr("Kalibrasyon"), size="small", color="muted", weight=1.0),
                     Label(cur_txt, size="small", align="right", weight=1.3)]),
            Row(19, [Label(app.tr("Eksen takası"), size="small", color="muted", weight=0.9),
                     Label(app.tr("Evet") if cal.prev_swap else app.tr("Hayır"), size="small", align="right", weight=1.1)]),
            Row(58, [Label(app.tr("4 köşedeki hedeflere ve doğrulama için orta hedefe sırayla dokunun."),
                           size="small", color="muted")]),
        ], pad=10, gap=4),
    ]
    if cal.error_msg:
        rows.append(Card([
            Row(44, [Icon("warning", "normal", "danger", weight=0.2),
                     Label(cal.error_msg, size="small", color="danger_text", weight=1.8)]),
        ], color="danger_bg", border="danger_border", pad=8))
    rows.append(Row(46, [Button(app.tr("Kalibrasyonu başlat"), app.start_touch_calibration, "primary", icon="zoffset")]))
    rows.append(Row(44, [Button(
        app.tr("Varsayılana dön"),
        lambda: app.confirm(app.tr("Varsayılan dokunmatik kalibrasyona dönülsün mü?"),
                            app.reset_touch_calibration_to_default, "danger"),
        "outline_danger",
        icon="refresh",
    )]))
    rows.append(Row(44, [Button(app.tr("Vazgeç"), lambda: app.cancel_touch_calibration(False))]))
    return rows


def _wifi_state_tr(st, scanning=False, lang=i18n.DEFAULT_LANG):
    if scanning:
        return i18n.tr("Taranıyor", lang), "warn"
    state = (st.state or "").upper()
    if state == "COMPLETED" and st.ssid:
        return i18n.tr("Bağlı", lang), "ok"
    if state in ("ASSOCIATING", "ASSOCIATED", "4WAY_HANDSHAKE", "GROUP_HANDSHAKE", "AUTHENTICATING"):
        return i18n.tr("Bağlanıyor", lang), "warn"
    if state == "SCANNING":
        return i18n.tr("Taranıyor", lang), "warn"
    if state == "UNAVAILABLE":
        return i18n.tr("Kapalı", lang), "danger"
    return i18n.tr("Bağlı değil", lang), "muted"


def _open_wifi_connect(app, ssid, flags):
    app.keyboard(
        app.tr("Şifre: %s") % ssid,
        lambda pw, s=ssid, f=flags: app.connect_wifi(s, pw, f),
        secret=True,
        submit_label="Bağlan",
    )


def wifi_page(app, arg):
    st = app.wifi_status
    state_label, state_color = _wifi_state_tr(st, app.wifi_scanning, app.lang)
    sig_txt = "%d dBm" % st.signal_dbm if st.signal_dbm is not None else "-"
    ip_sig = "%s · %s" % (st.ip_address or "-", sig_txt)
    can_forget = bool(st.ssid and (st.ssid in (st.saved_ssids or ()) or st.state == "COMPLETED"))

    rows = [
        Card([
            section("Wi-Fi", state_label, color=state_color),
            Row(19, [Label(app.tr("Ağ"), size="small", color="muted", weight=0.55),
                     Label(st.ssid or app.tr("Bağlı değil"), size="small", color="text", align="right", weight=1.65)]),
            Row(19, [Label(app.tr("IP / Sinyal"), size="small", color="muted", weight=0.75),
                     Label(ip_sig, size="small", color="tertiary", align="right", weight=1.45)]),
            Row(44, [
                Button(app.tr("Yenile"), lambda: app.run_async(lambda: app.refresh_wifi(scan=True)), icon="refresh", align="left"),
                Button(app.tr("Unut"), app.when(can_forget, lambda: app.confirm(
                    app.tr("%s ağı unutulsun mu?") % st.ssid, lambda s=st.ssid: app.forget_wifi(s), "danger")),
                    "outline_danger", icon="close", align="left"),
            ]),
        ], pad=5, gap=2),
    ]

    networks = list(app.wifi_networks or ())
    pages = max(1, -(-len(networks) // WIFI_PER_PAGE))
    app.wifi_page = max(0, min(app.wifi_page, pages - 1))
    start = app.wifi_page * WIFI_PER_PAGE
    page_items = networks[start:start + WIFI_PER_PAGE]

    rows.append(section(app.tr("Ağlar"), app.tr("Taranıyor...") if app.wifi_scanning else (app.tr("%d ağ") % len(networks))))
    if not page_items:
        msg = app.tr_error(st.error) if st.error else (app.tr("Ağlar taranıyor...") if app.wifi_scanning else app.tr("Ağ bulunamadı"))
        rows.append(Card([Row(48, [Label(msg, size="small", color="muted", align="center")])], pad=8))
    else:
        for net in page_items:
            is_cur = (st.state == "COMPLETED" and st.ssid == net.ssid) or net.connected
            sec_txt = app.tr("Açık ağ") if not net.secured else app.tr("Şifreli")
            sig = "%d dBm" % net.signal_dbm if net.signal_dbm is not None else "-"
            tag = app.tr("Bağlı") if is_cur else (app.tr("Kayıtlı") if net.saved else sec_txt)
            sub = "%s · %s" % (tag, sig)
            icon = "check" if is_cur else ("lock" if net.secured else "wifi")
            kind = "active" if is_cur else "card"
            if net.saved or is_cur:
                action = lambda s=net.ssid: app.open("wifi_net", s)
            elif net.secured:
                action = lambda s=net.ssid, f=net.flags: _open_wifi_connect(app, s, f)
            else:
                action = lambda s=net.ssid, f=net.flags: app.confirm(
                    app.tr("%s (açık ağ) ağına bağlanılsın mı?") % s,
                    lambda s=s, f=f: app.connect_wifi(s, None, f),
                    "primary",
                )
            rows.append(Row(44, [Button(net.ssid, action, kind, icon=icon, align="left", sub=sub, right_icon="next")]))

    def turn(delta):
        app.wifi_page += delta
        app.dirty = True

    rows.append(Row(44, [
        Button("", app.when(app.wifi_page > 0, lambda: turn(-1)), icon="prev"),
        Label("%d / %d" % (app.wifi_page + 1, pages), size="med", color="muted", align="center"),
        Button("", app.when(app.wifi_page < pages - 1, lambda: turn(1)), icon="next"),
    ]))
    return [Card(rows, color="bg", border=None, radius=0, pad=0, gap=4)]


def wifi_net_page(app, ssid):
    st = app.wifi_status
    net = next((n for n in (app.wifi_networks or ()) if n.ssid == ssid), None)
    is_cur = st.state == "COMPLETED" and st.ssid == ssid
    saved = bool((net and net.saved) or ssid in (st.saved_ssids or ()) or is_cur)
    secured = net.secured if net is not None else True
    flags = net.flags if net is not None else ""
    sig_txt = ("%d dBm" % net.signal_dbm) if (net and net.signal_dbm is not None) else "-"
    state_txt = app.tr("Bağlı") if is_cur else (app.tr("Kayıtlı") if saved else app.tr("Kayıtlı değil"))

    rows = [
        Card([
            section(ssid, state_txt, color="ok" if is_cur else "muted"),
            Row(19, [Label(app.tr("Güvenlik"), size="small", color="muted", weight=0.8),
                     Label(app.tr("Şifreli") if secured else app.tr("Açık ağ"), size="small", align="right", weight=1.2)]),
            Row(19, [Label(app.tr("Sinyal"), size="small", color="muted", weight=0.8),
                     Label(sig_txt, size="small", color="tertiary", align="right", weight=1.2)]),
        ], pad=10, gap=4),
    ]
    if saved or not secured:
        rows.append(Row(44, [Button(
            app.tr("Bağlan"),
            lambda: (app.back(), app.connect_wifi(ssid, None, flags)),
            "primary",
            icon="wifi",
        )]))
    if secured:
        rows.append(Row(44, [Button(
            app.tr("Şifre gir"),
            lambda: (app.back(), _open_wifi_connect(app, ssid, flags)),
            "card" if saved else "primary",
            icon="lock",
        )]))
    if saved:
        rows.append(Row(44, [Button(
            app.tr("Unut"),
            lambda: app.confirm(app.tr("%s ağı unutulsun mu?") % ssid, lambda: (app.back(), app.forget_wifi(ssid)), "danger"),
            "outline_danger",
            icon="close",
        )]))
    return rows


def display_page(app, arg):
    return [
        Card([
            section(app.tr("Parlaklık"), "%d%%" % app.display_brightness, color="text"),
            Row(44, [Button("%d%%" % p, lambda p=p: app.set_display_brightness(p),
                            "active" if app.display_brightness == p else "normal")
                     for p in BRIGHTNESS_STEPS]),
        ], pad=8, gap=6),
        Card([
            section(app.tr("Ekran uykusu")),
            Row(44, [Button(app.tr(lbl), lambda s=sec: app.set_display_sleep(s),
                            "active" if app.display_sleep_sec == sec else "normal")
                     for lbl, sec in SLEEP_TIMEOUTS]),
        ], pad=8, gap=6),
        Card([
            Row(44, [Button(
                app.tr("Baskıda uyku"),
                lambda: app.set_display_sleep_on_print(not app.display_sleep_on_print),
                "card",
                icon="print",
                align="left",
                toggle=bool(app.display_sleep_on_print),
            )]),
            Row(38, [Label(app.tr("Onay ve hata pencerelerinde ekran açık kalır."), size="small", color="tertiary")]),
        ], pad=8, gap=4),
        Row(44, [Button(app.tr("Ekranı şimdi uyut"), app.sleep_display, "normal", icon="power", align="left")]),
    ]


def sound_page(app, arg):
    method = app.beeper.method_name(app.state.settings)
    return [
        Card([section(app.tr("Ses yöntemi"), method, color="text")], pad=8, gap=2),
        Row(44, [Button(
            app.tr("Sesli uyarı"),
            lambda: app.set_beep_option("beep_enabled", not app.beep_enabled),
            "card",
            icon="info",
            align="left",
            toggle=bool(app.beep_enabled),
        )]),
        Row(44, [Button(
            app.tr("Baskı bitince"),
            app.when(app.beep_enabled, lambda: app.set_beep_option("beep_on_complete", not app.beep_on_complete)),
            "card",
            icon="check",
            align="left",
            toggle=bool(app.beep_on_complete),
        )]),
        Row(44, [Button(
            app.tr("Hata olunca"),
            app.when(app.beep_enabled, lambda: app.set_beep_option("beep_on_error", not app.beep_on_error)),
            "card",
            icon="error",
            align="left",
            toggle=bool(app.beep_on_error),
        )]),
        Row(44, [Button(
            app.tr("Onayda bip"),
            app.when(app.beep_enabled, lambda: app.set_beep_option("beep_on_confirm", not app.beep_on_confirm)),
            "card",
            icon="play",
            align="left",
            toggle=bool(app.beep_on_confirm),
        )]),
        Row(44, [Button(app.tr("Test bip"), lambda: app.trigger_beep("test", force=True), "primary", icon="play", align="left")]),
    ]
