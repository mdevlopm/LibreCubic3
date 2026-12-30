#!/bin/sh
# End-to-end verification suite for open-kobra build, SWU format, POSIX/BusyBox checks,
# power-loss recovery, LeviQ3 guard, and install/reinstall/uninstall lifecycle.

set -eu

PROJECT_ROOT=$(cd "$(dirname "$0")" && pwd)
PARENT_ROOT=$(dirname "$PROJECT_ROOT")
# refs/ lies only in the main checkout, not in a git worktree
REFS_ROOT="$PARENT_ROOT/refs"
[ -d "$REFS_ROOT" ] || REFS_ROOT="$(dirname "$(git -C "$PARENT_ROOT" rev-parse --path-format=absolute --git-common-dir 2>/dev/null)")/refs"
K3_SWU_PASSWORD="U2FsdGVkX19deTfqpXHZnB5GeyQ/dtlbHjkUnwgCi+w="

pass() {
    printf '  [OK] %s\n' "$1"
}

fail() {
    printf '  [FAIL] %s\n' "$1" >&2
    exit 1
}

has_lit() {
    awk -v t="$2" 'index($0, t) > 0 { f=1; exit } END { exit !f }' "$1"
}

has_line() {
    awk -v t="$2" '$0 == t { f=1; exit } END { exit !f }' "$1"
}

count_lit() {
    awk -v t="$2" 'index($0, t) > 0 { c++ } END { print c+0 }' "$1"
}

WORK=$(mktemp -d)
cleanup() {
    rm -rf "$WORK"
}
trap cleanup EXIT INT TERM

echo "1. Derleme testi (./build.sh)..."
"$PROJECT_ROOT/build.sh"

INSTALL_SWU="$PROJECT_ROOT/dist/install/aGVscF9zb3Nf/update.swu"
UNINSTALL_SWU="$PROJECT_ROOT/dist/uninstall/aGVscF9zb3Nf/update.swu"
[ -f "$INSTALL_SWU" ] || fail "Kurulum SWU bulunamadı: $INSTALL_SWU"
[ -f "$UNINSTALL_SWU" ] || fail "Kaldırma SWU bulunamadı: $UNINSTALL_SWU"
pass "Her iki SWU paketi üretildi"

echo "2. SWU açma, MD5 ve paket içeriği doğrulama..."
extract_swu() {
    SWU="$1"
    DEST="$2"
    mkdir -p "$DEST"
    unzip -q -P "$K3_SWU_PASSWORD" "$SWU" -d "$DEST"
    [ -f "$DEST/update_swu/setup.tar.gz" ] || fail "setup.tar.gz eksik: $SWU"
    [ -f "$DEST/update_swu/setup.tar.gz.md5" ] || fail "setup.tar.gz.md5 eksik: $SWU"
    # refs/Rinkhals/build/tools.sh:14 writes bare 32-hex digest via awk '{ print $1 }'
    ACTUAL_MD5=$(md5sum "$DEST/update_swu/setup.tar.gz" | awk '{print $1}')
    EXPECTED_MD5=$(tr -d ' \t\r\n' < "$DEST/update_swu/setup.tar.gz.md5")
    [ "$ACTUAL_MD5" = "$EXPECTED_MD5" ] || fail "MD5 uyuşmazlığı: $ACTUAL_MD5 != $EXPECTED_MD5"
    tar -xzf "$DEST/update_swu/setup.tar.gz" -C "$DEST/update_swu"
}

extract_swu "$INSTALL_SWU" "$WORK/unpack_install"
extract_swu "$UNINSTALL_SWU" "$WORK/unpack_uninstall"

for F in \
    "$WORK/unpack_install/update_swu/update.sh" \
    "$WORK/unpack_install/update_swu/VERSION" \
    "$WORK/unpack_install/update_swu/apps/kobra-screen/app.sh" \
    "$WORK/unpack_install/update_swu/apps/kobra-screen/app.json" \
    "$WORK/unpack_install/update_swu/apps/kobra-screen/kobra_screen/__main__.py" \
    "$WORK/unpack_install/update_swu/apps/ace-standalone/app.sh" \
    "$WORK/unpack_install/update_swu/apps/ace-standalone/app.json" \
    "$WORK/unpack_install/update_swu/apps/ace-standalone/server.py" \
    "$WORK/unpack_install/update_swu/apps/ace-standalone/acelink.py" \
    "$WORK/unpack_install/update_swu/apps/ace-standalone/web/index.html" \
    "$WORK/unpack_install/update_swu/apps/05-open-kobra-guard/app.sh" \
    "$WORK/unpack_install/update_swu/apps/05-open-kobra-guard/app.json" \
    "$WORK/unpack_install/update_swu/apps/05-open-kobra-guard/leviq3.py.md5" \
    "$WORK/unpack_install/update_swu/rescue/rescue.sh" \
    "$WORK/unpack_install/update_swu/rescue/manifests/K3_2.4.6.7.md5" \
    "$WORK/unpack_install/update_swu/config/open_kobra_homing.cfg" \
    "$WORK/unpack_install/update_swu/leviq3/leviq3.py" \
    "$WORK/unpack_install/update_swu/leviq3/leviq3.cfg" \
    "$WORK/unpack_uninstall/update_swu/update.sh" \
    "$WORK/unpack_uninstall/update_swu/VERSION"; do
    [ -f "$F" ] || fail "Paket içi dosya eksik: $F"
done

python3 - "$WORK/unpack_install/update_swu/setup.tar.gz" "$WORK/unpack_uninstall/update_swu/setup.tar.gz" <<'PY'
import sys, tarfile
for p in sys.argv[1:]:
    with tarfile.open(p, "r:gz") as tf:
        for m in tf.getmembers():
            assert m.uid == 0 and m.gid == 0, f"{p}: {m.name} uid={m.uid} gid={m.gid}"
PY
EXP_LEVIQ_MD5=$(md5sum "$PARENT_ROOT/leviq3-klipper/leviq3.py" | awk '{print $1}')
PACK_LEVIQ_MD5=$(tr -d ' \t\r\n' < "$WORK/unpack_install/update_swu/apps/05-open-kobra-guard/leviq3.py.md5")
[ "$EXP_LEVIQ_MD5" = "$PACK_LEVIQ_MD5" ] || fail "leviq3.py.md5 paket özeti uyuşmuyor: $PACK_LEVIQ_MD5 != $EXP_LEVIQ_MD5"
if awk '!/^[[:space:]]*#/ && index($0, "/userdata/") > 0 { f=1; exit } END { exit !f }' "$WORK/unpack_install/update_swu/leviq3/leviq3.cfg"; then
    fail "leviq3.cfg mutlak /userdata/ yolu içermemeli (B-07)"
fi
has_line "$WORK/unpack_install/update_swu/leviq3/leviq3.cfg" "state_file: /useremain/home/rinkhals/printer_data/config/leviq3_state.json" || fail "leviq3.cfg state_file Rinkhals kalıcı yolunu göstermeli (B-07)"

[ ! -e "$WORK/unpack_install/update_swu/apps/kobra-screen/.enabled" ] || fail "kobra-screen .enabled içermemeli"
[ ! -e "$WORK/unpack_install/update_swu/apps/ace-standalone/.enabled" ] || fail "ace-standalone .enabled içermemeli"
[ ! -e "$WORK/unpack_install/update_swu/apps/kobra-screen/fonts" ] || fail "kobra-screen/fonts pakete dahil edilmemeli"

LEAKED=$(find "$WORK/unpack_install/update_swu" \( \
    -name 'fonts' -o -name 'preview' -o -name '__pycache__' -o -name '*.pyc' \
    -o -name 'test_*.py' -o -name '*_test.py' -o -name 'fake_*.py' \
    -o -name 'make_preview.py' -o -name 'render_pil.py' -o -name 'README.md' \
\) | head -n 1 || true)
[ -z "$LEAKED" ] || fail "Pakette istenmeyen dosya/dizin sızdı: $LEAKED"

cmp -s "$WORK/unpack_install/update_swu/apps/ace-standalone/app.sh" "$PARENT_ROOT/ace-standalone/app.sh" || fail "Paket içi ace-standalone/app.sh güncel değil"
cmp -s "$WORK/unpack_install/update_swu/apps/ace-standalone/app.json" "$PARENT_ROOT/ace-standalone/app.json" || fail "Paket içi ace-standalone/app.json güncel değil"
cmp -s "$WORK/unpack_install/update_swu/apps/kobra-screen/app.json" "$PARENT_ROOT/kobra-screen/app.json" || fail "Paket içi kobra-screen/app.json güncel değil"
CURRENT_PKG_VER=$(tr -d ' \t\r\n' < "$PROJECT_ROOT/VERSION")
[ "$(sed -n 's/.*"version"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' "$WORK/unpack_install/update_swu/apps/kobra-screen/app.json" | head -n 1)" = "$CURRENT_PKG_VER" ] || fail "Paket içi kobra-screen/app.json sürümü VERSION ($CURRENT_PKG_VER) ile eşleşmiyor"
[ "$(sed -n 's/.*"version"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' "$WORK/unpack_install/update_swu/apps/ace-standalone/app.json" | head -n 1)" = "$CURRENT_PKG_VER" ] || fail "Paket içi ace-standalone/app.json sürümü VERSION ($CURRENT_PKG_VER) ile eşleşmiyor"
[ "$(sed -n 's/.*"version"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' "$WORK/unpack_install/update_swu/apps/05-open-kobra-guard/app.json" | head -n 1)" = "$CURRENT_PKG_VER" ] || fail "Paket içi 05-open-kobra-guard/app.json sürümü VERSION ($CURRENT_PKG_VER) ile eşleşmiyor"
cmp -s "$WORK/unpack_install/update_swu/leviq3/leviq3.py" "$PARENT_ROOT/leviq3-klipper/leviq3.py" || fail "Paket içi leviq3.py güncel değil"
cmp -s "$WORK/unpack_install/update_swu/leviq3/leviq3.cfg" "$PARENT_ROOT/leviq3-klipper/leviq3.cfg" || fail "Paket içi leviq3.cfg güncel değil"
cmp -s "$WORK/unpack_install/update_swu/config/open_kobra_homing.cfg" "$PROJECT_ROOT/config/open_kobra_homing.cfg" || fail "Paket içi open_kobra_homing.cfg güncel değil"
# Klipper cuts a value at " #" (inline comment), so a Jinja comment "{# ... #}" is left
# unclosed and the macro template fails to load: Klipper does not start
if grep -n '{#' "$PROJECT_ROOT/config/open_kobra_homing.cfg"; then
    fail "open_kobra_homing.cfg: Jinja yorumu ({# #}) Klipper'da açılışı bozar, '#' satır yorumu kullanın"
fi
pass "Kurulum ve kaldırma SWU paketleri K3 parolasıyla açıldı, içerikler doğrulandı"

# real tree (if packaged) must be byte-identical to the dist package
if [ -d "$WORK/unpack_install/update_swu/ace-driver" ]; then
    for RF in "$WORK/unpack_install/update_swu/ace-driver/klippy/extras/ace"/*.py; do
        [ -f "$RF" ] || continue
        cmp -s "$RF" "$PARENT_ROOT/ace-driver/klippy/extras/ace/$(basename "$RF")" || fail "dist paketindeki ace/$(basename "$RF") gerçek ace-driver ile aynı değil"
    done
    cmp -s "$WORK/unpack_install/update_swu/ace-driver/klippy/extras/temperature_ace.py" "$PARENT_ROOT/ace-driver/klippy/extras/temperature_ace.py" || fail "dist paketindeki temperature_ace.py gerçek ace-driver ile aynı değil"
else
    echo "  [INFO] dist paketinde ace-driver yok (ace-driver/ eksik ya da derleme uyarı verip atladı)"
fi

# Steps 4-19 exercise installer/rescue logic with a package built WITHOUT the (possibly still changing) real
# ace-driver tree; the ACE step has its own tests (20) that use a fake tree. dist/ keeps the normal build.
NOACE_DIST="$WORK/dist_noace"
OPEN_KOBRA_ACE_DRIVER_SRC="$WORK/no_such_ace_driver" OPEN_KOBRA_DIST_DIR="$NOACE_DIST" "$PROJECT_ROOT/build.sh" >/dev/null 2>&1 || fail "Sürücüsüz paket derlenemedi"
INSTALL_SWU="$NOACE_DIST/install/aGVscF9zb3Nf/update.swu"
UNINSTALL_SWU="$NOACE_DIST/uninstall/aGVscF9zb3Nf/update.swu"

cat > "$WORK/posix_scan.py" <<'PY'
import re
import sys

CHECKS = [
    ("bash shebang", re.compile(r"^#!.*\bbash\b")),
    ("[[ ... ]] bashism", re.compile(r"(^|[ \t;|&(])\[\[[ \t]")),
    ("<<< here-string", re.compile(r"<<<")),
    ("process substitution", re.compile(r"[<>]\(")),
    ("declare/typeset bashism", re.compile(r"(^|[ \t;|&])(declare|typeset)\b")),
    ("function keyword", re.compile(r"(^|[ \t;|&])function[ \t]+[A-Za-z_]")),
    ("source keyword (use '.')", re.compile(r"(^|[ \t;|&])source[ \t]+")),
    ("'==' inside [ ] (use '=')", re.compile(r"\[[^\]]*[ \t]==[ \t][^\]]*\]")),
    ("echo -e (use printf)", re.compile(r"(^|[ \t;|&])echo[ \t]+-[neE]*e")),
    ("brace sequence {a..b}", re.compile(r"\{[0-9a-zA-Z]+\.\.[0-9a-zA-Z]+\}")),
    ("GNU cp -a / --long", re.compile(r"(^|[ \t;|&])cp[ \t]+(-[a-zA-Z]*a|--)")),
    ("GNU sed -i / --long", re.compile(r"(^|[ \t;|&])sed[ \t]+(-[a-zA-Z]*i|--)")),
    ("GNU grep -P / -F / -x / --long", re.compile(r"(^|[ \t;|&])grep[ \t]+(-[a-zA-Z]*[PFx]|--)")),
    ("local keyword", re.compile(r"(^|[ \t;|&])local[ \t]+")),
    ("${var//pattern} (bash)", re.compile(r"\$\{[A-Za-z_][A-Za-z0-9_]*//")),
    ("${var:offset} substring (bash)", re.compile(r"\$\{[A-Za-z_][A-Za-z0-9_]*:[0-9]")),
    ("${var^^} / ${var,,} (bash)", re.compile(r"\$\{[A-Za-z_][A-Za-z0-9_]*(\^\^|,,)")),
    ("${!var} indirection (bash)", re.compile(r"\$\{![A-Za-z_]")),
    ("array syntax [@] / =( (bash)", re.compile(r"\[@\]|\[\*\]|[A-Za-z_][A-Za-z0-9_]*=\(")),
    ("var+= (bash)", re.compile(r"[A-Za-z_][A-Za-z0-9_]*\+=")),
    ("&> / |& redirection (bash)", re.compile(r"(^|[ \t;|])&>|\|&")),
    ("$'...' quoting (bash)", re.compile(r"\$'")),
    ("(( )) arithmetic command (bash)", re.compile(r"(^|[;&|{ \t])\(\([^(]")),
    ("[ -v var ] (bash)", re.compile(r"\[[ \t]+-v[ \t]")),
    ("read -p/-a/-s/-n/-t (not POSIX)", re.compile(r"(^|[ \t;|&])read[ \t]+-[a-zA-Z]*[pasnt]")),
    ("$RANDOM/$SECONDS/$BASH*/$OSTYPE/$EUID/$PIPESTATUS (bash)", re.compile(r"\$\{?(RANDOM|SECONDS|BASH[A-Z_]*|OSTYPE|EUID|PIPESTATUS)\b")),
    ("let / select / pushd / popd / shopt / mapfile / readarray / disown", re.compile(r"(^|[ \t;|&])(let|select|pushd|popd|shopt|mapfile|readarray|disown)[ \t]")),
    ("brace expansion {a,b}", re.compile(r"[ \t=/]\{[A-Za-z0-9_.-]+,[A-Za-z0-9_.,-]+\}")),
    ("printf -v / %q (bash)", re.compile(r"printf[ \t]+-v[ \t]|printf[^|;&]*%q")),
    ("test ==/=~ (bash)", re.compile(r"[ \t]=~[ \t]")),
]

errors = []
for path in sys.argv[1:]:
    with open(path, "r", encoding="utf-8") as fh:
        lines = fh.readlines()
    if not lines or not lines[0].startswith("#!/bin/sh"):
        errors.append(f"{path}:1: missing '#!/bin/sh' shebang")
    in_heredoc = False
    heredoc_end = ""
    for lineno, raw in enumerate(lines, 1):
        line = raw.rstrip("\n")
        if in_heredoc:
            if line.strip() == heredoc_end:
                in_heredoc = False
            continue
        m_hd = re.search(r"<<-?\s*['\"]?([A-Za-z_][A-Za-z0-9_]*)['\"]?", line)
        if m_hd and m_hd.group(1) in ("PY", "EOF"):
            in_heredoc = True
            heredoc_end = m_hd.group(1)
            continue
        stripped = line.lstrip()
        if stripped.startswith("#") and lineno > 1:
            continue
        for label, pat in CHECKS:
            if pat.search(line):
                errors.append(f"{path}:{lineno}: {label}: {stripped}")

if errors:
    for err in errors:
        print(err, file=sys.stderr)
    sys.exit(1)
PY

echo "3. open-kobra kabuk betikleri sözdizimi, POSIX/BusyBox ve shellcheck denetimi..."
find "$PROJECT_ROOT" "$WORK/unpack_install/update_swu" "$WORK/unpack_uninstall/update_swu" -name '*.sh' -type f | sort > "$WORK/sh_files.list"
while IFS= read -r SH; do
    [ -z "$SH" ] && continue
    sh -n "$SH" || fail "sh -n başarısız: $SH"
    if command -v busybox >/dev/null 2>&1; then
        busybox sh -n "$SH" || fail "busybox sh -n başarısız: $SH"
    fi
done < "$WORK/sh_files.list"
pass "Tüm kabuk betikleri sh -n kontrolünden geçti"

python3 "$WORK/posix_scan.py" \
    "$PROJECT_ROOT/build.sh" \
    "$PROJECT_ROOT/test.sh" \
    "$PROJECT_ROOT/apps/05-open-kobra-guard/app.sh" \
    "$PROJECT_ROOT/rescue/rescue.sh" \
    "$PROJECT_ROOT/swu/install/update.sh" \
    "$PROJECT_ROOT/swu/uninstall/update.sh" \
    "$PROJECT_ROOT/bundle/update.sh" \
    "$PROJECT_ROOT/bundle/run.sh" \
    "$PROJECT_ROOT/build_bundle.sh" \
    "$PROJECT_ROOT/test_bundle.sh" \
    "$WORK/unpack_install/update_swu/apps/ace-standalone/app.sh" || fail "open-kobra POSIX/BusyBox taraması başarısız"
pass "open-kobra ve ace-standalone POSIX / BusyBox uyumluluk taraması geçti"

if command -v shellcheck >/dev/null 2>&1; then
    for SH in \
        "$PROJECT_ROOT/build.sh" \
        "$PROJECT_ROOT/test.sh" \
        "$PROJECT_ROOT/apps/05-open-kobra-guard/app.sh" \
        "$PROJECT_ROOT/rescue/rescue.sh" \
        "$WORK/unpack_install/update_swu/apps/ace-standalone/app.sh" \
        "$PROJECT_ROOT/swu/install/update.sh" \
        "$PROJECT_ROOT/swu/uninstall/update.sh" \
        "$PROJECT_ROOT/bundle/update.sh" \
        "$PROJECT_ROOT/bundle/run.sh" \
        "$PROJECT_ROOT/build_bundle.sh" \
        "$PROJECT_ROOT/test_bundle.sh"; do
        shellcheck -S warning -e SC1090 "$SH" || fail "shellcheck başarısız: $SH"
    done
    pass "shellcheck kontrolü geçti"
else
    echo "  [INFO] shellcheck ve busybox kurulu değil; sh -n ve statik POSIX/BusyBox taraması çalıştırıldı"
fi

make_fake_root() {
    R="$1"
    WITH_PRINTER_CFG="${2:-1}"
    rm -rf "$R"
    mkdir -p \
        "$R/userdata/app/gk/config" \
        "$R/useremain/rinkhals/20250409_01/home/rinkhals/apps" \
        "$R/useremain/home/rinkhals/apps/vanilla-klipper/klippy/extras" \
        "$R/useremain/home/rinkhals/apps/40-moonraker" \
        "$R/useremain/home/rinkhals/printer_data/config" \
        "$R/tmp/rinkhals" \
        "$R/mnt/udisk/aGVscF9zb3Nf"

    printf '{"modelId": "20024"}\n' > "$R/userdata/app/gk/config/api.cfg"
    printf '# stock printer.cfg sentinel\n[printer]\nkinematics: cartesian\n' > "$R/userdata/app/gk/printer.cfg"
    printf '20250409_01\n' > "$R/useremain/rinkhals/.version"
    cat > "$R/useremain/rinkhals/20250409_01/tools.sh" <<'EOF'
#!/bin/sh
APP_STATUS_STARTED=started
APP_STATUS_STOPPED=stopped
report_status() {
    echo "Status: $1"
    echo "PIDs: $2"
    echo "Log: $3"
}
EOF
    printf '#!/bin/sh\n' > "$R/useremain/rinkhals/20250409_01/start.sh"
    ln -s "20250409_01" "$R/useremain/rinkhals/.current"

    printf '#!/bin/sh\n' > "$R/useremain/home/rinkhals/apps/vanilla-klipper/app.sh"
    printf '# klipper\n' > "$R/useremain/home/rinkhals/apps/vanilla-klipper/klippy/klippy.py"
    printf '# probe_ks1\n' > "$R/useremain/home/rinkhals/apps/vanilla-klipper/klippy/extras/probe_ks1.py"
    printf '#!/bin/sh\n' > "$R/useremain/home/rinkhals/apps/40-moonraker/app.sh"

    cat > "$R/useremain/home/rinkhals/apps/vanilla-klipper/printer.klipper_K3.cfg" <<'EOF'
[printer]
kinematics: cartesian
max_velocity: 300
max_accel: 5000
max_z_velocity: 15

[extruder]
max_temp: 260
min_extrude_temp: 170

[heater_bed]
max_temp: 110

#*# <---------------------- SAVE_CONFIG ---------------------->
#*# DO NOT EDIT THIS BLOCK OR BELOW.
#*#
#*# [probe]
#*# z_offset = 1.250
EOF

    if [ "$WITH_PRINTER_CFG" = "1" ]; then
        cp "$R/useremain/home/rinkhals/apps/vanilla-klipper/printer.klipper_K3.cfg" \
           "$R/useremain/home/rinkhals/printer_data/config/printer.klipper.cfg"
    fi
}

run_swu_on_fake_root() {
    SWU="$1"
    R="$2"
    rm -rf "$R/useremain/update_swu"
    unzip -q -P "$K3_SWU_PASSWORD" "$SWU" -d "$R/useremain"
    tar -xzf "$R/useremain/update_swu/setup.tar.gz" -C "$R/useremain/update_swu"
    chmod +x "$R/useremain/update_swu/update.sh"
    OPEN_KOBRA_ROOT="$R" "$R/useremain/update_swu/update.sh"
}

echo "4. Ön koşul kontrolleri (hatalı ve sayısal JSON modelId durumları)..."
BAD1="$WORK/bad_no_rinkhals"
make_fake_root "$BAD1"
rm -rf "$BAD1/useremain/rinkhals"
if run_swu_on_fake_root "$INSTALL_SWU" "$BAD1" >/dev/null 2>&1; then
    fail "Rinkhals yokken kurulum başarısız olmalıydı"
fi
[ ! -d "$BAD1/useremain/rinkhals" ] || fail "Rinkhals yokken /useremain/rinkhals oluşturulmamalıydı"
[ ! -d "$BAD1/useremain/bak" ] || fail "Ön koşul hatasında yedek dizini oluşturulmamalıydı"
[ -f "$BAD1/mnt/udisk/aGVscF9zb3Nf/open-kobra-install.log" ] || fail "USB günlüğü yazılmalıydı"

BAD2="$WORK/bad_wrong_model_str"
make_fake_root "$BAD2"
printf '{"modelId": "20025"}\n' > "$BAD2/userdata/app/gk/config/api.cfg"
cp "$BAD2/useremain/home/rinkhals/printer_data/config/printer.klipper.cfg" "$WORK/orig_bad2.cfg"
if run_swu_on_fake_root "$INSTALL_SWU" "$BAD2" >/dev/null 2>&1; then
    fail "Yanlış string modelde kurulum başarısız olmalıydı"
fi
cmp -s "$BAD2/useremain/home/rinkhals/printer_data/config/printer.klipper.cfg" "$WORK/orig_bad2.cfg" || fail "Yanlış modelde cfg değişmemeliydi"

BAD2_NUM="$WORK/bad_wrong_model_num"
make_fake_root "$BAD2_NUM"
printf '{"modelId": 20025}\n' > "$BAD2_NUM/userdata/app/gk/config/api.cfg"
if run_swu_on_fake_root "$INSTALL_SWU" "$BAD2_NUM" >/dev/null 2>&1; then
    fail "Yanlış sayısal modelId (20025) reddedilmeliydi"
fi

GOOD_NUM="$WORK/good_num_model"
make_fake_root "$GOOD_NUM"
printf '{"modelId": 20024}\n' > "$GOOD_NUM/userdata/app/gk/config/api.cfg"
run_swu_on_fake_root "$INSTALL_SWU" "$GOOD_NUM" >/dev/null || fail "Tırnaksız sayısal modelId (20024) kabul edilmeliydi"

BAD3="$WORK/bad_no_vklipper"
make_fake_root "$BAD3"
rm -rf "$BAD3/useremain/home/rinkhals/apps/vanilla-klipper"
if run_swu_on_fake_root "$INSTALL_SWU" "$BAD3" >/dev/null 2>&1; then
    fail "vanilla-klipper yokken kurulum başarısız olmalıydı"
fi

BAD4="$WORK/bad_no_moonraker"
make_fake_root "$BAD4"
rm -rf "$BAD4/useremain/home/rinkhals/apps/40-moonraker"
if run_swu_on_fake_root "$INSTALL_SWU" "$BAD4" >/dev/null 2>&1; then
    fail "Moonraker yokken kurulum başarısız olmalıydı"
fi
pass "Tüm ön koşul reddetme ve tırnaksız modelId=20024 testleri geçti"

echo "5. Hata anında geri alma (rollback) testi..."
RB="$WORK/rollback_root"
make_fake_root "$RB"
cp "$RB/useremain/home/rinkhals/printer_data/config/printer.klipper.cfg" "$WORK/orig_rb.cfg"
if OPEN_KOBRA_FAIL_AT=config_edit run_swu_on_fake_root "$INSTALL_SWU" "$RB" >/dev/null 2>&1; then
    fail "Simüle edilen config_edit hatası başarısız olmalıydı"
fi
for ABSENT in \
    "$RB/useremain/home/rinkhals/apps/kobra-screen" \
    "$RB/useremain/home/rinkhals/apps/ace-standalone" \
    "$RB/useremain/home/rinkhals/apps/05-open-kobra-guard" \
    "$RB/useremain/home/rinkhals/open-kobra" \
    "$RB/useremain/home/rinkhals/apps/vanilla-klipper/klippy/extras/leviq3.py" \
    "$RB/useremain/home/rinkhals/printer_data/config/leviq3.cfg" \
    "$RB/useremain/home/rinkhals/printer_data/config/open_kobra_homing.cfg" \
    "$RB/useremain/home/rinkhals/printer_data/config/open_kobra_limits.cfg" \
    "$RB/useremain/home/rinkhals/.open-kobra-version" \
    "$RB/useremain/bak/open-kobra-baseline"; do
    [ ! -e "$ABSENT" ] || fail "Rollback temizlemedi: $ABSENT"
done
cmp -s "$RB/useremain/home/rinkhals/printer_data/config/printer.klipper.cfg" "$WORK/orig_rb.cfg" || fail "Rollback printer.klipper.cfg'yi geri yüklemedi"
pass "Yarıda hata durumunda tam geri alma doğrulandı"

echo "6. Şablondan oluşturma (CFG_FROM_TEMPLATE=1) ve yanlış printer.cfg'ye dokunmama testi..."
TPL="$WORK/template_root"
make_fake_root "$TPL" 0
printf '# DO NOT TOUCH printer.cfg\n[printer]\nkinematics: corexy\n' > "$TPL/useremain/home/rinkhals/printer_data/config/printer.cfg"
cp "$TPL/useremain/home/rinkhals/printer_data/config/printer.cfg" "$WORK/orig_printer_cfg"

run_swu_on_fake_root "$INSTALL_SWU" "$TPL" >/dev/null
cmp -s "$TPL/useremain/home/rinkhals/printer_data/config/printer.cfg" "$WORK/orig_printer_cfg" || fail "vanilla-klipper okumadığı printer.cfg dosyasını yamalamamalıydı"
[ -s "$TPL/useremain/home/rinkhals/printer_data/config/printer.klipper.cfg" ] || fail "Şablondan printer.klipper.cfg oluşturulmalıydı"
has_lit "$TPL/useremain/home/rinkhals/printer_data/config/printer.klipper.cfg" "[include leviq3.cfg]" || fail "Şablondan oluşturulan printer.klipper.cfg include içermiyor"
has_lit "$TPL/useremain/home/rinkhals/printer_data/config/printer.klipper.cfg" "[include open_kobra_homing.cfg]" || fail "Şablondan oluşturulan printer.klipper.cfg homing include içermiyor"

# User adds calibration after install; uninstall MUST preserve printer.klipper.cfg and user additions!
printf '\n[gcode_macro USER_AFTER_TPL]\ngcode: M117 OK\n' >> "$TPL/useremain/home/rinkhals/printer_data/config/printer.klipper.cfg"
run_swu_on_fake_root "$UNINSTALL_SWU" "$TPL" >/dev/null
[ -f "$TPL/useremain/home/rinkhals/printer_data/config/printer.klipper.cfg" ] || fail "Şablondan oluşturulan printer.klipper.cfg kaldırmada silinmemeliydi!"
has_lit "$TPL/useremain/home/rinkhals/printer_data/config/printer.klipper.cfg" "USER_AFTER_TPL" || fail "Kaldırma sonrası kullanıcı makrosu silindi!"
if has_lit "$TPL/useremain/home/rinkhals/printer_data/config/printer.klipper.cfg" "# open-kobra/begin"; then
    fail "Kaldırma sonrasında open-kobra bloğu kalmış!"
fi
cmp -s "$TPL/useremain/home/rinkhals/printer_data/config/printer.cfg" "$WORK/orig_printer_cfg" || fail "Kaldırma sonrası printer.cfg değişmiş!"
pass "Şablondan oluşturma, yanlış printer.cfg koruması ve kaldırmada printer.klipper.cfg korunması geçti"

echo "7. Uçtan uca yaşam döngüsü (SAVE_CONFIG koruma, config.json, budama, leviq3 bekçisi)..."
E2E="$WORK/e2e_root"
make_fake_root "$E2E"
cp "$E2E/userdata/app/gk/printer.cfg" "$WORK/orig_stock_cfg"

# 7a. First install
run_swu_on_fake_root "$INSTALL_SWU" "$E2E" >/dev/null

[ -x "$E2E/useremain/home/rinkhals/apps/kobra-screen/app.sh" ] || fail "kobra-screen app.sh eksik"
[ -x "$E2E/useremain/home/rinkhals/apps/ace-standalone/app.sh" ] || fail "ace-standalone app.sh eksik"
[ -x "$E2E/useremain/home/rinkhals/apps/05-open-kobra-guard/app.sh" ] || fail "05-open-kobra-guard app.sh eksik"
[ ! -e "$E2E/useremain/home/rinkhals/apps/kobra-screen/.enabled" ] || fail "kobra-screen otomatik etkinleştirilmemeli"
[ ! -e "$E2E/useremain/home/rinkhals/apps/ace-standalone/.enabled" ] || fail "ace-standalone otomatik etkinleştirilmemeli"
[ -e "$E2E/useremain/home/rinkhals/apps/05-open-kobra-guard/.enabled" ] || fail "05-open-kobra-guard açılış bekçisi olarak etkin kurulmalıydı"
[ ! -e "$E2E/useremain/home/rinkhals/apps/kobra-screen/fonts" ] || fail "Kurulan kobra-screen fonts dizini içermemeli"
[ -f "$E2E/useremain/home/rinkhals/open-kobra/leviq3.py" ] || fail "Kalıcı open-kobra/leviq3.py eksik"
[ -f "$E2E/useremain/home/rinkhals/open-kobra/leviq3.cfg" ] || fail "Kalıcı open-kobra/leviq3.cfg eksik"
[ -f "$E2E/useremain/home/rinkhals/open-kobra/open_kobra_homing.cfg" ] || fail "Kalıcı open-kobra/open_kobra_homing.cfg eksik"
[ -f "$E2E/useremain/home/rinkhals/printer_data/config/open_kobra_homing.cfg" ] || fail "Kurulan open_kobra_homing.cfg eksik"
[ -x "$E2E/useremain/home/rinkhals/open-kobra/restore-leviq3.sh" ] || fail "restore-leviq3.sh eksik"
[ ! -e "$E2E/useremain/update_swu" ] || fail "update_swu temizlenmeliydi"

# Verify Rinkhals sort -uV places 05-open-kobra-guard strictly BEFORE vanilla-klipper
FIRST_POS=$(printf '25-mainsail\n40-moonraker\nace-standalone\nkobra-screen\nvanilla-klipper\n05-open-kobra-guard\n' | sort -uV | awk '/05-open-kobra-guard/{print NR}')
VK_POS=$(printf '25-mainsail\n40-moonraker\nace-standalone\nkobra-screen\nvanilla-klipper\n05-open-kobra-guard\n' | sort -uV | awk '/vanilla-klipper/{print NR}')
[ "$FIRST_POS" -lt "$VK_POS" ] || fail "sort -uV sırası 05-open-kobra-guard'ı vanilla-klipper önüne koymadı"

# Verify guard app.sh version / status / stop / self-healing / fail-safe disable
GUARD_SH="$E2E/useremain/home/rinkhals/apps/05-open-kobra-guard/app.sh"
[ "$(OPEN_KOBRA_ROOT="$E2E" "$GUARD_SH" version)" = "$(tr -d ' \t\r\n' < "$PROJECT_ROOT/VERSION")" ] || fail "Guard version çıktısı beklenenden farklı"
OPEN_KOBRA_ROOT="$E2E" "$GUARD_SH" status > "$WORK/guard_status.txt"
has_lit "$WORK/guard_status.txt" "Status: stopped" || fail "Guard status raporu hatalı"

# Scenario 7a-1: vanilla-klipper update wipes leviq3.py -> guard start restores it before Klipper boots
rm -f "$E2E/useremain/home/rinkhals/apps/vanilla-klipper/klippy/extras/leviq3.py"
OPEN_KOBRA_ROOT="$E2E" "$GUARD_SH" start
cmp -s "$E2E/useremain/home/rinkhals/apps/vanilla-klipper/klippy/extras/leviq3.py" "$PARENT_ROOT/leviq3-klipper/leviq3.py" || fail "Guard leviq3.py'yi geri yüklemedi"
has_line "$E2E/useremain/home/rinkhals/printer_data/config/printer.klipper.cfg" "[include leviq3.cfg]" || fail "leviq3.cfg include satırı aktif kalmalıydı"

# Scenario 7a-1b: corrupted/half-written non-empty leviq3.py -> guard detects MD5 mismatch and restores atomically (B-04)
printf '# half-written leviq3\n' > "$E2E/useremain/home/rinkhals/apps/vanilla-klipper/klippy/extras/leviq3.py"
OPEN_KOBRA_ROOT="$E2E" "$GUARD_SH" start
cmp -s "$E2E/useremain/home/rinkhals/apps/vanilla-klipper/klippy/extras/leviq3.py" "$PARENT_ROOT/leviq3-klipper/leviq3.py" || fail "Guard bozuk/yarım leviq3.py'yi MD5 ile yakalayıp geri yüklemedi"
[ ! -e "$E2E/useremain/home/rinkhals/apps/vanilla-klipper/klippy/extras/leviq3.py.openkobra.guard.tmp" ] || fail "Guard geçici dosyası kaldı"

# Scenario 7a-1c: missing or corrupt open_kobra_homing.cfg -> guard restores it atomically (H-04)
rm -f "$E2E/useremain/home/rinkhals/printer_data/config/open_kobra_homing.cfg"
OPEN_KOBRA_ROOT="$E2E" "$GUARD_SH" start
cmp -s "$E2E/useremain/home/rinkhals/printer_data/config/open_kobra_homing.cfg" "$PROJECT_ROOT/config/open_kobra_homing.cfg" || fail "Guard silinen open_kobra_homing.cfg'yi geri yüklemedi"
has_line "$E2E/useremain/home/rinkhals/printer_data/config/printer.klipper.cfg" "[include open_kobra_homing.cfg]" || fail "open_kobra_homing.cfg include satırı aktif kalmalıydı"

# Scenario 7a-2: target corrupt/missing and copy fails -> guard disables [include leviq3.cfg], [include open_kobra_homing.cfg], AND [leviq3] in open_kobra_limits.cfg (A2-01, B-04, H-04)
cat > "$E2E/useremain/home/rinkhals/printer_data/config/open_kobra_limits.cfg" <<'EOF'
[extruder]
max_temp: 295

[leviq3]
max_auto_travel: 3.0
noise_diff: 3000

[ace]
max_temp: 55
EOF
printf '# half-written leviq3\n' > "$E2E/useremain/home/rinkhals/apps/vanilla-klipper/klippy/extras/leviq3.py"
rm -f "$E2E/useremain/home/rinkhals/printer_data/config/open_kobra_homing.cfg"
OPEN_KOBRA_GUARD_FAIL_COPY=1 OPEN_KOBRA_ROOT="$E2E" "$GUARD_SH" start
if awk '/^[[:space:]]*\[include[[:space:]]+leviq3\.cfg\][[:space:]]*$/ { f=1; exit } END { exit !f }' "$E2E/useremain/home/rinkhals/printer_data/config/printer.klipper.cfg"; then
    fail "Kopyalama başarısızlığında [include leviq3.cfg] devre dışı bırakılmalıydı!"
fi
if awk '/^[[:space:]]*\[include[[:space:]]+open_kobra_homing\.cfg\][[:space:]]*$/ { f=1; exit } END { exit !f }' "$E2E/useremain/home/rinkhals/printer_data/config/printer.klipper.cfg"; then
    fail "Kopyalama başarısızlığında [include open_kobra_homing.cfg] devre dışı bırakılmalıydı (H-04)!"
fi
has_lit "$E2E/useremain/home/rinkhals/printer_data/config/printer.klipper.cfg" "open-kobra/guard-disabled" || fail "Devre dışı işareti yazılmadı"
has_lit "$E2E/useremain/home/rinkhals/printer_data/config/open_kobra_limits.cfg" "open-kobra/guard-disabled-leviq3" || fail "open_kobra_limits.cfg içindeki [leviq3] kapatılmadı (A2-01)"
[ -f "$E2E/useremain/home/rinkhals/open-kobra/printer.klipper.cfg.guard.bak" ] || fail "Guard düzenleme öncesi .guard.bak almadı"
python3 - "$E2E/useremain/home/rinkhals/printer_data/config/open_kobra_limits.cfg" "${KLIPPER_SRC:-$REFS_ROOT/klipper}/klippy" "$E2E/useremain/home/rinkhals/printer_data/config/printer.klipper.cfg" <<'PY'
import configparser, sys
cp = configparser.RawConfigParser(strict=False, inline_comment_prefixes=(";", "#"))
cp.read(sys.argv[1], encoding="utf-8")
assert cp.has_section("extruder") and cp.getint("extruder", "max_temp") == 295
assert cp.has_section("ace") and cp.getint("ace", "max_temp") == 55
assert not cp.has_section("leviq3"), "[leviq3] still active in open_kobra_limits.cfg!"
import os
if os.path.isdir(sys.argv[2]):  # the Klipper parser check needs a Klipper checkout
    sys.path.insert(0, sys.argv[2])
    import configfile
    cfgrdr = configfile.ConfigFileReader()
    fc = cfgrdr.build_fileconfig_with_includes(open(sys.argv[3], encoding="utf-8").read(), sys.argv[3])
    assert not fc.has_section("leviq3")
    assert not fc.has_section("gcode_macro G28")
PY

# Scenario 7a-3: guard restores leviq3.py & open_kobra_homing.cfg on next boot and re-enables includes AND [leviq3] limits
OPEN_KOBRA_ROOT="$E2E" "$GUARD_SH" start
cmp -s "$E2E/useremain/home/rinkhals/apps/vanilla-klipper/klippy/extras/leviq3.py" "$PARENT_ROOT/leviq3-klipper/leviq3.py" || fail "Guard iyileştirmede leviq3.py geri gelmedi"
cmp -s "$E2E/useremain/home/rinkhals/printer_data/config/open_kobra_homing.cfg" "$PROJECT_ROOT/config/open_kobra_homing.cfg" || fail "Guard iyileştirmede open_kobra_homing.cfg geri gelmedi"
has_line "$E2E/useremain/home/rinkhals/printer_data/config/printer.klipper.cfg" "[include leviq3.cfg]" || fail "Guard [include leviq3.cfg] satırını yeniden etkinleştirmeliydi"
has_line "$E2E/useremain/home/rinkhals/printer_data/config/printer.klipper.cfg" "[include open_kobra_homing.cfg]" || fail "Guard [include open_kobra_homing.cfg] satırını yeniden etkinleştirmeliydi (H-04)"
python3 - "$E2E/useremain/home/rinkhals/printer_data/config/open_kobra_limits.cfg" <<'PY'
import configparser, sys
cp = configparser.RawConfigParser(strict=False, inline_comment_prefixes=(";", "#"))
cp.read(sys.argv[1], encoding="utf-8")
assert cp.has_section("leviq3"), "[leviq3] was not re-enabled!"
assert cp.getfloat("leviq3", "max_auto_travel") == 3.0
assert cp.getint("leviq3", "noise_diff") == 3000
PY

# Scenario 7a-3b: hotfixed leviq3.py whose new MD5 is only in the persistent open-kobra/leviq3.py.md5 (the guard's
# own copy still holds the installed one) -> guard keeps it and the include, instead of disabling LeviQ every boot
HOTFIX_PY="$E2E/useremain/home/rinkhals/apps/vanilla-klipper/klippy/extras/leviq3.py"
HOTFIX_STATE="$E2E/useremain/home/rinkhals/open-kobra"
cp -p "$HOTFIX_STATE/leviq3.py" "$WORK/leviq3.py.before_hotfix"
cp -p "$HOTFIX_STATE/leviq3.py.md5" "$WORK/leviq3.py.md5.before_hotfix"
printf '\n# hotfix\n' >> "$HOTFIX_PY"
cp -p "$HOTFIX_PY" "$HOTFIX_STATE/leviq3.py"
md5sum "$HOTFIX_PY" | awk '{print $1}' > "$HOTFIX_STATE/leviq3.py.md5"
OPEN_KOBRA_ROOT="$E2E" "$GUARD_SH" start
[ "$(tail -n 1 "$HOTFIX_PY")" = "# hotfix" ] || fail "Guard kalıcı MD5 ile eşleşen düzeltilmiş leviq3.py'yi değiştirmemeliydi"
has_line "$E2E/useremain/home/rinkhals/printer_data/config/printer.klipper.cfg" "[include leviq3.cfg]" || fail "Kalıcı MD5 ile eşleşen leviq3.py için [include leviq3.cfg] açık kalmalıydı"
cp -p "$WORK/leviq3.py.before_hotfix" "$HOTFIX_STATE/leviq3.py"
cp -p "$WORK/leviq3.py.md5.before_hotfix" "$HOTFIX_STATE/leviq3.py.md5"
cp -p "$WORK/leviq3.py.before_hotfix" "$HOTFIX_PY"

# Scenario 7a-4: guard internal timeout/failure always exits 0, logs, and runs _guard_main ONLY ONCE (B-03, Y2-01)
OPEN_KOBRA_GUARD_TRACE_FILE="$WORK/guard_trace.log" \
    OPEN_KOBRA_GUARD_TIMEOUT=1 OPEN_KOBRA_GUARD_TEST_SLEEP=3 OPEN_KOBRA_ROOT="$E2E" "$GUARD_SH" start || fail "Bekçi zaman aşımında bile 0 dönmeliydi"
has_lit "$E2E/tmp/rinkhals/app-05-open-kobra-guard.log" "zaman asimi" || fail "Bekçi zaman aşımı günlüğe yazılmadı"
TRACE_CNT=$(wc -l < "$WORK/guard_trace.log" | tr -d ' ')
[ "$TRACE_CNT" = "1" ] || fail "Zaman aşımında _guard_main tam 1 kez çalışmalıydı (gelen: $TRACE_CNT)"

# Also simulate BusyBox timeout (accepting both -t SECS and SECS) returning 143 on _guard_main -> must run ONLY ONCE!
mkdir -p "$WORK/bb_timeout_bin"
cat > "$WORK/bb_timeout_bin/timeout" <<EOF
#!/bin/sh
if [ "\$1" = "-t" ]; then
    shift
fi
shift
if [ "\$1" = "sh" ] && [ "\$2" = "-c" ] && [ "\$3" = ":" ]; then
    exit 0
fi
printf 'call:%s\n' "\$*" >> "$WORK/bb_timeout_calls.log"
exit 143
EOF
chmod +x "$WORK/bb_timeout_bin/timeout"
PATH="$WORK/bb_timeout_bin:$PATH" OPEN_KOBRA_GUARD_TIMEOUT=1 OPEN_KOBRA_ROOT="$E2E" "$GUARD_SH" start || fail "BusyBox timeout simülasyonunda 0 dönmeliydi"
BB_CALLS=$(wc -l < "$WORK/bb_timeout_calls.log" | tr -d ' ')
[ "$BB_CALLS" = "1" ] || fail "BusyBox timeout zaman aşımında _guard_main ikinci kez çağrıldı ($BB_CALLS)"
OPEN_KOBRA_ROOT="$E2E" "$GUARD_SH" stop

# Verify open-kobra scripts never invoke tools.sh disable_app/enable_app (Y2-02)
if awk 'index($0, "disable_app") > 0 || index($0, "enable_app") > 0 { f=1; exit } END { exit !f }' \
    "$PROJECT_ROOT/apps/05-open-kobra-guard/app.sh" \
    "$PROJECT_ROOT/swu/install/update.sh" \
    "$PROJECT_ROOT/swu/uninstall/update.sh"; then
    fail "open-kobra betikleri tools.sh disable_app/enable_app çağırmamalı (Y2-02)"
fi

# Verify manual restore-leviq3.sh syntax, POSIX compliance, and behavior
sh -n "$E2E/useremain/home/rinkhals/open-kobra/restore-leviq3.sh" || fail "restore-leviq3.sh sh -n başarısız"
python3 "$WORK/posix_scan.py" "$E2E/useremain/home/rinkhals/open-kobra/restore-leviq3.sh" || fail "restore-leviq3.sh POSIX taraması başarısız"
rm -f "$E2E/useremain/home/rinkhals/apps/vanilla-klipper/klippy/extras/leviq3.py"
OPEN_KOBRA_ROOT="$E2E" "$E2E/useremain/home/rinkhals/open-kobra/restore-leviq3.sh" >/dev/null
cmp -s "$E2E/useremain/home/rinkhals/apps/vanilla-klipper/klippy/extras/leviq3.py" "$PARENT_ROOT/leviq3-klipper/leviq3.py" || fail "restore-leviq3.sh çalışmadı"

# 7b. Simulate real user work after install + 3 more installs (test backup pruning, config.json, sidecars, SAVE_CONFIG)
cat > "$E2E/useremain/home/rinkhals/printer_data/config/printer.klipper.cfg" <<'EOF'
[printer]
kinematics: cartesian
max_velocity: 300
max_accel: 5000
max_z_velocity: 15

[extruder]
max_temp: 260
min_extrude_temp: 170

[heater_bed]
max_temp: 110

[gcode_macro USER_POST_INSTALL]
gcode:
    G28

# open-kobra/begin
[include leviq3.cfg]
[include open_kobra_limits*.cfg]
# open-kobra/end

#*# <---------------------- SAVE_CONFIG ---------------------->
#*# DO NOT EDIT THIS BLOCK OR BELOW.
#*#
#*# [probe]
#*# z_offset = 0.875
#*#
#*# [bed_mesh default]
#*# version = 1
EOF

printf '[extruder]\nmax_temp: 295\n' > "$E2E/useremain/home/rinkhals/printer_data/config/open_kobra_limits.cfg"
printf '{"max_temp": 52}\n' > "$E2E/useremain/home/rinkhals/apps/ace-standalone/config.json"
: > "$E2E/useremain/home/rinkhals/apps/ace-standalone.enabled"
printf '{"z_offset": 0.875}\n' > "$E2E/useremain/home/rinkhals/printer_data/config/leviq3_state.json"
printf '{"plot_pen": 1}\n' > "$E2E/useremain/home/rinkhals/printer_data/config/leviq3_plot_pen.json"
: > "$E2E/useremain/home/rinkhals/printer_data/config/leviq3_plot_pen.json.tmp"

# Reinstall once while leviq3.cfg and open_kobra_homing.cfg are unedited -> no .new created
run_swu_on_fake_root "$INSTALL_SWU" "$E2E" >/dev/null
[ ! -e "$E2E/useremain/home/rinkhals/printer_data/config/leviq3.cfg.new" ] || fail "Düzenlenmemiş leviq3.cfg için .new oluşmamalıydı"
[ ! -e "$E2E/useremain/home/rinkhals/printer_data/config/open_kobra_homing.cfg.new" ] || fail "Düzenlenmemiş open_kobra_homing.cfg için .new oluşmamalıydı"

# User customizes leviq3.cfg & open_kobra_homing.cfg -> subsequent reinstall MUST preserve them and write .new!
printf '[leviq3]\nbed_temp: 75\n' > "$E2E/useremain/home/rinkhals/printer_data/config/leviq3.cfg"
printf '[stepper_x]\nhoming_retract_dist: 0\n[gcode_macro G28]\nrename_existing: G28.1\nvariable_backoff_mm: 15.0\ngcode:\n    G28.1\n' > "$E2E/useremain/home/rinkhals/printer_data/config/open_kobra_homing.cfg"
run_swu_on_fake_root "$INSTALL_SWU" "$E2E" >/dev/null
run_swu_on_fake_root "$INSTALL_SWU" "$E2E" >/dev/null

has_lit "$E2E/useremain/home/rinkhals/printer_data/config/leviq3.cfg" "bed_temp: 75" || fail "Kullanıcının düzenlediği leviq3.cfg ezildi!"
[ -f "$E2E/useremain/home/rinkhals/printer_data/config/leviq3.cfg.new" ] || fail "Kullanıcı leviq3.cfg'si korunduğunda leviq3.cfg.new bırakılmalıydı!"
has_lit "$E2E/useremain/home/rinkhals/printer_data/config/open_kobra_homing.cfg" "variable_backoff_mm: 15.0" || fail "Kullanıcının düzenlediği open_kobra_homing.cfg ezildi!"
[ -f "$E2E/useremain/home/rinkhals/printer_data/config/open_kobra_homing.cfg.new" ] || fail "Kullanıcı open_kobra_homing.cfg'si korunduğunda open_kobra_homing.cfg.new bırakılmalıydı!"
cp "$WORK/orig_leviq3_placeholder" "$WORK/orig_leviq3_placeholder" 2>/dev/null || true
# Restore valid default leviq3.cfg & open_kobra_homing.cfg for Python INI check
cp "$PARENT_ROOT/leviq3-klipper/leviq3.cfg" "$E2E/useremain/home/rinkhals/printer_data/config/leviq3.cfg"
cp "$PROJECT_ROOT/config/open_kobra_homing.cfg" "$E2E/useremain/home/rinkhals/printer_data/config/open_kobra_homing.cfg"

[ -f "$E2E/useremain/home/rinkhals/apps/ace-standalone/config.json" ] || fail "Yeniden kurulumda ace-standalone/config.json silindi!"
has_lit "$E2E/useremain/home/rinkhals/apps/ace-standalone/config.json" '"max_temp": 52' || fail "ace-standalone/config.json içeriği bozuldu"
[ -f "$E2E/useremain/home/rinkhals/apps/ace-standalone.enabled" ] || fail "Yan işaretçi ace-standalone.enabled korunmalıydı"
has_lit "$E2E/useremain/home/rinkhals/printer_data/config/open_kobra_limits.cfg" "max_temp: 295" || fail "open_kobra_limits.cfg korunmadı"
has_lit "$E2E/useremain/home/rinkhals/printer_data/config/printer.klipper.cfg" "z_offset = 0.875" || fail "Yeniden kurulum SAVE_CONFIG z_offset'i bozdu"
[ -f "$E2E/useremain/home/rinkhals/printer_data/config/leviq3_plot_pen.json" ] || fail "Yeniden kurulum kalem takılı işaretini sildi"

BAK_COUNT=$(find "$E2E/useremain/bak" -maxdepth 1 -type d -name 'open-kobra-[0-9]*' | wc -l)
[ "$BAK_COUNT" -le 2 ] || fail "Tarihli yedek sayısı 2 ile budanmalıydı (mevcut: $BAK_COUNT)"
[ -d "$E2E/useremain/bak/open-kobra-baseline" ] || fail "open-kobra-baseline silinmemeliydi"

# Validate Klipper INI merge before SAVE_CONFIG
python3 - "$E2E/useremain/home/rinkhals/printer_data/config" <<'PY'
import configparser, os, sys
cfg_dir = sys.argv[1]
text = open(os.path.join(cfg_dir, "printer.klipper.cfg"), encoding="utf-8").read()
assert text.count("[include leviq3.cfg]") == 1
assert text.count("[include open_kobra_homing.cfg]") == 1
assert text.count("[include open_kobra_limits*.cfg]") == 1
assert text.index("[include leviq3.cfg]") < text.index("[include open_kobra_homing.cfg]") < text.index("[include open_kobra_limits*.cfg]") < text.index("#*# <---------------------- SAVE_CONFIG ---------------------->")
PY

# 7c. Uninstall MUST preserve USER_POST_INSTALL, z_offset = 0.875, bed_mesh default, and remove all open-kobra files
run_swu_on_fake_root "$UNINSTALL_SWU" "$E2E" >/dev/null

for GONE in \
    "$E2E/useremain/home/rinkhals/apps/kobra-screen" \
    "$E2E/useremain/home/rinkhals/apps/ace-standalone" \
    "$E2E/useremain/home/rinkhals/apps/ace-standalone.enabled" \
    "$E2E/useremain/home/rinkhals/apps/05-open-kobra-guard" \
    "$E2E/useremain/home/rinkhals/open-kobra" \
    "$E2E/useremain/home/rinkhals/apps/vanilla-klipper/klippy/extras/leviq3.py" \
    "$E2E/useremain/home/rinkhals/printer_data/config/leviq3.cfg" \
    "$E2E/useremain/home/rinkhals/printer_data/config/leviq3.cfg.new" \
    "$E2E/useremain/home/rinkhals/printer_data/config/leviq3_state.json" \
    "$E2E/useremain/home/rinkhals/printer_data/config/leviq3_plot_pen.json" \
    "$E2E/useremain/home/rinkhals/printer_data/config/leviq3_plot_pen.json.tmp" \
    "$E2E/useremain/home/rinkhals/printer_data/config/open_kobra_homing.cfg" \
    "$E2E/useremain/home/rinkhals/printer_data/config/open_kobra_homing.cfg.new" \
    "$E2E/useremain/home/rinkhals/printer_data/config/open_kobra_limits.cfg" \
    "$E2E/useremain/home/rinkhals/.open-kobra-version" \
    "$E2E/useremain/bak/open-kobra-baseline"; do
    [ ! -e "$GONE" ] || fail "Kaldırma sonrası temizlenmedi: $GONE"
done

CFG_AFTER="$E2E/useremain/home/rinkhals/printer_data/config/printer.klipper.cfg"
[ -f "$CFG_AFTER" ] || fail "Kaldırma sonrasında printer.klipper.cfg silinmemeli!"
if has_lit "$CFG_AFTER" "# open-kobra/begin" || has_lit "$CFG_AFTER" "[include leviq3.cfg]" || has_lit "$CFG_AFTER" "[include open_kobra_homing.cfg]"; then
    fail "Kaldırma sonrasında open-kobra include bloğu kalmış!"
fi
has_lit "$CFG_AFTER" "[gcode_macro USER_POST_INSTALL]" || fail "Kaldırma sonrasında kullanıcı makrosu silindi!"
has_lit "$CFG_AFTER" "z_offset = 0.875" || fail "Kaldırma sonrasında SAVE_CONFIG z_offset silindi (eski baseline üzerine yazılmış)!"
has_lit "$CFG_AFTER" "[bed_mesh default]" || fail "Kaldırma sonrasında SAVE_CONFIG bed_mesh silindi!"
cmp -s "$E2E/userdata/app/gk/printer.cfg" "$WORK/orig_stock_cfg" || fail "Stok /userdata/app/gk/printer.cfg değiştirilmiş!"
pass "Yaşam döngüsü, SAVE_CONFIG koruma, bekçi ve budama testleri geçti"

echo "8. Elektrik kesintisi (her adımda SIGKILL sonrası yeniden kurulum) benzetimi..."
for STAGE in \
    after_backup \
    after_kobra_screen \
    after_ace_standalone \
    after_guard \
    after_leviq3_py \
    after_leviq3_cfg \
    after_limits_cfg \
    after_homing_cfg \
    before_cfg_mv \
    after_cfg_mv; do
    PWR="$WORK/power_${STAGE}"
    make_fake_root "$PWR"
    mkdir -p "$PWR/useremain/home/rinkhals/apps/ace-standalone"
    printf '{"max_temp": 48}\n' > "$PWR/useremain/home/rinkhals/apps/ace-standalone/config.json"

    # Trigger sudden mid-run death (kill -9 -> no rollback)
    if OPEN_KOBRA_CRASH_AFTER="$STAGE" run_swu_on_fake_root "$INSTALL_SWU" "$PWR" >/dev/null 2>&1; then
        fail "Kesinti benzetimi ($STAGE) başarısız dönmeliydi"
    fi

    # Re-run installation cleanly after power returns
    run_swu_on_fake_root "$INSTALL_SWU" "$PWR" >/dev/null || fail "Kesinti sonrası ($STAGE) yeniden kurulum başarısız"

    [ -f "$PWR/useremain/home/rinkhals/apps/vanilla-klipper/klippy/extras/leviq3.py" ] || fail "$STAGE: leviq3.py eksik"
    [ -x "$PWR/useremain/home/rinkhals/apps/05-open-kobra-guard/app.sh" ] || fail "$STAGE: guard eksik"
    has_lit "$PWR/useremain/home/rinkhals/apps/ace-standalone/config.json" '"max_temp": 48' || fail "$STAGE: ace-standalone/config.json kayboldu"
    INC_N=$(count_lit "$PWR/useremain/home/rinkhals/printer_data/config/printer.klipper.cfg" "[include leviq3.cfg]")
    [ "$INC_N" = "1" ] || fail "$STAGE: kesinti sonrası include çoğaldı ($INC_N)"
    HINC_N=$(count_lit "$PWR/useremain/home/rinkhals/printer_data/config/printer.klipper.cfg" "[include open_kobra_homing.cfg]")
    [ "$HINC_N" = "1" ] || fail "$STAGE: kesinti sonrası homing include çoğaldı ($HINC_N)"
    LEFT_TMP=$(find "$PWR" -name '*.openkobra.*' | head -n 1 || true)
    [ -z "$LEFT_TMP" ] || fail "$STAGE: geçici dosya kalmış: $LEFT_TMP"

    # Also verify uninstall works cleanly even when first run crashed midway!
    run_swu_on_fake_root "$UNINSTALL_SWU" "$PWR" >/dev/null || fail "$STAGE: kesinti sonrası uninstall başarısız"
    [ ! -e "$PWR/useremain/home/rinkhals/apps/05-open-kobra-guard" ] || fail "$STAGE: uninstall sonrası guard kaldı"
    [ -f "$PWR/useremain/home/rinkhals/printer_data/config/printer.klipper.cfg" ] || fail "$STAGE: uninstall sonrası printer.klipper.cfg silindi"
done
pass "Tüm elektrik kesintisi (9 ara aşama) ve kurtarma testleri geçti"

echo "9. Sinyal/trap geri alması ve geri alma hatası yakalama (exit 2) testleri..."
SIG_ROOT="$WORK/sig_root"
make_fake_root "$SIG_ROOT"
rm -rf "$SIG_ROOT/useremain/update_swu"
unzip -q -P "$K3_SWU_PASSWORD" "$INSTALL_SWU" -d "$SIG_ROOT/useremain"
tar -xzf "$SIG_ROOT/useremain/update_swu/setup.tar.gz" -C "$SIG_ROOT/useremain/update_swu"
chmod +x "$SIG_ROOT/useremain/update_swu/update.sh"
OPEN_KOBRA_ROOT="$SIG_ROOT" OPEN_KOBRA_PAUSE_AFTER=after_guard OPEN_KOBRA_READY_FILE="$WORK/sig.ready" \
    "$SIG_ROOT/useremain/update_swu/update.sh" >/dev/null 2>&1 &
SIG_PID=$!
WAIT_T=0
while [ ! -f "$WORK/sig.ready" ] && [ "$WAIT_T" -lt 50 ]; do
    sleep 0.1 2>/dev/null || sleep 1
    WAIT_T=$((WAIT_T + 1))
done
[ -f "$WORK/sig.ready" ] || fail "Sinyal testi senkronizasyon dosyası oluşmadı"
kill -TERM "$SIG_PID" 2>/dev/null || true
SIG_RC=0
wait "$SIG_PID" || SIG_RC=$?
[ "$SIG_RC" -ne 0 ] || fail "Sinyal kesintisinde kurulum 0 dönmemeliydi"
[ ! -e "$SIG_ROOT/useremain/home/rinkhals/apps/kobra-screen" ] || fail "Sinyal geri alması kobra-screen'i temizlemedi"
[ ! -e "$SIG_ROOT/useremain/home/rinkhals/apps/05-open-kobra-guard" ] || fail "Sinyal geri alması guard'ı temizlemedi"
[ ! -e "$SIG_ROOT/useremain/bak/open-kobra-baseline" ] || fail "Sinyal geri alması baseline'ı temizlemedi"
has_lit "$SIG_ROOT/mnt/udisk/aGVscF9zb3Nf/open-kobra-install.log" "SİNYAL (TERM)" || fail "Sinyal günlüğe yazılmadı"

RB_FAIL_ROOT="$WORK/rb_fail_root"
make_fake_root "$RB_FAIL_ROOT"
mkdir -p "$RB_FAIL_ROOT/useremain/home/rinkhals/apps/ace-standalone"
printf 'keep\n' > "$RB_FAIL_ROOT/useremain/home/rinkhals/apps/ace-standalone/sentinel.txt"
RB_RC=0
OPEN_KOBRA_FAIL_AT=config_edit OPEN_KOBRA_BREAK_ROLLBACK=1 run_swu_on_fake_root "$INSTALL_SWU" "$RB_FAIL_ROOT" >/dev/null 2>&1 || RB_RC=$?
[ "$RB_RC" = "2" ] || fail "Geri alma hatasında çıkış kodu 2 olmalıydı (gelen: $RB_RC)"
has_lit "$RB_FAIL_ROOT/mnt/udisk/aGVscF9zb3Nf/open-kobra-install.log" "GERİ ALMA BAŞARISIZ" || fail "Geri alma hatası günlüğe yazılmadı"
pass "Sinyal/trap geri alması ve yutulmayan geri alma hatası testleri geçti"

echo "10. Eşleşmemiş '# open-kobra/begin' koruması (install & uninstall) testi..."
UNB="$WORK/unbalanced_root"
make_fake_root "$UNB"
cat > "$UNB/useremain/home/rinkhals/printer_data/config/printer.klipper.cfg" <<'EOF'
[printer]
kinematics: cartesian

# open-kobra/begin
[include leviq3.cfg]

#*# <---------------------- SAVE_CONFIG ---------------------->
#*# [probe]
#*# z_offset = 1.111
EOF
cp "$UNB/useremain/home/rinkhals/printer_data/config/printer.klipper.cfg" "$WORK/orig_unb.cfg"

if run_swu_on_fake_root "$INSTALL_SWU" "$UNB" >/dev/null 2>&1; then
    fail "Eşleşmemiş begin bloğu varken kurulum başarısız olmalıydı"
fi
cmp -s "$UNB/useremain/home/rinkhals/printer_data/config/printer.klipper.cfg" "$WORK/orig_unb.cfg" || fail "Eşleşmemiş begin durumunda install SAVE_CONFIG'i bozdu!"

if run_swu_on_fake_root "$UNINSTALL_SWU" "$UNB" >/dev/null 2>&1; then
    fail "Eşleşmemiş begin bloğu varken kaldırma başarısız olmalıydı"
fi
cmp -s "$UNB/useremain/home/rinkhals/printer_data/config/printer.klipper.cfg" "$WORK/orig_unb.cfg" || fail "Eşleşmemiş begin durumunda uninstall SAVE_CONFIG'i bozdu!"
pass "Eşleşmemiş '# open-kobra/begin' veri kaybı koruması geçti"

echo "11. Payload MANIFEST.md5 bozulması ve geçersiz INI doğrulama testi..."
CORRUPT_ROOT="$WORK/corrupt_payload_root"
make_fake_root "$CORRUPT_ROOT"
rm -rf "$CORRUPT_ROOT/useremain/update_swu"
unzip -q -P "$K3_SWU_PASSWORD" "$INSTALL_SWU" -d "$CORRUPT_ROOT/useremain"
tar -xzf "$CORRUPT_ROOT/useremain/update_swu/setup.tar.gz" -C "$CORRUPT_ROOT/useremain/update_swu"
chmod +x "$CORRUPT_ROOT/useremain/update_swu/update.sh"
printf '\n# corrupted\n' >> "$CORRUPT_ROOT/useremain/update_swu/leviq3/leviq3.py"
if OPEN_KOBRA_ROOT="$CORRUPT_ROOT" "$CORRUPT_ROOT/useremain/update_swu/update.sh" >/dev/null 2>&1; then
    fail "MANIFEST.md5 uyuşmazlığında kurulum reddedilmeliydi"
fi
[ ! -e "$CORRUPT_ROOT/useremain/home/rinkhals/apps/vanilla-klipper/klippy/extras/leviq3.py" ] || fail "Bozuk payload hedefe yazılmamalıydı"

BAD_INI="$WORK/bad_ini_root"
make_fake_root "$BAD_INI"
printf '[broken_section_no_close_bracket\nmax_temp: 1\n' > "$BAD_INI/useremain/home/rinkhals/printer_data/config/open_kobra_limits.cfg"
cp "$BAD_INI/useremain/home/rinkhals/printer_data/config/printer.klipper.cfg" "$WORK/orig_bad_ini.cfg"
if run_swu_on_fake_root "$INSTALL_SWU" "$BAD_INI" >/dev/null 2>&1; then
    fail "Geçersiz INI doğrulamasında kurulum başarısız olmalıydı"
fi
cmp -s "$BAD_INI/useremain/home/rinkhals/printer_data/config/printer.klipper.cfg" "$WORK/orig_bad_ini.cfg" || fail "INI hatasında rollback config'i geri yüklemedi"
pass "Payload MANIFEST.md5 ve config INI doğrulama testleri geçti"

echo "12. Durdurulan uygulamaların başarıda ve geri almada yeniden başlatılması testi..."
MOCK_APP_ROOT="$WORK/mock_running_app_root"
make_fake_root "$MOCK_APP_ROOT"
mkdir -p "$MOCK_APP_ROOT/useremain/home/rinkhals/apps/ace-standalone"
: > "$MOCK_APP_ROOT/useremain/home/rinkhals/apps/ace-standalone/.enabled"
: > "$MOCK_APP_ROOT/tmp/ace_is_running"
cat > "$MOCK_APP_ROOT/useremain/home/rinkhals/apps/ace-standalone/app.sh" <<'EOF'
#!/bin/sh
R="${OPEN_KOBRA_ROOT:-}"
case "${1:-}" in
    status)
        if [ -f "$R/tmp/ace_is_running" ]; then
            printf 'Status: started\nPIDs: 9999\nLog: %s/tmp/ace.log\n' "$R"
        else
            printf 'Status: stopped\nPIDs: \nLog: %s/tmp/ace.log\n' "$R"
        fi
        ;;
    stop)
        printf 'stop\n' >> "$R/tmp/ace_events.log"
        rm -f "$R/tmp/ace_is_running"
        ;;
    start)
        printf 'start\n' >> "$R/tmp/ace_events.log"
        : > "$R/tmp/ace_is_running"
        ;;
esac
EOF
chmod +x "$MOCK_APP_ROOT/useremain/home/rinkhals/apps/ace-standalone/app.sh"

# Rollback path: stop old running app, fail on config_edit, rollback restores old app.sh and calls start!
if OPEN_KOBRA_FAIL_AT=config_edit run_swu_on_fake_root "$INSTALL_SWU" "$MOCK_APP_ROOT" >/dev/null 2>&1; then
    fail "Mock running rollback başarısız olmalıydı"
fi
[ -f "$MOCK_APP_ROOT/tmp/ace_is_running" ] || fail "Geri alma sonrası durdurulan uygulama yeniden başlatılmadı"
has_lit "$MOCK_APP_ROOT/tmp/ace_events.log" "stop" || fail "Kurulum çalışan uygulamayı durdurmadı"
has_lit "$MOCK_APP_ROOT/tmp/ace_events.log" "start" || fail "Geri alma sonrası durdurulan uygulama başlatılmadı"
pass "Çalışan uygulamaların durdurulup geri alma sonrasında eski durumuna döndürülmesi geçti"

echo "13. Sonda '/' içeren OPEN_KOBRA_ROOT ve sembolik bağ koruma testi..."
SL_ROOT="$WORK/slash_sym_root"
make_fake_root "$SL_ROOT"
ln -s "printer.klipper_K3.cfg" "$SL_ROOT/useremain/home/rinkhals/apps/vanilla-klipper/extra_link.cfg"
mkdir -p "$SL_ROOT/useremain/home/rinkhals/apps/kobra-screen"
ln -s "/nonexistent/target" "$SL_ROOT/useremain/home/rinkhals/apps/kobra-screen/sym_keep"
rm -rf "$SL_ROOT/useremain/update_swu"
unzip -q -P "$K3_SWU_PASSWORD" "$INSTALL_SWU" -d "$SL_ROOT/useremain"
tar -xzf "$SL_ROOT/useremain/update_swu/setup.tar.gz" -C "$SL_ROOT/useremain/update_swu"
chmod +x "$SL_ROOT/useremain/update_swu/update.sh"
OPEN_KOBRA_ROOT="${SL_ROOT}/" "$SL_ROOT/useremain/update_swu/update.sh" >/dev/null || fail "Sonda / olan ROOT ile kurulum başarısız"
[ -L "$SL_ROOT/useremain/bak/open-kobra-baseline/files/useremain/home/rinkhals/apps/kobra-screen/sym_keep" ] || fail "cp -PRp sembolik bağı koruyamadı!"
rm -rf "$SL_ROOT/useremain/update_swu"
unzip -q -P "$K3_SWU_PASSWORD" "$UNINSTALL_SWU" -d "$SL_ROOT/useremain"
tar -xzf "$SL_ROOT/useremain/update_swu/setup.tar.gz" -C "$SL_ROOT/useremain/update_swu"
chmod +x "$SL_ROOT/useremain/update_swu/update.sh"
OPEN_KOBRA_ROOT="${SL_ROOT}/" "$SL_ROOT/useremain/update_swu/update.sh" >/dev/null || fail "Sonda / olan ROOT ile kaldırma başarısız"
[ -L "$SL_ROOT/useremain/home/rinkhals/apps/kobra-screen/sym_keep" ] || fail "Kaldırma sonrası sembolik bağ korunmadı!"
pass "Sonda '/' normalizasyonu ve sembolik bağ yedek/geri yükleme testi geçti"

echo "14. Kaldırmada bozuk/eksik baseline ön kontrolü ve baseline yokken güvenlik yedeği testi..."
CORR_UN="$WORK/corrupt_uninst"
make_fake_root "$CORR_UN"
printf '# existing leviq3\n' > "$CORR_UN/useremain/home/rinkhals/apps/vanilla-klipper/klippy/extras/leviq3.py"
run_swu_on_fake_root "$INSTALL_SWU" "$CORR_UN" >/dev/null

# 14a. Corrupt baseline: missing modified backup file -> MUST fail BEFORE deleting any app!
rm -f "$CORR_UN/useremain/bak/open-kobra-baseline/files/useremain/home/rinkhals/apps/vanilla-klipper/klippy/extras/leviq3.py"
if run_swu_on_fake_root "$UNINSTALL_SWU" "$CORR_UN" >/dev/null 2>&1; then
    fail "Eksik yedek dosyası varken uninstall durmalıydı"
fi
[ -d "$CORR_UN/useremain/home/rinkhals/apps/kobra-screen" ] || fail "Eksik yedekte kobra-screen silinmemeliydi!"
[ -d "$CORR_UN/useremain/home/rinkhals/apps/ace-standalone" ] || fail "Eksik yedekte ace-standalone silinmemeliydi!"
[ -d "$CORR_UN/useremain/home/rinkhals/apps/05-open-kobra-guard" ] || fail "Eksik yedekte guard silinmemeliydi!"

# 14b. Corrupt baseline: missing .complete -> MUST fail BEFORE deleting any app!
rm -f "$CORR_UN/useremain/bak/open-kobra-baseline/.complete"
if run_swu_on_fake_root "$UNINSTALL_SWU" "$CORR_UN" >/dev/null 2>&1; then
    fail ".complete yokken uninstall durmalıydı"
fi
[ -d "$CORR_UN/useremain/home/rinkhals/apps/kobra-screen" ] || fail ".complete yokken hiçbir uygulama silinmemeliydi!"

# 14c. No baseline (removed completely) -> takes full pre-uninstall backup including printer.klipper.cfg & cleans safely
rm -rf "$CORR_UN/useremain/bak/open-kobra-baseline"
run_swu_on_fake_root "$UNINSTALL_SWU" "$CORR_UN" >/dev/null || fail "Baseline olmadan kaldırma başarısız"
PRE_CFG=$(find "$CORR_UN/useremain/bak" -maxdepth 2 -path '*open-kobra-pre-uninstall-*/printer.klipper.cfg' | head -n 1 || true)
[ -n "$PRE_CFG" ] && [ -f "$PRE_CFG" ] || fail "Baseline yok dalında printer.klipper.cfg ön-yedek içine alınmalıydı!"
pass "Yedek bütünlük doğrulaması ve yıkıcı işlem öncesi reddetme testleri geçti"

echo "15. LD_LIBRARY_PATH normalizasyonu (A1-01), bip bekleme süresi (12c-6) ve USB update.swu temizliği (B-10) testi..."
ENV_ROOT="$WORK/env_usb_root"
make_fake_root "$ENV_ROOT"
mkdir -p "$ENV_ROOT/sys/class/pwm/pwmchip0/pwm0" "$WORK/mock_bin"
: > "$ENV_ROOT/sys/class/pwm/pwmchip0/pwm0/enable"
REAL_PY3=$(command -v python3)
cat > "$WORK/mock_bin/python3" <<EOF
#!/bin/sh
printf '%s\n' "\${LD_LIBRARY_PATH:-}" >> "$WORK/py3_ld.log"
exec "$REAL_PY3" "\$@"
EOF
cat > "$WORK/mock_bin/usleep" <<EOF
#!/bin/sh
printf '%s\n' "\$1" >> "$WORK/usleep.log"
EOF
chmod +x "$WORK/mock_bin/python3" "$WORK/mock_bin/usleep"

# Failed install with writable PWM + USB update.swu -> beep_error inserts pauses, USB update.swu stays
printf 'dummy' > "$ENV_ROOT/mnt/udisk/aGVscF9zb3Nf/update.swu"
printf '{"modelId": "20025"}\n' > "$ENV_ROOT/userdata/app/gk/config/api.cfg"
if PATH="$WORK/mock_bin:$PATH" LD_LIBRARY_PATH="/userdata/app/gk" run_swu_on_fake_root "$INSTALL_SWU" "$ENV_ROOT" >/dev/null 2>&1; then
    fail "Yanlış modelde kurulum başarısız olmalıydı"
fi
[ -f "$ENV_ROOT/mnt/udisk/aGVscF9zb3Nf/update.swu" ] || fail "Başarısız kurulumda USB update.swu silinmemeliydi"
USLEEP_N=$(wc -l < "$WORK/usleep.log" | tr -d ' ')
[ "$USLEEP_N" -ge 5 ] || fail "beep_error çağrıları arasında bekleme (usleep) yok (çağrı sayısı: $USLEEP_N)"

# Successful install -> LD_LIBRARY_PATH normalized before python3 & USB + internal update.swu removed
printf '{"modelId": "20024"}\n' > "$ENV_ROOT/userdata/app/gk/config/api.cfg"
printf 'dummy-internal' > "$ENV_ROOT/useremain/update.swu"
: > "$ENV_ROOT/useremain/rinkhals/.reboot-marker"
: > "$WORK/py3_ld.log"
PATH="$WORK/mock_bin:$PATH" LD_LIBRARY_PATH="/userdata/app/gk" run_swu_on_fake_root "$INSTALL_SWU" "$ENV_ROOT" >/dev/null || fail "Mock PATH ile kurulum başarısız"
[ ! -e "$ENV_ROOT/mnt/udisk/aGVscF9zb3Nf/update.swu" ] || fail "Başarılı kurulum sonrasında USB update.swu temizlenmeliydi (B-10)"
[ ! -e "$ENV_ROOT/useremain/update.swu" ] || fail "Başarılı kurulum sonrasında dahili /useremain/update.swu temizlenmeliydi"
[ ! -e "$ENV_ROOT/useremain/rinkhals/.reboot-marker" ] || fail "Başarılı kurulum sonrasında .reboot-marker temizlenmeliydi"
[ -f "$ENV_ROOT/mnt/udisk/aGVscF9zb3Nf/open-kobra-install.log" ] || fail "Kurulum USB günlüğü korunmalıydı"
PY3_CALLS=$(wc -l < "$WORK/py3_ld.log" | tr -d ' ')
[ "$PY3_CALLS" -ge 2 ] || fail "python3 doğrulamaları beklenen sayıda çalışmadı ($PY3_CALLS)"
while IFS= read -r LD_VAL; do
    case "$LD_VAL" in
        /lib:/usr/lib:*) ;;
        *) fail "LD_LIBRARY_PATH /lib:/usr/lib ile normalize edilmedi: $LD_VAL" ;;
    esac
done < "$WORK/py3_ld.log"

# Successful uninstall -> cleans USB + internal update.swu, .reboot-marker, leftover bundle dir,
# while PRESERVING user's .disable-rinkhals flags (internal and USB) so stock-mode intent is respected.
printf 'dummy' > "$ENV_ROOT/mnt/udisk/aGVscF9zb3Nf/update.swu"
printf 'dummy-internal' > "$ENV_ROOT/useremain/update.swu"
mkdir -p "$ENV_ROOT/useremain/rinkhals" "$ENV_ROOT/useremain/open-kobra-bundle"
: > "$ENV_ROOT/useremain/rinkhals/.disable-rinkhals"
: > "$ENV_ROOT/useremain/rinkhals/.reboot-marker"
: > "$ENV_ROOT/mnt/udisk/.disable-rinkhals"
run_swu_on_fake_root "$UNINSTALL_SWU" "$ENV_ROOT" >/dev/null || fail "USB temizlik kaldırma testi başarısız"
[ ! -e "$ENV_ROOT/mnt/udisk/aGVscF9zb3Nf/update.swu" ] || fail "Başarılı kaldırma sonrasında USB update.swu temizlenmeliydi (B-10)"
[ ! -e "$ENV_ROOT/useremain/update.swu" ] || fail "Başarılı kaldırma sonrasında dahili /useremain/update.swu temizlenmeliydi"
[ ! -e "$ENV_ROOT/useremain/rinkhals/.reboot-marker" ] || fail "Kaldırma sonrası kalıntı .reboot-marker temizlenmeliydi"
[ ! -e "$ENV_ROOT/useremain/open-kobra-bundle" ] || fail "Kaldırma sonrası yarım open-kobra-bundle dizini temizlenmeliydi"
[ -e "$ENV_ROOT/useremain/rinkhals/.disable-rinkhals" ] || fail "Kaldırma betiği kullanıcının dahili .disable-rinkhals bayrağını silmemeliydi"
[ -e "$ENV_ROOT/mnt/udisk/.disable-rinkhals" ] || fail "Kaldırma betiği kullanıcının USB .disable-rinkhals bayrağını silmemeliydi"

# Stock-cleanup uninstall mode: Rinkhals already removed (rinkhals-uninstall ran first),
# uninstall SWU MUST still clean start.sh rescue block, /useremain/open-kobra/rescue, backups, bundle, and update.swu.
STOCK_CLEAN="$WORK/stock_cleanup_root"
make_fake_root "$STOCK_CLEAN"
cp "$PROJECT_ROOT/rescue/manifests/K3_2.4.6.7.start.sh" "$STOCK_CLEAN/userdata/app/gk/start.sh"
run_swu_on_fake_root "$INSTALL_SWU" "$STOCK_CLEAN" >/dev/null || fail "Stok-temizlik ön kurulumu başarısız"
has_lit "$STOCK_CLEAN/userdata/app/gk/start.sh" "# open-kobra-rescue/begin" || fail "Stok-temizlik ön kurulumunda start.sh kurtarma bloğu eklenmedi"
rm -rf "$STOCK_CLEAN/useremain/rinkhals" "$STOCK_CLEAN/useremain/home/rinkhals"
mkdir -p "$STOCK_CLEAN/useremain/open-kobra-bundle"
printf 'dummy-internal' > "$STOCK_CLEAN/useremain/update.swu"
printf 'dummy-usb' > "$STOCK_CLEAN/mnt/udisk/aGVscF9zb3Nf/update.swu"
run_swu_on_fake_root "$UNINSTALL_SWU" "$STOCK_CLEAN" >/dev/null || fail "Rinkhals yokken stok kalıntı temizleme modu başarısız"
[ -f "$STOCK_CLEAN/userdata/app/gk/start.sh" ] || fail "Stok kalıntı temizliğinde start.sh silinmemeliydi"
if has_lit "$STOCK_CLEAN/userdata/app/gk/start.sh" "# open-kobra-rescue/begin"; then
    fail "Stok kalıntı temizliğinde start.sh kurtarma bloğu silinmedi"
fi
[ ! -e "$STOCK_CLEAN/useremain/open-kobra/rescue" ] || fail "Stok kalıntı temizliğinde rescue dizini silinmedi"
[ ! -e "$STOCK_CLEAN/useremain/open-kobra-bundle" ] || fail "Stok kalıntı temizliğinde open-kobra-bundle silinmedi"
[ ! -e "$STOCK_CLEAN/useremain/bak/open-kobra-baseline" ] || fail "Stok kalıntı temizliğinde open-kobra-baseline silinmedi"
[ ! -e "$STOCK_CLEAN/useremain/update.swu" ] || fail "Stok kalıntı temizliğinde /useremain/update.swu silinmedi"
[ ! -e "$STOCK_CLEAN/mnt/udisk/aGVscF9zb3Nf/update.swu" ] || fail "Stok kalıntı temizliğinde USB update.swu silinmedi"

# Partial Rinkhals removal: /useremain/rinkhals deleted while persistent /useremain/home/rinkhals remains.
# Uninstall MUST clean /useremain/home/rinkhals (include block, apps, configs), restore home baseline targets
# (including vanilla ACE driver), strip start.sh rescue hook, and NOT recreate /useremain/rinkhals.
PARTIAL_CLEAN="$WORK/partial_rinkhals_root"
make_fake_root "$PARTIAL_CLEAN"
cp "$PROJECT_ROOT/rescue/manifests/K3_2.4.6.7.start.sh" "$PARTIAL_CLEAN/userdata/app/gk/start.sh"
mkdir -p "$PARTIAL_CLEAN/useremain/home/rinkhals/apps/vanilla-klipper/klippy/extras/ace"
printf '# vanilla ace orig\n' > "$PARTIAL_CLEAN/useremain/home/rinkhals/apps/vanilla-klipper/klippy/extras/ace/__init__.py"
printf '# vanilla ace_K3 orig\n' > "$PARTIAL_CLEAN/useremain/home/rinkhals/apps/vanilla-klipper/ace_K3.cfg"
printf '# vanilla temp_ace orig\n' > "$PARTIAL_CLEAN/useremain/home/rinkhals/apps/vanilla-klipper/klippy/extras/temperature_ace.py"
run_swu_on_fake_root "$PROJECT_ROOT/dist/install/aGVscF9zb3Nf/update.swu" "$PARTIAL_CLEAN" >/dev/null || fail "Kısmi Rinkhals ön kurulumu başarısız"
has_lit "$PARTIAL_CLEAN/useremain/home/rinkhals/printer_data/config/printer.klipper.cfg" "# open-kobra/begin" || fail "Kısmi Rinkhals ön kurulumunda include eklenmedi"
printf '\n[gcode_macro KEEP_USER_PARTIAL]\ngcode: M117 OK\n' >> "$PARTIAL_CLEAN/useremain/home/rinkhals/printer_data/config/printer.klipper.cfg"
# Simulate user deleting only /useremain/rinkhals while preserving /useremain/home/rinkhals
rm -rf "$PARTIAL_CLEAN/useremain/rinkhals"
run_swu_on_fake_root "$UNINSTALL_SWU" "$PARTIAL_CLEAN" >/dev/null || fail "Kısmi Rinkhals kaldırması başarısız"
[ ! -e "$PARTIAL_CLEAN/useremain/rinkhals" ] || fail "Kısmi Rinkhals kaldırmasında silinmiş /useremain/rinkhals yeniden oluşturulmamalıydı"
if has_lit "$PARTIAL_CLEAN/useremain/home/rinkhals/printer_data/config/printer.klipper.cfg" "# open-kobra/begin"; then
    fail "Kısmi Rinkhals kaldırmasında printer.klipper.cfg open-kobra bloğu silinmedi"
fi
has_lit "$PARTIAL_CLEAN/useremain/home/rinkhals/printer_data/config/printer.klipper.cfg" "KEEP_USER_PARTIAL" || fail "Kısmi Rinkhals kaldırmasında kullanıcı makrosu korunmadı"
for GONE_P in \
    "$PARTIAL_CLEAN/useremain/home/rinkhals/apps/kobra-screen" \
    "$PARTIAL_CLEAN/useremain/home/rinkhals/apps/ace-standalone" \
    "$PARTIAL_CLEAN/useremain/home/rinkhals/apps/05-open-kobra-guard" \
    "$PARTIAL_CLEAN/useremain/home/rinkhals/printer_data/config/leviq3.cfg" \
    "$PARTIAL_CLEAN/useremain/home/rinkhals/printer_data/config/open_kobra_homing.cfg" \
    "$PARTIAL_CLEAN/useremain/home/rinkhals/.open-kobra-version" \
    "$PARTIAL_CLEAN/useremain/home/rinkhals/apps/vanilla-klipper/klippy/extras/leviq3.py" \
    "$PARTIAL_CLEAN/useremain/open-kobra/rescue" \
    "$PARTIAL_CLEAN/useremain/bak/open-kobra-baseline"; do
    [ ! -e "$GONE_P" ] || fail "Kısmi Rinkhals kaldırmasında kalıntı kaldı: $GONE_P"
done
if has_lit "$PARTIAL_CLEAN/userdata/app/gk/start.sh" "# open-kobra-rescue/begin"; then
    fail "Kısmi Rinkhals kaldırmasında start.sh kurtarma bloğu silinmedi"
fi
has_lit "$PARTIAL_CLEAN/useremain/home/rinkhals/apps/vanilla-klipper/klippy/extras/ace/__init__.py" "# vanilla ace orig" \
    || fail "Kısmi Rinkhals kaldırmasında orijinal vanilla ACE sürücüsü geri yüklenmedi"
pass "LD_LIBRARY_PATH, bip bekleme, dahili/USB paket, stok kalıntı ve kısmi Rinkhals temizliği testleri geçti"

# README must explain stock return, FAT32+MBR, .reboot-marker / update.swu cleanup, Rinkhals reinstall, and 65-rinkhals-web partial removal.
README_TEXT=$(cat "$PROJECT_ROOT/README.md")
case "$README_TEXT" in
    *'FAT32 + MBR'*'.reboot-marker'*'/useremain/update.swu'*|*'FAT32 + MBR'*'/useremain/update.swu'*'.reboot-marker'*) ;;
    *) fail "README stok dönüş ve Rinkhals yeniden kurulum bölümünde FAT32 + MBR, .reboot-marker ve /useremain/update.swu anlatılmalı" ;;
esac
case "$README_TEXT" in
    *'65-rinkhals-web'*'kısmi kaldırma'*|*'kısmi kaldırma'*'65-rinkhals-web'*|*'65-rinkhals-web'*'partial removal'*) ;;
    *) fail "README içinde 65-rinkhals-web web panelinden kısmi kaldırma uyarısı yer almalı" ;;
esac
pass "README stok dönüş, Rinkhals yeniden kurulum ve 65-rinkhals-web kısmi kaldırma notları doğrulandı"

# Rinkhals 20261203_01 contract checks: bundle pin, app.json depends & topological start order, no set -u in app.sh
python3 - "$PROJECT_ROOT" "$WORK/unpack_install/update_swu/apps" <<'PY' || fail "Rinkhals 20261203_01 sözleşme denetimi başarısız"
import json, os, re, sys

proj, apps_dir = sys.argv[1], sys.argv[2]

with open(os.path.join(proj, "build_bundle.sh"), encoding="utf-8") as fh:
    bb = fh.read()
assert "rinkhals-community/Rinkhals/releases/download/20261203_01/update-k2p-k3.swu" in bb, \
    "build_bundle.sh 20261203_01 URL hedeflemeli"
m_sha = re.search(r"^RINKHALS_SHA256=([0-9a-f]{64})$", bb, re.M)
assert m_sha, "build_bundle.sh geçerli 64 haneli RINKHALS_SHA256 içermeli"
assert m_sha.group(1) != "b4b38811f8e5909c1bb34224fd6008e36b0f29e2b5b8ea5dfd248cc38001b44c", \
    "RINKHALS_SHA256 hâlâ eski 20261101_01 özetinde"

manifests = {}
for app_id in ("05-open-kobra-guard", "kobra-screen", "ace-standalone"):
    p = os.path.join(apps_dir, app_id, "app.json")
    with open(p, encoding="utf-8") as fh:
        manifests[app_id] = json.load(fh)
    assert manifests[app_id].get("$version") == "1", f"{app_id} $version != '1'"

assert manifests["kobra-screen"].get("depends") == ["40-moonraker", "vanilla-klipper"], \
    f"kobra-screen depends hatalı: {manifests['kobra-screen'].get('depends')!r}"
guard_deps = manifests["05-open-kobra-guard"].get("depends") or []
assert not any("vanilla-klipper" in d.split("|") for d in guard_deps), \
    f"05-open-kobra-guard kesinlikle vanilla-klipper bağımlılığı almamalı: {guard_deps!r}"

# Mirror Rinkhals tools.sh:list_apps_in_start_order() topological order on combined builtin + user apps
all_apps = ["05-open-kobra-guard", "10-hostname-dns", "40-moonraker", "65-rinkhals-web",
            "ace-standalone", "kobra-screen", "vanilla-klipper"]
deps_map = {a: [] for a in all_apps}
for a, m in manifests.items():
    deps_map[a] = [alt for entry in (m.get("depends") or []) for alt in entry.split("|")]
remaining = list(all_apps)
ordered = []
while remaining:
    waiting = []
    progress = False
    for a in remaining:
        if all(d not in remaining or d == a for d in deps_map[a]):
            ordered.append(a)
            progress = True
        else:
            waiting.append(a)
    remaining = waiting
    if not progress:
        ordered.extend(remaining)
        break
assert ordered.index("05-open-kobra-guard") < ordered.index("vanilla-klipper"), ordered
assert ordered.index("40-moonraker") < ordered.index("kobra-screen"), ordered
assert ordered.index("vanilla-klipper") < ordered.index("kobra-screen"), ordered

# No app.sh sourcing tools.sh may use `set -u` (Rinkhals tools.sh disable_app accesses $2 unguarded)
for app_id in ("05-open-kobra-guard", "kobra-screen", "ace-standalone"):
    sh_path = os.path.join(apps_dir, app_id, "app.sh")
    with open(sh_path, encoding="utf-8") as fh:
        for lineno, line in enumerate(fh, 1):
            if line.lstrip().startswith("#"):
                continue
            assert not re.search(r"(^|[ \t;|&])set[ \t]+-[A-Za-z]*u", line), \
                f"{sh_path}:{lineno} set -u kullanmamalı: {line!r}"
PY
pass "Rinkhals 20261203_01 sözleşme denetimleri (bundle 20261203_01, depends sırası, set -u yok) geçti"

echo "16. Atomik uygulama dizini değişimi (.openkobra.old kurtarma) ve version_marker rollback (B-05) testi..."
AT_ROOT="$WORK/atomic_app_root"
make_fake_root "$AT_ROOT"
mkdir -p "$AT_ROOT/useremain/home/rinkhals/apps/kobra-screen.openkobra.old"
printf '{"recovered": true}\n' > "$AT_ROOT/useremain/home/rinkhals/apps/kobra-screen.openkobra.old/config.json"
run_swu_on_fake_root "$INSTALL_SWU" "$AT_ROOT" >/dev/null || fail "Yarım .openkobra.old kurtarımı başarısız"
has_lit "$AT_ROOT/useremain/home/rinkhals/apps/kobra-screen/config.json" '"recovered": true' || fail ".openkobra.old kurtarılmadı"
[ ! -e "$AT_ROOT/useremain/home/rinkhals/apps/kobra-screen.openkobra.old" ] || fail ".openkobra.old kalıntısı temizlenmedi"

RB_VM="$WORK/rb_version_marker"
make_fake_root "$RB_VM"
cp "$RB_VM/useremain/home/rinkhals/printer_data/config/printer.klipper.cfg" "$WORK/orig_rb_vm.cfg"
if OPEN_KOBRA_FAIL_AT=version_marker run_swu_on_fake_root "$INSTALL_SWU" "$RB_VM" >/dev/null 2>&1; then
    fail "version_marker test arızası başarısız dönmeliydi"
fi
cmp -s "$RB_VM/useremain/home/rinkhals/printer_data/config/printer.klipper.cfg" "$WORK/orig_rb_vm.cfg" || fail "version_marker rollback printer.klipper.cfg'yi geri almadı"
[ ! -e "$RB_VM/useremain/home/rinkhals/printer_data/config/leviq3.cfg" ] || fail "version_marker rollback leviq3.cfg'yi silmedi"
pass "Atomik uygulama değişimi ve geri alma sırası testleri geçti"

echo "17. Kaldırma sırası (include önce çıkar), PRE_BAK uygulama ayarları (A1-02) ve manifest beyaz listesi (B-06) testi..."
UN_ORD="$WORK/uninstall_order_root"
make_fake_root "$UN_ORD"
run_swu_on_fake_root "$INSTALL_SWU" "$UN_ORD" >/dev/null
printf '{"max_temp": 51}\n' > "$UN_ORD/useremain/home/rinkhals/apps/ace-standalone/config.json"
printf '{"http_port": 8091}\n' > "$UN_ORD/useremain/home/rinkhals/apps/ace-standalone.config"
printf '{"foo": 1}\n' > "$UN_ORD/useremain/home/rinkhals/apps/kobra-screen.config"

if OPEN_KOBRA_UNINSTALL_FAIL_AT=after_strip run_swu_on_fake_root "$UNINSTALL_SWU" "$UN_ORD" >/dev/null 2>&1; then
    fail "after_strip simülasyon hatası başarısız dönmeliydi"
fi
if has_lit "$UN_ORD/useremain/home/rinkhals/printer_data/config/printer.klipper.cfg" "[include leviq3.cfg]"; then
    fail "Kaldırma önce printer.klipper.cfg include bloğunu çıkarmalıydı (B-06)"
fi
[ -f "$UN_ORD/useremain/home/rinkhals/printer_data/config/leviq3.cfg" ] || fail "Include çıkarıldıktan sonraki ara durumda dosyalar henüz durmalıydı"
[ -d "$UN_ORD/useremain/home/rinkhals/apps/05-open-kobra-guard" ] || fail "Include çıkarıldıktan sonraki ara durumda guard henüz durmalıydı"

PRE_DIR=$(find "$UN_ORD/useremain/bak" -maxdepth 1 -type d -name 'open-kobra-pre-uninstall-*' | sort -r | head -n 1 || true)
[ -n "$PRE_DIR" ] || fail "PRE_BAK dizini bulunamadı"
has_lit "$PRE_DIR/ace-standalone/config.json" '"max_temp": 51' || fail "PRE_BAK ace-standalone/config.json almadı (A1-02)"
has_lit "$PRE_DIR/ace-standalone.config" '"http_port": 8091' || fail "PRE_BAK ace-standalone.config almadı (A1-02)"
has_lit "$PRE_DIR/kobra-screen.config" '"foo": 1' || fail "PRE_BAK kobra-screen.config almadı (A1-02)"

# Unsafe manifest entry must abort BEFORE deleting apps
cp "$UN_ORD/useremain/bak/open-kobra-targets.list" "$WORK/orig_targets.list"
printf '../etc/passwd\n' >> "$UN_ORD/useremain/bak/open-kobra-targets.list"
if run_swu_on_fake_root "$UNINSTALL_SWU" "$UN_ORD" >/dev/null 2>&1; then
    fail "Güvensiz manifest girdisi kaldırmayı durdurmalıydı (B-06)"
fi
[ -d "$UN_ORD/useremain/home/rinkhals/apps/05-open-kobra-guard" ] || fail "Güvensiz manifest durumunda hiçbir uygulama silinmemeliydi"
cp "$WORK/orig_targets.list" "$UN_ORD/useremain/bak/open-kobra-targets.list"

run_swu_on_fake_root "$UNINSTALL_SWU" "$UN_ORD" >/dev/null || fail "after_strip sonrası tekrar kaldırma başarısız"
[ ! -e "$UN_ORD/useremain/home/rinkhals/apps/05-open-kobra-guard" ] || fail "Son kaldırma guard'ı silmedi"
pass "Kaldırma sırası, PRE_BAK uygulama ayarları ve manifest beyaz listesi testleri geçti"

echo "18. Klipper config ayrıştırıcısı (refs/klipper) ile open_kobra_homing.cfg ve safe_z_home/homing_override çakışma testi..."
# Needs a Klipper checkout and the vanilla-klipper app sources; skipped when they are absent
KLIP_REF="${KLIPPER_SRC:-$REFS_ROOT/klipper}/klippy"
VK_REF="${VANILLA_KLIPPER_SRC:-$REFS_ROOT/vanilla-klipper-app}"
if [ ! -d "$KLIP_REF" ] || [ ! -f "$VK_REF/printer.klipper_K3.cfg" ]; then
    echo "   atlandı: Klipper kaynağı ($KLIP_REF) veya vanilla-klipper uygulaması ($VK_REF) yok; KLIPPER_SRC / VANILLA_KLIPPER_SRC ile verin"
else

KLIP_ROOT="$WORK/klipper_load_root"
make_fake_root "$KLIP_ROOT" 0
cp "$VK_REF/printer.klipper_K3.cfg" "$KLIP_ROOT/useremain/home/rinkhals/apps/vanilla-klipper/printer.klipper_K3.cfg"
cp "$VK_REF/mainsail.cfg" "$KLIP_ROOT/useremain/home/rinkhals/printer_data/config/mainsail.cfg"
cp "$VK_REF/printer_generic_macros.cfg" "$KLIP_ROOT/useremain/home/rinkhals/printer_data/config/printer_generic_macros.cfg"
run_swu_on_fake_root "$INSTALL_SWU" "$KLIP_ROOT" >/dev/null || fail "Gerçek K3 şablonuyla kurulum başarısız"

python3 - "$KLIP_REF" "$KLIP_ROOT/useremain/home/rinkhals/printer_data/config/printer.klipper.cfg" <<'PY'
import ast
import contextlib
import os
import re
import sys

klippy_dir, cfg_path = sys.argv[1], sys.argv[2]
sys.path.insert(0, klippy_dir)
import configfile
import gcode
from extras import safe_z_home

class StubReactor:
    def mutex(self):
        return contextlib.nullcontext()

class StubPrinter:
    config_error = configfile.error
    command_error = gcode.CommandError

    def __init__(self, path):
        self.start_args = {"config_file": path}
        self.reactor = StubReactor()
        self.objs = {"gcode": gcode.GCodeDispatch(self)}

    def get_start_args(self):
        return self.start_args

    def get_reactor(self):
        return self.reactor

    def lookup_object(self, name, default=None):
        return self.objs.get(name, default)

    def load_object(self, cfg, section, default=configfile.sentinel):
        return self.objs.get(section, object())

    def register_event_handler(self, event, cb):
        pass

printer = StubPrinter(cfg_path)
pconfig = configfile.PrinterConfig(printer)
printer.objs["configfile"] = pconfig
cfg = pconfig.read_main_config()

# 1. Verify merged sections and override precedence
assert cfg.getsection("stepper_x").getfloat("homing_retract_dist") == 0.0
assert cfg.getsection("stepper_y").getfloat("homing_retract_dist") == 0.0
assert cfg.has_section("safe_z_home")
assert not cfg.has_section("homing_override"), "open_kobra_homing.cfg [homing_override] tanimlamamali"
assert cfg.has_section("gcode_macro G28")
assert cfg.has_section("gcode_macro FORCE_HOME")

g28_sec = cfg.getsection("gcode_macro G28")
assert g28_sec.get("rename_existing") == "G28.1"
macro_vars = {}
for opt in g28_sec.get_prefix_options("variable_"):
    macro_vars[opt[len("variable_"):]] = ast.literal_eval(g28_sec.get(opt))
assert macro_vars["skip_homed_xy"] is True
assert macro_vars["skip_homed_z"] is False, "H-01: skip_homed_z False olmali"
assert macro_vars["tmc_override_active"] is False

# Verify Jinja2 delimiters are balanced and SAVE_GCODE_STATE never spans G28.1
g28_script = g28_sec.get("gcode")
assert g28_script.count("{%") == g28_script.count("%}")
assert g28_script.count("{{") == g28_script.count("}}")
assert re.search(r"SAVE_GCODE_STATE\s+NAME=(\S+)[\s\S]*?G28\.1[\s\S]*?RESTORE_GCODE_STATE\s+NAME=\1\b", g28_script) is None, (
    "SAVE_GCODE_STATE/RESTORE_GCODE_STATE G28.1 etrafini sarmamali"
)

# Stdlib Jinja-subset renderer to verify G28 macro branches on the real template text
class _JinjaObj(dict):
    def __getattr__(self, k):
        try:
            return self[k]
        except KeyError:
            raise AttributeError(k)

class _Sentinel: pass
_SENT = _Sentinel()

def _eval_jinja_expr(expr, env):
    # Support Jinja filters/tests used in open_kobra_homing.cfg
    def _split_top_char(s, sep):
        parts, cur, depth, q = [], [], 0, None
        i = 0
        while i < len(s):
            ch = s[i]
            if q:
                cur.append(ch)
                if ch == "\\" and i + 1 < len(s):
                    cur.append(s[i + 1]); i += 2; continue
                if ch == q:
                    q = None
            else:
                if ch in ("'", '"'): q = ch
                elif ch in "([{": depth += 1
                elif ch in ")]}": depth -= 1
                elif ch == sep and depth == 0:
                    parts.append("".join(cur).strip()); cur = []; i += 1; continue
                cur.append(ch)
            i += 1
        parts.append("".join(cur).strip())
        return parts

    def _replace_is_defined(s):
        return re.sub(r"\b([A-Za-z_][A-Za-z0-9_.]*)\s+is\s+defined\b",
                      lambda m: "_is_defined(%r)" % (m.group(1),), s)

    def _is_defined(dotted):
        cur = env
        for part in dotted.split("."):
            if isinstance(cur, dict) and part in cur:
                cur = cur[part]
            else:
                return False
        return True

    def _split_top_kw(s, kw):
        parts, cur, depth, q = [], [], 0, None
        i = 0
        kw_len = len(kw)
        while i < len(s):
            ch = s[i]
            if q:
                cur.append(ch)
                if ch == "\\" and i + 1 < len(s):
                    cur.append(s[i + 1]); i += 2; continue
                if ch == q:
                    q = None
            else:
                if ch in ("'", '"'): q = ch
                elif ch in "([{": depth += 1
                elif ch in ")]}": depth -= 1
                elif depth == 0 and s[i:i + kw_len] == kw and (i == 0 or s[i - 1].isspace() or s[i - 1] in ")]}") and (i + kw_len == len(s) or s[i + kw_len].isspace() or s[i + kw_len] in "([{"):
                    parts.append("".join(cur).strip()); cur = []; i += kw_len; continue
                cur.append(ch)
            i += 1
        parts.append("".join(cur).strip())
        return parts

    def _resolve_base(base):
        or_parts = _split_top_kw(base, "or")
        if len(or_parts) > 1:
            res = False
            for p in or_parts:
                res = _resolve_base(p)
                if res:
                    return res
            return res
        and_parts = _split_top_kw(base, "and")
        if len(and_parts) > 1:
            res = True
            for p in and_parts:
                res = _resolve_base(p)
                if not res:
                    return res
            return res
        base = _replace_is_defined(base)
        # Replace innermost (...) or [...] containing '|' at top level (supports nested calls like szh.get(...)|float)
        while True:
            replaced = False
            stack_pos = []
            q = None
            i = 0
            while i < len(base):
                ch = base[i]
                if q:
                    if ch == "\\" and i + 1 < len(base):
                        i += 2; continue
                    if ch == q:
                        q = None
                else:
                    if ch in ("'", '"'):
                        q = ch
                    elif ch in "([":
                        stack_pos.append((ch, i))
                    elif ch in ")]" and stack_pos:
                        open_ch, start = stack_pos.pop()
                        inner = base[start + 1:i]
                        # Check for '|' at depth 0 inside this (...) or [...]
                        if any(_split_top_char(part, "|")[1:] for part in (_split_top_char(inner, ",") if open_ch == "[" else [inner])):
                            if open_ch == "[":
                                rep = repr([_eval_jinja_expr(it, env) for it in _split_top_char(inner, ",")])
                            else:
                                # Only evaluate as Jinja pipe expression if it isn't a tuple/arg list with top-level commas
                                if len(_split_top_char(inner, ",")) == 1:
                                    rep = repr(_eval_jinja_expr(inner, env))
                                else:
                                    rep = None
                            if rep is not None:
                                base = base[:start] + rep + base[i + 1:]
                                replaced = True
                                break
                i += 1
            if not replaced:
                break
        return eval(base, {"__builtins__": {"min": min, "max": max, "abs": abs, "float": float, "int": int, "str": str, "len": len, "True": True, "False": False, "None": None}, "_is_defined": _is_defined}, env)

    segs = _split_top_char(expr, "|")
    val = _resolve_base(segs[0])
    for flt in segs[1:]:
        m = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)(?:\((.*)\))?$", flt)
        assert m, f"Unsupported filter: {flt}"
        fname, fargs = m.group(1), m.group(2)
        args = eval(f"[{fargs}]", {"__builtins__": {}}, env) if fargs else []
        if fname == "default":
            if val is _SENT or val is None:
                val = args[0]
        elif fname == "lower": val = str(val).lower()
        elif fname == "float": val = float(val)
        elif fname == "int":
            try: val = int(val)
            except (ValueError, TypeError): val = args[0] if args else 0
        elif fname == "abs": val = abs(val)
        elif fname == "string": val = str(val)
        elif fname == "replace": val = str(val).replace(args[0], args[1])
        elif fname == "min": val = min(val)
        elif fname == "max": val = max(val)
        else: raise AssertionError(f"Unknown filter: {fname}")
    return val

class _Refused(Exception): pass
def _raise_error(msg): raise _Refused(msg)

def render_g28(homed_axes="", pos=(0.0, 0.0, 0.0, 0.0), params=None, enable_force_move=True, vars_override=None, state="standby", park_z=-1000, plot=0):
    params = params or {}
    mv = dict(macro_vars)
    if vars_override:
        mv.update(vars_override)
    settings = _JinjaObj({
        "stepper_x": _JinjaObj({"position_endstop": 278.5, "position_min": -19.5, "position_max": 278.5}),
        "stepper_y": _JinjaObj({"position_endstop": -6.0, "position_min": -6.0, "position_max": 277.0}),
        "stepper_z": _JinjaObj({"position_max": 262.0}),
        "safe_z_home": _JinjaObj({"home_xy_position": (127.0, 127.0), "speed": 200.0, "z_hop": 15.0, "z_hop_speed": 8.0}),
        "force_move": _JinjaObj({"enable_force_move": enable_force_move}),
        "tmc2209 stepper_x": _JinjaObj({"run_current": 1.5, "hold_current": 1.1}),
        "tmc2209 stepper_y": _JinjaObj({"run_current": 1.7, "hold_current": 0.8}),
    })
    env = dict(mv)
    env["params"] = _JinjaObj(params)
    env["printer"] = _JinjaObj({
        "toolhead": _JinjaObj({"homed_axes": homed_axes, "position": list(pos)}),
        "configfile": _JinjaObj({"settings": settings}),
        "print_stats": _JinjaObj({"state": state}),
        "gcode_macro RESUME": _JinjaObj({"park_z": park_z}),
        "gcode_macro _OK_PLOT": _JinjaObj({"active": plot, "pen_fitted": 0, "mark_valid": 0}),
    })
    env["action_raise_error"] = _raise_error
    tokens = re.split(r"(\{%[\s\S]*?%\}|\{[\s\S]*?\})", g28_script)
    out = []
    stack = [True]
    def _stack_ok():
        return all((s if isinstance(s, bool) else s[1]) for s in stack)
    for tok in tokens:
        if not tok:
            continue
        if tok.startswith("{%") and tok.endswith("%}"):
            stmt = tok[2:-2].strip()
            if stmt.startswith("set "):
                if _stack_ok():
                    lhs, rhs = stmt[4:].split("=", 1)
                    env[lhs.strip()] = _eval_jinja_expr(rhs.strip(), env)
            elif stmt.startswith("if "):
                parent_ok = _stack_ok()
                cond = bool(_eval_jinja_expr(stmt[3:].strip(), env)) if parent_ok else False
                stack.append([parent_ok, cond, cond])  # [parent, active, ever_matched]
            elif stmt.startswith("elif "):
                parent_ok, _, ever = stack[-1]
                cond = (bool(_eval_jinja_expr(stmt[5:].strip(), env)) if (parent_ok and not ever) else False)
                stack[-1] = [parent_ok, cond, ever or cond]
            elif stmt == "else":
                parent_ok, _, ever = stack[-1]
                stack[-1] = [parent_ok, parent_ok and (not ever), True]
            elif stmt == "endif":
                stack.pop()
            else:
                raise AssertionError(f"Unsupported tag: {stmt}")
        elif tok.startswith("{") and tok.endswith("}"):
            if _stack_ok():
                out.append(str(_eval_jinja_expr(tok[1:-1].strip(), env)))
        else:
            if _stack_ok():
                out.append(tok)
    return [ln.strip() for ln in "".join(out).splitlines() if ln.strip() and not ln.strip().startswith("#")]

# Test A (H-01): Plain G28 when XYZ already homed -> homes Z ONLY (G28.1 Z), does NOT move/home XY or pause 2s
lines_a = render_g28(homed_axes="xyz", pos=(127.0, 127.0, 15.0))
assert "G28.1 Z" in lines_a, f"Duz G28 xyz home'dayken Z'yi home etmeliydi: {lines_a}"
assert not any(l.startswith(("G28.1 X", "G28.1 Y")) or l == "G28.1" for l in lines_a), f"XY surulmemeliydi: {lines_a}"
assert not any(l.startswith("G4 ") or l.startswith("SET_TMC_CURRENT") for l in lines_a), f"Gereksiz TMC/G4: {lines_a}"

# Test B (H-02): G28 X Y when Z NOT homed & enable_force_move=False -> NO XY pre-move before G28.1
lines_b = render_g28(homed_axes="xy", pos=(278.5, -6.0, 0.0), params={"X": "", "Y": ""}, enable_force_move=False)
idx_g28_b = lines_b.index("G28.1 X Y")
assert not any(l.startswith("G1 ") for l in lines_b[:idx_g28_b]), f"Z home degilken (force_move=False) XY on hareketi yapilmamaliydi: {lines_b}"

# Test C (H-02, H-03, H-05, S-01): G28 X Y when Z NOT homed & pos[2] < z_hop & enable_force_move=True -> FORCE_MOVE Z (with ACCEL=300.0) + XY pre-backoff + SET_STEPPER_ENABLE + M400 + G4 P2000 + M400 + G28.1 X Y + post-backoff + restore
lines_c = render_g28(homed_axes="xy", pos=(278.5, -6.0, 0.0), params={"X": "", "Y": ""}, enable_force_move=True)
idx_fm = lines_c.index("FORCE_MOVE STEPPER=stepper_z DISTANCE=5.0 VELOCITY=8.0 ACCEL=300.0")
idx_pre = next(i for i, l in enumerate(lines_c) if l.startswith("G1 X-10.000 Y10.000"))
idx_en_x = lines_c.index("SET_STEPPER_ENABLE STEPPER=stepper_x ENABLE=1")
idx_en_y = lines_c.index("SET_STEPPER_ENABLE STEPPER=stepper_y ENABLE=1")
idx_g4 = lines_c.index("G4 P2000")
idx_g28_c = lines_c.index("G28.1 X Y")
assert idx_fm < idx_pre < idx_en_x < idx_en_y < idx_g4 < idx_g28_c, lines_c
assert lines_c[idx_g4 - 1].startswith("SET_TMC_CURRENT")
assert lines_c[idx_g4 + 1] == "M400", f"H-03: G4 P2000 sonrasinda M400 olmali: {lines_c}"
assert lines_c[idx_en_y + 1] == "M400", f"H-03: SET_STEPPER_ENABLE sonrasinda M400 olmali: {lines_c}"
assert any(l == "G1 X-10.000 Y10.000 F6000.0" for l in lines_c[idx_g28_c + 1:]), lines_c
assert any(l == "SET_TMC_CURRENT STEPPER=stepper_y CURRENT=1.700 HOLDCURRENT=0.800" for l in lines_c[idx_g28_c + 1:]), lines_c

# Test G (S-01): G28 X Y when Z NOT homed BUT pos[2] >= z_hop (already lifted 15mm by SafeZHoming) -> skips redundant FORCE_MOVE while keeping XY pre-backoff
lines_g = render_g28(homed_axes="xy", pos=(278.5, -6.0, 15.0), params={"X": "", "Y": ""}, enable_force_move=True)
assert not any(l.startswith("FORCE_MOVE") for l in lines_g), f"S-01: pos[2] >= z_hop iken FORCE_MOVE yapilmamaliydi: {lines_g}"
assert any(l.startswith("G1 X-10.000 Y10.000") for l in lines_g[:lines_g.index("G28.1 X Y")]), lines_g

# Test D (H-03): Cold boot G28 (homed_axes="") -> enables steppers, M400, G4 P2000, M400, G28.1
lines_d = render_g28(homed_axes="")
assert "SET_STEPPER_ENABLE STEPPER=stepper_x ENABLE=1" in lines_d
assert "SET_STEPPER_ENABLE STEPPER=stepper_y ENABLE=1" in lines_d
assert "G4 P2000" in lines_d and "G28.1" in lines_d
assert lines_d[lines_d.index("G4 P2000") + 1] == "M400"

# Test E (H-05): After failed G28.1 (tmc_override_active=True), next G28 Z restores TMC currents & clears flag
lines_e = render_g28(homed_axes="xyz", params={"Z": ""}, vars_override={"tmc_override_active": True})
assert "G28.1 Z" in lines_e
assert "SET_TMC_CURRENT STEPPER=stepper_x CURRENT=1.500 HOLDCURRENT=1.100" in lines_e
assert "SET_TMC_CURRENT STEPPER=stepper_y CURRENT=1.700 HOLDCURRENT=0.800" in lines_e
assert "SET_GCODE_VARIABLE MACRO=G28 VARIABLE=tmc_override_active VALUE=False" in lines_e

# Test F (H-07): _ok_home_idle (when skip_homed_z=True) has M400 before RESTORE_GCODE_STATE
lines_f = render_g28(homed_axes="xyz", pos=(50.0, 50.0, 5.0), vars_override={"skip_homed_z": True})
idx_rest = lines_f.index("RESTORE_GCODE_STATE NAME=_ok_home_idle MOVE=0")
assert lines_f[idx_rest - 1] == "M400", f"H-07: _ok_home_idle icinde M400 olmali: {lines_f}"

# Test H: a paused part stands where Z is homed -> G28 / G28 Z refused; X Y, a pause before homing, a drawing and any other state are not
def g28_refused(**kw):
    try:
        lines = render_g28(homed_axes="xyz", pos=(127.0, 127.0, 15.0), **kw)
    except _Refused:
        return True
    assert any(l.startswith("G28.1") for l in lines), lines
    return False
for prm, st, pz, plot, want in (({}, "paused", 25.0, 0, True), ({"Z": ""}, "paused", 25.0, 0, True), ({"X": "", "Z": ""}, "paused", 25.0, 0, True),
                                ({}, "paused", -1000, 0, False), ({}, "paused", 25.0, 1, False), ({}, "printing", 25.0, 0, False),
                                ({}, "standby", 25.0, 0, False), ({}, "cancelled", 25.0, 0, False)):
    assert g28_refused(params=prm, state=st, park_z=pz, plot=plot) is want, (prm, st, pz, plot)
assert "G28.1 X Y" in render_g28(homed_axes="", params={"X": "", "Y": ""}, state="paused", park_z=25.0)

# 2. Verify T3 macro overrides merge cleanly with mainsail + printer_generic_macros + K3
for sec_name, exp_rename in (("gcode_macro PAUSE", "BASE_PAUSE"), ("gcode_macro RESUME", "BASE_RESUME")):
    assert cfg.has_section(sec_name), f"Eksik bolum: {sec_name}"
    assert cfg.getsection(sec_name).get("rename_existing") == exp_rename
res_sec = cfg.getsection("gcode_macro RESUME")
assert res_sec.getint("variable_default_purge") == 80
assert res_sec.getint("variable_restore_idle_timeout") == 0  # inherited from mainsail.cfg
assert cfg.getsection("gcode_macro PURGE_IN_CHUNKS").getfloat("variable_max_chunk_length") == 150.0
assert cfg.getsection("gcode_macro G9111").getint("variable_purge_retract") == 3
for sec in cfg.get_prefix_sections("gcode_macro "):
    for opt in sec.get_prefix_options("variable_"):
        ast.literal_eval(sec.get(opt))

# 2b. Verify real safe_z_home loads cleanly without conflict
szh = safe_z_home.load_config(cfg.getsection("safe_z_home"))
assert (szh.home_x_pos, szh.home_y_pos) == (127.0, 127.0)
assert szh.z_hop == 15.0

# 3. Verify SAVE_CONFIG conflict rule passes
regular_fc, _ = pconfig.autosave.load_main_config()
pconfig.autosave._disallow_include_conflicts(regular_fc)

# 4. Negative test: homing_override + safe_z_home together MUST fail in Klipper
homing_cfg = os.path.join(os.path.dirname(cfg_path), "open_kobra_homing.cfg")
with open(homing_cfg, "a", encoding="utf-8") as fh:
    fh.write("\n[homing_override]\ngcode:\n    G28\n")
bad_cfg = pconfig.read_main_config()
try:
    safe_z_home.load_config(bad_cfg.getsection("safe_z_home"))
    raise AssertionError("homing_override ve safe_z_home birlikte hata uretmeliydi")
except configfile.error as exc:
    msg = str(exc)
    if "homing_override and safe_z_homing cannot be used simultaneously" not in msg:
        raise AssertionError("Beklenmeyen hata metni: %r" % (msg,))
PY
pass "refs/klipper ayrıştırıcı yükleme ve safe_z_home/homing_override çakışma testleri geçti"
fi

echo "19. Açılış kurtarma (rescue) katmanı: stok kopya, start.sh kancası, onarım ve kademeli izleyici testleri..."
RES_BIN="$WORK/rescue_mock_bin"
mkdir -p "$RES_BIN"

REAL_MD5SUM=$(command -v md5sum)
cat > "$RES_BIN/md5sum" <<EOF
#!/bin/sh
TARGET="\${1:-}"
[ -n "\${MD5_CALL_LOG:-}" ] && printf '%s\\n' "\$TARGET" >> "\$MD5_CALL_LOG"
if [ -f "\$TARGET" ]; then
    HEAD_VAL=\$(head -n 1 "\$TARGET" 2>/dev/null || true)
    case "\$HEAD_VAL" in
        STOCK_VALID_gkapi) printf '25b5e89b7f25ebcb0e45f26dac5fabe6  %s\n' "\$TARGET"; exit 0 ;;
        STOCK_VALID_K3SysUi) printf '61ef528ac60075a4c2faf5fa0e30a90f  %s\n' "\$TARGET"; exit 0 ;;
        STOCK_VALID_gklib) printf '004813e067410f0feb9838957d96a387  %s\n' "\$TARGET"; exit 0 ;;
        STOCK_VALID_gkcam) printf '8e82e25a315621d552e3b39436516fb1  %s\n' "\$TARGET"; exit 0 ;;
        STOCK_VALID_gkcam) printf '8e82e25a315621d552e3b39436516fb1  %s\n' "\$TARGET"; exit 0 ;;
    esac
fi
exec "$REAL_MD5SUM" "\$@"
EOF
chmod +x "$RES_BIN/md5sum"

# 19a. Install idempotency, stock content + Rinkhals block preservation, verified stock copy, byte-for-byte uninstall
RES_ROOT="$WORK/rescue_root"
make_fake_root "$RES_ROOT"
mkdir -p "$RES_ROOT/useremain/dev" "$RES_ROOT/userdata/app/gk"
printf '2.4.6.7\n' > "$RES_ROOT/useremain/dev/version"
if [ -f "$PROJECT_ROOT/rescue/manifests/K3_2.4.6.7.start.sh" ]; then
    cp "$PROJECT_ROOT/rescue/manifests/K3_2.4.6.7.start.sh" "$RES_ROOT/userdata/app/gk/start.sh"
else
    printf 'export LD_LIBRARY_PATH=/userdata/app/gk:$LD_LIBRARY_PATH\n./gklib -a /tmp/unix_uds1 printer.cfg &\n./K3SysUi &\n' > "$RES_ROOT/userdata/app/gk/start.sh"
fi
if [ -f "$REFS_ROOT/Rinkhals/files/start.sh.patch" ]; then
    cat "$REFS_ROOT/Rinkhals/files/start.sh.patch" >> "$RES_ROOT/userdata/app/gk/start.sh"
else
    # Same shape as Rinkhals' files/start.sh.patch
    printf '# Rinkhals/begin\nif [ -f /useremain/rinkhals/start-rinkhals.sh ]; then\n    echo Rinkhals is installed, starting...\n    chmod +x /useremain/rinkhals/start-rinkhals.sh\n    /useremain/rinkhals/start-rinkhals.sh\nfi\n# Rinkhals/end\n' >> "$RES_ROOT/userdata/app/gk/start.sh"
fi
chmod +x "$RES_ROOT/userdata/app/gk/start.sh"
cp "$RES_ROOT/userdata/app/gk/start.sh" "$WORK/orig_start_sh"

printf 'STOCK_VALID_gkapi\n' > "$RES_ROOT/userdata/app/gk/gkapi"
printf 'STOCK_VALID_K3SysUi\n' > "$RES_ROOT/userdata/app/gk/K3SysUi"
printf 'STOCK_VALID_gklib\n' > "$RES_ROOT/userdata/app/gk/gklib"
printf 'STOCK_VALID_gkcam\n' > "$RES_ROOT/userdata/app/gk/gkcam"
chmod +x "$RES_ROOT/userdata/app/gk/gkcam"
printf 'STOCK_VALID_gkcam\n' > "$RES_ROOT/userdata/app/gk/gkcam"
chmod +x "$RES_ROOT/userdata/app/gk/gkcam"
chmod +x "$RES_ROOT/userdata/app/gk/gkapi" "$RES_ROOT/userdata/app/gk/K3SysUi" "$RES_ROOT/userdata/app/gk/gklib"

PATH="$RES_BIN:$PATH" run_swu_on_fake_root "$INSTALL_SWU" "$RES_ROOT" >/dev/null || fail "Kurtarma katmanı ilk kurulum başarısız"
[ -x "$RES_ROOT/useremain/open-kobra/rescue/rescue.sh" ] || fail "rescue.sh kurulmadı"
[ -f "$RES_ROOT/useremain/open-kobra/rescue/start.sh.orig" ] || fail "start.sh.orig yedeği alınmadı"
cmp -s "$RES_ROOT/useremain/open-kobra/rescue/start.sh.orig" "$WORK/orig_start_sh" || fail "start.sh.orig stok içerikle eşleşmiyor"
[ -f "$RES_ROOT/useremain/open-kobra/rescue/stock/2.4.6.7/.verified" ] || fail "Stok kopya .verified işareti oluşturulmadı"
[ ! -e "$RES_ROOT/useremain/open-kobra/rescue/binary_repair.disabled" ] || fail "Doğrulanmış kurulumda binary_repair.disabled olmamalıydı"
cmp -s "$RES_ROOT/useremain/open-kobra/rescue/stock/2.4.6.7/gkapi" "$RES_ROOT/userdata/app/gk/gkapi" || fail "Stok gkapi kopyası eşleşmiyor"
cmp -s "$RES_ROOT/useremain/open-kobra/rescue/stock/2.4.6.7/K3SysUi" "$RES_ROOT/userdata/app/gk/K3SysUi" || fail "Stok K3SysUi kopyası eşleşmiyor"
cmp -s "$RES_ROOT/useremain/open-kobra/rescue/stock/2.4.6.7/gklib" "$RES_ROOT/userdata/app/gk/gklib" || fail "Stok gklib kopyası eşleşmiyor"

FIRST_LINE=$(head -n 1 "$RES_ROOT/userdata/app/gk/start.sh")
[ "$FIRST_LINE" = "# open-kobra-rescue/begin" ] || fail "start.sh kancası en başa eklenmemiş: $FIRST_LINE"
has_lit "$RES_ROOT/userdata/app/gk/start.sh" "# Rinkhals/begin" || fail "Rinkhals/begin korunmalıydı"
has_lit "$RES_ROOT/userdata/app/gk/start.sh" "# Rinkhals/end" || fail "Rinkhals/end korunmalıydı"
has_lit "$RES_ROOT/userdata/app/gk/start.sh" "./K3SysUi &" || fail "Stok K3SysUi satırı korunmalıydı"

# Second install must be idempotent (single rescue block)
PATH="$RES_BIN:$PATH" run_swu_on_fake_root "$INSTALL_SWU" "$RES_ROOT" >/dev/null || fail "Kurtarma katmanı ikinci kurulum başarısız"
BLK_CNT=$(count_lit "$RES_ROOT/userdata/app/gk/start.sh" "# open-kobra-rescue/begin")
[ "$BLK_CNT" = "1" ] || fail "İki kurulum sonrası start.sh içinde tam 1 blok olmalıydı (gelen: $BLK_CNT)"
cmp -s "$RES_ROOT/useremain/open-kobra/rescue/start.sh.orig" "$WORK/orig_start_sh" || fail "İkinci kurulum start.sh.orig dosyasını bozmamalıydı"

# 19b. Boot binary repair (truncated gkapi + leftover .original/.patch preserved and logged)
printf 'HALF_WRITTEN_CORRUPT' > "$RES_ROOT/userdata/app/gk/gkapi"
chmod -x "$RES_ROOT/userdata/app/gk/gkapi" 2>/dev/null || true
printf 'LEFT_ORIG\n' > "$RES_ROOT/userdata/app/gk/gkapi.original"
printf 'LEFT_PATCH\n' > "$RES_ROOT/userdata/app/gk/gkapi.patch"
PATH="$RES_BIN:$PATH" OPEN_KOBRA_ROOT="$RES_ROOT" OPEN_KOBRA_RESCUE_NO_WATCH=1 \
    sh "$RES_ROOT/useremain/open-kobra/rescue/rescue.sh" boot || fail "rescue.sh boot başarısız"
has_line "$RES_ROOT/userdata/app/gk/gkapi" "STOCK_VALID_gkapi" || fail "Kesilmiş gkapi boot sırasında onarılmadı"
[ -x "$RES_ROOT/userdata/app/gk/gkapi" ] || fail "Onarılan gkapi çalıştırılabilir (+x) olmalı"
[ -f "$RES_ROOT/userdata/app/gk/gkapi.original" ] || fail "Artık gkapi.original silinmemeliydi"
has_lit "$RES_ROOT/useremain/open-kobra/rescue/rescue.log" "gkapi.original" || fail "Artık gkapi.original günlüğe yazılmalıydı"

# 19c. Version mismatch on boot must NOT overwrite binaries (Anycubic update protection)
printf '2.4.7.0\n' > "$RES_ROOT/useremain/dev/version"
printf 'NEW_FIRMWARE_GKAPI\n' > "$RES_ROOT/userdata/app/gk/gkapi"
PATH="$RES_BIN:$PATH" OPEN_KOBRA_ROOT="$RES_ROOT" OPEN_KOBRA_RESCUE_NO_WATCH=1 \
    sh "$RES_ROOT/useremain/open-kobra/rescue/rescue.sh" boot || fail "Sürüm farkında rescue.sh boot 0 dönmeliydi"
has_line "$RES_ROOT/userdata/app/gk/gkapi" "NEW_FIRMWARE_GKAPI" || fail "Farklı firmware sürümünde eski stok ikili üzerine yazılmamalıydı!"
has_lit "$RES_ROOT/useremain/open-kobra/rescue/rescue.log" "2.4.7.0" || fail "Sürüm farkı günlüğe yazılmalıydı"
printf '2.4.6.7\n' > "$RES_ROOT/useremain/dev/version"
printf 'STOCK_VALID_gkapi\n' > "$RES_ROOT/userdata/app/gk/gkapi"

# 19d. Uninstall removes rescue block and restores start.sh byte-for-byte + removes /useremain/open-kobra/rescue
run_swu_on_fake_root "$UNINSTALL_SWU" "$RES_ROOT" >/dev/null || fail "Kurtarma katmanı kaldırma başarısız"
if has_lit "$RES_ROOT/userdata/app/gk/start.sh" "# open-kobra-rescue/begin"; then
    fail "Kaldırma sonrası start.sh içinde kurtarma bloğu kalmış"
fi
cmp -s "$RES_ROOT/userdata/app/gk/start.sh" "$WORK/orig_start_sh" || fail "Kaldırma sonrası start.sh bayt bayt orijinaline dönmedi"
[ ! -e "$RES_ROOT/useremain/open-kobra/rescue" ] || fail "Kaldırma sonrası /useremain/open-kobra/rescue temizlenmedi"

# 19e. MD5 mismatch on install: no stock copy created, binary repair disabled, warning logged, install STILL succeeds
RES_BAD_MD5="$WORK/rescue_bad_md5"
make_fake_root "$RES_BAD_MD5"
mkdir -p "$RES_BAD_MD5/useremain/dev" "$RES_BAD_MD5/userdata/app/gk"
printf '2.4.6.7\n' > "$RES_BAD_MD5/useremain/dev/version"
cp "$WORK/orig_start_sh" "$RES_BAD_MD5/userdata/app/gk/start.sh"
printf 'MODIFIED_OR_PATCHED_GKAPI\n' > "$RES_BAD_MD5/userdata/app/gk/gkapi"
printf 'STOCK_VALID_K3SysUi\n' > "$RES_BAD_MD5/userdata/app/gk/K3SysUi"
printf 'STOCK_VALID_gklib\n' > "$RES_BAD_MD5/userdata/app/gk/gklib"
PATH="$RES_BIN:$PATH" run_swu_on_fake_root "$INSTALL_SWU" "$RES_BAD_MD5" >/dev/null || fail "MD5 uyuşmazlığında kurulum başarısız sayılmamalıydı"
[ ! -e "$RES_BAD_MD5/useremain/open-kobra/rescue/stock/2.4.6.7/gkapi" ] || fail "MD5 uyuşmazlığında stok kopya oluşturulmamalıydı"
[ ! -e "$RES_BAD_MD5/useremain/open-kobra/rescue/stock/2.4.6.7/.verified" ] || fail "MD5 uyuşmazlığında .verified olmamalıydı"
[ -f "$RES_BAD_MD5/useremain/open-kobra/rescue/binary_repair.disabled" ] || fail "MD5 uyuşmazlığında binary_repair.disabled işaretlenmeliydi"
has_lit "$RES_BAD_MD5/useremain/rinkhals/open-kobra-install.log" "ikili onarımı devre dışı" || fail "MD5 uyuşmazlığı kurulum günlüğüne yazılmalıydı"
has_lit "$RES_BAD_MD5/useremain/open-kobra/rescue/rescue.log" "ikili onarımı devre dışı" || fail "MD5 uyuşmazlığı rescue.log'a yazılmalıydı"

# 19f. Watcher tests (healthy K3SysUi, healthy kobra_screen via /proc, 1st/2nd/3rd failure, printing/paused, log trim)
W_ROOT="$WORK/rescue_watch_root"
make_fake_root "$W_ROOT"
mkdir -p "$W_ROOT/useremain/dev" "$W_ROOT/userdata/app/gk" "$W_ROOT/proc"
printf '2.4.6.7\n' > "$W_ROOT/useremain/dev/version"
cp "$WORK/orig_start_sh" "$W_ROOT/userdata/app/gk/start.sh"
printf 'STOCK_VALID_gkapi\n' > "$W_ROOT/userdata/app/gk/gkapi"
printf 'STOCK_VALID_K3SysUi\n' > "$W_ROOT/userdata/app/gk/K3SysUi"
printf 'STOCK_VALID_gklib\n' > "$W_ROOT/userdata/app/gk/gklib"
printf 'STOCK_VALID_gkcam\n' > "$W_ROOT/userdata/app/gk/gkcam"
chmod +x "$W_ROOT/userdata/app/gk/gkcam"
printf 'STOCK_VALID_gkcam\n' > "$W_ROOT/userdata/app/gk/gkcam"
chmod +x "$W_ROOT/userdata/app/gk/gkcam"
PATH="$RES_BIN:$PATH" run_swu_on_fake_root "$INSTALL_SWU" "$W_ROOT" >/dev/null

W_BIN="$WORK/watch_mock_bin"
mkdir -p "$W_BIN"
cat > "$W_BIN/pidof" <<'EOF'
#!/bin/sh
case "${1:-}" in
    K3SysUi)
        [ "${MOCK_K3SYSUI_ALIVE:-0}" = "1" ] && { printf '1234\n'; exit 0; }
        ;;
    kobra_screen)
        [ "${MOCK_KOBRA_ALIVE:-0}" = "1" ] && { printf '2345\n'; exit 0; }
        ;;
esac
exit 1
EOF
cat > "$W_BIN/reboot" <<'EOF'
#!/bin/sh
printf 'reboot\n' >> "${MOCK_REBOOT_LOG:?}"
exit 0
EOF
cat > "$W_BIN/wget" <<'EOF'
#!/bin/sh
printf '%s\n' "${MOCK_MOONRAKER_JSON:-}"
exit 0
EOF
chmod +x "$W_BIN/pidof" "$W_BIN/reboot" "$W_BIN/wget"

REBOOT_LOG="$WORK/mock_reboots.log"
WATCH_SH="$W_ROOT/useremain/open-kobra/rescue/rescue.sh"

# Healthy K3SysUi -> resets state from 2 to 0, no reboot
printf '2\n' > "$W_ROOT/useremain/open-kobra/rescue/state"
: > "$REBOOT_LOG"
PATH="$W_BIN:$RES_BIN:$PATH" \
    OPEN_KOBRA_ROOT="$W_ROOT" \
    OPEN_KOBRA_RESCUE_INITIAL_DELAY=0 \
    OPEN_KOBRA_RESCUE_RECHECK_DELAY=0 \
    MOCK_K3SYSUI_ALIVE=1 \
    MOCK_REBOOT_LOG="$REBOOT_LOG" \
    sh "$WATCH_SH" watch || fail "Sağlıklı izleyici başarısız"
[ "$(tr -d ' \t\r\n' < "$W_ROOT/useremain/open-kobra/rescue/state")" = "0" ] || fail "Sağlıklı durumda state sıfırlanmalıydı"
[ ! -s "$REBOOT_LOG" ] || fail "Sağlıklı durumda reboot çağrılmamalıydı"

# Healthy kobra_screen detected via /proc/<pid>/cmdline (python3 -m kobra_screen)
sleep 30 &
LIVE_PID=$!
mkdir -p "$W_ROOT/proc/$LIVE_PID"
printf 'python3\0-m\0kobra_screen\0--host\0127.0.0.1\0' > "$W_ROOT/proc/$LIVE_PID/cmdline"
printf '1\n' > "$W_ROOT/useremain/open-kobra/rescue/state"
PATH="$W_BIN:$RES_BIN:$PATH" \
    OPEN_KOBRA_ROOT="$W_ROOT" \
    OPEN_KOBRA_RESCUE_INITIAL_DELAY=0 \
    OPEN_KOBRA_RESCUE_RECHECK_DELAY=0 \
    MOCK_K3SYSUI_ALIVE=0 \
    MOCK_KOBRA_ALIVE=0 \
    MOCK_REBOOT_LOG="$REBOOT_LOG" \
    sh "$WATCH_SH" watch || fail "kobra_screen /proc sağlıklı izleyici başarısız"
kill "$LIVE_PID" 2>/dev/null || true
wait "$LIVE_PID" 2>/dev/null || true
rm -rf "$W_ROOT/proc/$LIVE_PID"
[ "$(tr -d ' \t\r\n' < "$W_ROOT/useremain/open-kobra/rescue/state")" = "0" ] || fail "kobra_screen ayakta iken state sıfırlanmalıydı"
[ ! -s "$REBOOT_LOG" ] || fail "kobra_screen ayakta iken reboot çağrılmamalıydı"

# Active print (printing & paused) -> NO action, NO reboot
: > "$W_ROOT/useremain/home/rinkhals/apps/kobra-screen/.enabled"
for PSTATE in printing paused; do
    : > "$REBOOT_LOG"
    PATH="$W_BIN:$RES_BIN:$PATH" \
        OPEN_KOBRA_ROOT="$W_ROOT" \
        OPEN_KOBRA_RESCUE_INITIAL_DELAY=0 \
        OPEN_KOBRA_RESCUE_RECHECK_DELAY=0 \
        MOCK_K3SYSUI_ALIVE=0 \
        MOCK_KOBRA_ALIVE=0 \
        MOCK_MOONRAKER_JSON="{\"result\":{\"status\":{\"print_stats\":{\"state\":\"$PSTATE\"}}}}" \
        MOCK_REBOOT_LOG="$REBOOT_LOG" \
        sh "$WATCH_SH" watch
    [ ! -s "$REBOOT_LOG" ] || fail "$PSTATE durumunda reboot çağrılmamalıydı"
    [ ! -e "$W_ROOT/useremain/home/rinkhals/apps/kobra-screen/.disabled" ] || fail "$PSTATE durumunda kobra-screen kapatılmamalıydı"
    [ ! -e "$W_ROOT/useremain/rinkhals/.disable-rinkhals" ] || fail "$PSTATE durumunda .disable-rinkhals oluşturulmamalıydı"
    [ "$(tr -d ' \t\r\n' < "$W_ROOT/useremain/open-kobra/rescue/state")" = "0" ] || fail "$PSTATE durumunda state değişmemeliydi"
done

# PK-R04: default (no auto_recovery.enabled): UI missing + Moonraker reachable + not printing -> repair what is safe, but
# NEVER reboot and NEVER touch Rinkhals; the failure counter does not move.
printf '0\n' > "$W_ROOT/useremain/open-kobra/rescue/state"
: > "$REBOOT_LOG"
printf 'BROKEN_GKAPI' > "$W_ROOT/userdata/app/gk/gkapi"
PATH="$W_BIN:$RES_BIN:$PATH" \
    OPEN_KOBRA_ROOT="$W_ROOT" OPEN_KOBRA_RESCUE_INITIAL_DELAY=0 OPEN_KOBRA_RESCUE_RECHECK_DELAY=0 \
    MOCK_MOONRAKER_JSON='{"result":{"status":{"print_stats":{"state":"standby"}}}}' MOCK_REBOOT_LOG="$REBOOT_LOG" \
    sh "$WATCH_SH" watch
[ ! -s "$REBOOT_LOG" ] || fail "PK-R04: varsayılanda izleyici reboot ÇAĞIRMAMALI"
[ ! -e "$W_ROOT/useremain/rinkhals/.disable-rinkhals" ] || fail "PK-R04: varsayılanda .disable-rinkhals oluşturulmamalı"
[ ! -e "$W_ROOT/useremain/home/rinkhals/apps/kobra-screen/.disabled" ] || fail "PK-R04: varsayılanda kobra-screen kapatılmamalı"
[ "$(tr -d ' \t\r\n' < "$W_ROOT/useremain/open-kobra/rescue/state")" = "0" ] || fail "PK-R04: varsayılanda hata sayacı artmamalı"
has_line "$W_ROOT/userdata/app/gk/gkapi" "STOCK_VALID_gkapi" || fail "PK-R04: güvenli ikili onarımı yine yapılmalı"
has_lit "$W_ROOT/useremain/open-kobra/rescue/rescue.log" "Otomatik kurtarma KAPALI" || fail "PK-R04: günlükte kapalı bilgisi yok"
# opt-in marker present but Moonraker unreachable (empty answer): fail-closed, nothing happens
: > "$W_ROOT/useremain/open-kobra/rescue/auto_recovery.enabled"
for MRJ in "" "garbage"; do
    PATH="$W_BIN:$RES_BIN:$PATH" \
        OPEN_KOBRA_ROOT="$W_ROOT" OPEN_KOBRA_RESCUE_INITIAL_DELAY=0 OPEN_KOBRA_RESCUE_RECHECK_DELAY=0 \
        MOCK_MOONRAKER_JSON="$MRJ" MOCK_REBOOT_LOG="$REBOOT_LOG" \
        sh "$WATCH_SH" watch
    [ ! -s "$REBOOT_LOG" ] || fail "PK-R04: Moonraker erişilemezken reboot çağrılmamalı ('$MRJ')"
    [ ! -e "$W_ROOT/useremain/rinkhals/.disable-rinkhals" ] || fail "PK-R04: Moonraker erişilemezken .disable-rinkhals oluşturulmamalı"
    [ "$(tr -d ' \t\r\n' < "$W_ROOT/useremain/open-kobra/rescue/state")" = "0" ] || fail "PK-R04: Moonraker erişilemezken sayaç artmamalı"
done
has_lit "$W_ROOT/useremain/open-kobra/rescue/rescue.log" "fail-closed" || fail "PK-R04: fail-closed günlüğü yok"
# opt-in + reachable + idle, but gklib / klippy is alive: strong evidence missing -> no action
sleep 30 &
ALIVE_PID=$!
mkdir -p "$W_ROOT/proc/$ALIVE_PID"
printf 'gklib\n' > "$W_ROOT/proc/$ALIVE_PID/comm"
PATH="$W_BIN:$RES_BIN:$PATH" \
    OPEN_KOBRA_ROOT="$W_ROOT" OPEN_KOBRA_RESCUE_INITIAL_DELAY=0 OPEN_KOBRA_RESCUE_RECHECK_DELAY=0 \
    MOCK_MOONRAKER_JSON='{"result":{"status":{"print_stats":{"state":"standby"}}}}' MOCK_REBOOT_LOG="$REBOOT_LOG" \
    sh "$WATCH_SH" watch
[ ! -s "$REBOOT_LOG" ] || fail "PK-R04: gklib ayaktayken otomatik kurtarma tetiklenmemeli"
printf 'python\0-m\0klippy\0-a\0/tmp/unix_uds1\0' > "$W_ROOT/proc/$ALIVE_PID/cmdline"
printf 'python3\n' > "$W_ROOT/proc/$ALIVE_PID/comm"
PATH="$W_BIN:$RES_BIN:$PATH" \
    OPEN_KOBRA_ROOT="$W_ROOT" OPEN_KOBRA_RESCUE_INITIAL_DELAY=0 OPEN_KOBRA_RESCUE_RECHECK_DELAY=0 \
    MOCK_MOONRAKER_JSON='{"result":{"status":{"print_stats":{"state":"standby"}}}}' MOCK_REBOOT_LOG="$REBOOT_LOG" \
    sh "$WATCH_SH" watch
[ ! -s "$REBOOT_LOG" ] || fail "PK-R04: klippy ayaktayken otomatik kurtarma tetiklenmemeli"
kill "$ALIVE_PID" 2>/dev/null || true
wait "$ALIVE_PID" 2>/dev/null || true
rm -rf "$W_ROOT/proc/$ALIVE_PID"

# 1st failure -> re-repairs binary, disables kobra-screen, calls reboot (opt-in cascade only)
: > "$REBOOT_LOG"
printf 'BROKEN_GKAPI' > "$W_ROOT/userdata/app/gk/gkapi"
PATH="$W_BIN:$RES_BIN:$PATH" \
    OPEN_KOBRA_ROOT="$W_ROOT" \
    OPEN_KOBRA_RESCUE_INITIAL_DELAY=0 \
    OPEN_KOBRA_RESCUE_RECHECK_DELAY=0 \
    MOCK_MOONRAKER_JSON='{"result":{"status":{"print_stats":{"state":"standby"}}}}' \
    MOCK_REBOOT_LOG="$REBOOT_LOG" \
    sh "$WATCH_SH" watch
has_line "$W_ROOT/userdata/app/gk/gkapi" "STOCK_VALID_gkapi" || fail "1. hatada ikili onarım çalışmalıydı"
[ -f "$W_ROOT/useremain/home/rinkhals/apps/kobra-screen/.disabled" ] || fail "1. hatada kobra-screen/.disabled oluşturulmalıydı"
[ ! -e "$W_ROOT/useremain/home/rinkhals/apps/kobra-screen/.enabled" ] || fail "1. hatada kobra-screen/.enabled kaldırılmalıydı"
[ "$(tr -d ' \t\r\n' < "$W_ROOT/useremain/open-kobra/rescue/state")" = "1" ] || fail "1. hatada state=1 olmalıydı"
[ "$(wc -l < "$REBOOT_LOG" | tr -d ' ')" = "1" ] || fail "1. hatada 1 kez reboot çağrılmalıydı"
[ ! -e "$W_ROOT/useremain/rinkhals/.disable-rinkhals" ] || fail "1. hatada .disable-rinkhals henüz oluşturulmamalıydı"

# 2nd failure -> creates .disable-rinkhals and calls reboot
: > "$REBOOT_LOG"
PATH="$W_BIN:$RES_BIN:$PATH" \
    OPEN_KOBRA_ROOT="$W_ROOT" \
    OPEN_KOBRA_RESCUE_INITIAL_DELAY=0 \
    OPEN_KOBRA_RESCUE_RECHECK_DELAY=0 \
    MOCK_MOONRAKER_JSON='{"result":{"status":{"print_stats":{"state":"standby"}}}}' \
    MOCK_REBOOT_LOG="$REBOOT_LOG" \
    sh "$WATCH_SH" watch
[ -f "$W_ROOT/useremain/rinkhals/.disable-rinkhals" ] || fail "2. hatada .disable-rinkhals oluşturulmalıydı"
[ "$(tr -d ' \t\r\n' < "$W_ROOT/useremain/open-kobra/rescue/state")" = "2" ] || fail "2. hatada state=2 olmalıydı"
[ "$(wc -l < "$REBOOT_LOG" | tr -d ' ')" = "1" ] || fail "2. hatada 1 kez reboot çağrılmalıydı"

# 3rd failure -> does NOT call reboot (no bootloop)
: > "$REBOOT_LOG"
PATH="$W_BIN:$RES_BIN:$PATH" \
    OPEN_KOBRA_ROOT="$W_ROOT" \
    OPEN_KOBRA_RESCUE_INITIAL_DELAY=0 \
    OPEN_KOBRA_RESCUE_RECHECK_DELAY=0 \
    MOCK_MOONRAKER_JSON='{"result":{"status":{"print_stats":{"state":"standby"}}}}' \
    MOCK_REBOOT_LOG="$REBOOT_LOG" \
    sh "$WATCH_SH" watch
[ "$(tr -d ' \t\r\n' < "$W_ROOT/useremain/open-kobra/rescue/state")" = "3" ] || fail "3. hatada state=3 olmalıydı"
[ ! -s "$REBOOT_LOG" ] || fail "3. hatada reboot ÇAĞRILMAMALIYDI"

# Log size cap (64 KB)
python3 -c 'import sys; open(sys.argv[1], "w").write(("2026-11-16 00:00:00: log line padding\n") * 2500)' "$W_ROOT/useremain/open-kobra/rescue/rescue.log"
PATH="$W_BIN:$RES_BIN:$PATH" \
    OPEN_KOBRA_ROOT="$W_ROOT" \
    OPEN_KOBRA_RESCUE_INITIAL_DELAY=0 \
    OPEN_KOBRA_RESCUE_RECHECK_DELAY=0 \
    MOCK_K3SYSUI_ALIVE=1 \
    MOCK_REBOOT_LOG="$REBOOT_LOG" \
    sh "$WATCH_SH" watch
LOG_SZ=$(wc -c < "$W_ROOT/useremain/open-kobra/rescue/rescue.log" | tr -d ' ')
[ "$LOG_SZ" -le 65536 ] || fail "rescue.log 64 KB sinirini asti ($LOG_SZ bayt)"

# 19g. start.sh hook never stops stock flow when rescue.sh is missing, broken, or times out
HOOK_ROOT="$WORK/rescue_hook_root"
make_fake_root "$HOOK_ROOT"
mkdir -p "$HOOK_ROOT/useremain/dev" "$HOOK_ROOT/userdata/app/gk"
printf '9.9.9.9\n' > "$HOOK_ROOT/useremain/dev/version"
STUBS="$WORK/rt_stubs"
mkdir -p "$STUBS"
for STB in gklib gkapi K3SysUi; do
    printf '#!/bin/sh\nexit 0\n' > "$STUBS/$STB"
    chmod +x "$STUBS/$STB"
done
cat > "$HOOK_ROOT/userdata/app/gk/start.sh" <<'EOF'
: > "${HOOK_STOCK_REACHED:?}"
./gklib -a /tmp/unix_uds1 printer.cfg &
./gkapi &
./K3SysUi &
EOF
printf 'STOCK_VALID_gkapi\n' > "$HOOK_ROOT/userdata/app/gk/gkapi"
printf 'STOCK_VALID_K3SysUi\n' > "$HOOK_ROOT/userdata/app/gk/K3SysUi"
printf 'STOCK_VALID_gklib\n' > "$HOOK_ROOT/userdata/app/gk/gklib"
printf 'STOCK_VALID_gkcam\n' > "$HOOK_ROOT/userdata/app/gk/gkcam"
chmod +x "$HOOK_ROOT/userdata/app/gk/gkcam"
printf 'STOCK_VALID_gkcam\n' > "$HOOK_ROOT/userdata/app/gk/gkcam"
chmod +x "$HOOK_ROOT/userdata/app/gk/gkcam"
PATH="$RES_BIN:$PATH" run_swu_on_fake_root "$INSTALL_SWU" "$HOOK_ROOT" >/dev/null

# Case 1: broken syntax in rescue.sh
printf 'if [ broken\n' > "$HOOK_ROOT/useremain/open-kobra/rescue/rescue.sh"
rm -f "$WORK/hook_reached"
(cd "$STUBS" && OPEN_KOBRA_ROOT="$HOOK_ROOT" HOOK_STOCK_REACHED="$WORK/hook_reached" sh "$HOOK_ROOT/userdata/app/gk/start.sh") || fail "Bozuk rescue.sh start.sh'i durdurmamalıydı"
[ -f "$WORK/hook_reached" ] || fail "Bozuk rescue.sh durumunda stok akış devam etmedi"

# Case 2: a hanging "boot" is cut by the bounded wrapper (real rescue.sh, boot made slow through the test knob)
if command -v timeout >/dev/null 2>&1; then
    cp "$PROJECT_ROOT/rescue/rescue.sh" "$HOOK_ROOT/useremain/open-kobra/rescue/rescue.sh"
    rm -f "$WORK/hook_reached"
    HOOK_T0=$(date +%s)
    (cd "$STUBS" && OPEN_KOBRA_ROOT="$HOOK_ROOT" OPEN_KOBRA_RESCUE_BOOT_TIMEOUT=1 OPEN_KOBRA_RESCUE_TEST_SLEEP=20 HOOK_STOCK_REACHED="$WORK/hook_reached" \
        sh "$HOOK_ROOT/userdata/app/gk/start.sh") || fail "Zaman aşımında start.sh durmamalıydı"
    [ -f "$WORK/hook_reached" ] || fail "Zaman aşımı durumunda stok akış devam etmedi"
    [ $(( $(date +%s) - HOOK_T0 )) -lt 12 ] || fail "Takılan boot sınırsız beklenmemeli"
fi

# Case 3: missing rescue.sh
rm -f "$HOOK_ROOT/useremain/open-kobra/rescue/rescue.sh"
rm -f "$WORK/hook_reached"
(cd "$STUBS" && OPEN_KOBRA_ROOT="$HOOK_ROOT" HOOK_STOCK_REACHED="$WORK/hook_reached" sh "$HOOK_ROOT/userdata/app/gk/start.sh") || fail "Eksik rescue.sh start.sh'i durdurmamalıydı"
[ -f "$WORK/hook_reached" ] || fail "Eksik rescue.sh durumunda stok akış devam etmedi"

pass "Açılış kurtarma (rescue) katmanı kurulum, onarım, izleyici ve dayanıklılık testleri geçti"

echo "20. ACE sürücüsü (ace-driver) kurulum/kaldırma: yedek, atomik kopya, bayt bayt geri alma, sürücüsüz paket..."
FAKE_ACE="$WORK/fake_ace_driver"
mkdir -p "$FAKE_ACE/klippy/extras/ace/__pycache__" "$FAKE_ACE/config"
printf '# fake ace driver package\nVALUE = 1\n' > "$FAKE_ACE/klippy/extras/ace/__init__.py"
printf 'import os\n\n\ndef run():\n    return os.getcwd()\n' > "$FAKE_ACE/klippy/extras/ace/manager.py"
printf 'raise SystemExit(1)  # tests must never be packaged\n' > "$FAKE_ACE/klippy/extras/ace/test_manager.py"
printf 'junk' > "$FAKE_ACE/klippy/extras/ace/__pycache__/manager.cpython-311.pyc"
printf '# fake temperature_ace\nACE_LIMIT_DEBOUNCE_SAMPLES = 3\n' > "$FAKE_ACE/klippy/extras/temperature_ace.py"
printf '# NEW ace_K3.cfg from driver\n[ace]\ntangle_detection: True\n' > "$FAKE_ACE/config/ace_K3.cfg"
printf '9.9.9-test\n' > "$FAKE_ACE/VERSION"

ACE_DIST="$WORK/dist_ace"
OPEN_KOBRA_ACE_DRIVER_SRC="$FAKE_ACE" OPEN_KOBRA_DIST_DIR="$ACE_DIST" "$PROJECT_ROOT/build.sh" > "$WORK/build_ace.log" 2>&1 || fail "Sahte ace-driver ile derleme başarısız"
has_lit "$WORK/build_ace.log" "dahil (3 .py dosyası, sürüm 9.9.9-test)" || fail "Derleme çıktısı ace-driver dahil bilgisini vermedi: $(cat "$WORK/build_ace.log")"
ACE_INSTALL_SWU="$ACE_DIST/install/aGVscF9zb3Nf/update.swu"
extract_swu "$ACE_INSTALL_SWU" "$WORK/unpack_ace"
PAY="$WORK/unpack_ace/update_swu/ace-driver"
cmp -s "$PAY/klippy/extras/ace/manager.py" "$FAKE_ACE/klippy/extras/ace/manager.py" || fail "Paketteki ace/manager.py kaynakla aynı değil"
cmp -s "$PAY/klippy/extras/temperature_ace.py" "$FAKE_ACE/klippy/extras/temperature_ace.py" || fail "Paketteki temperature_ace.py kaynakla aynı değil"
cmp -s "$PAY/config/ace_K3.cfg" "$FAKE_ACE/config/ace_K3.cfg" || fail "Paketteki ace_K3.cfg kaynakla aynı değil"
[ ! -e "$PAY/klippy/extras/ace/test_manager.py" ] || fail "test_*.py pakete sızdı"
[ ! -e "$PAY/klippy/extras/ace/__pycache__" ] || fail "__pycache__ pakete sızdı"
has_lit "$WORK/unpack_ace/update_swu/MANIFEST.md5" "./ace-driver/klippy/extras/ace/manager.py" || fail "MANIFEST.md5 ace-driver dosyalarını kapsamıyor"

ace_make_root() {
    AR="$1"
    make_fake_root "$AR"
    AVK="$AR/useremain/home/rinkhals/apps/vanilla-klipper"
    mkdir -p "$AVK/klippy/extras/ace/__pycache__"
    printf 'ORIGINAL ace __init__\n' > "$AVK/klippy/extras/ace/__init__.py"
    printf 'ORIGINAL file that the driver does not ship\n' > "$AVK/klippy/extras/ace/vanilla_only.py"
    printf 'orig-pyc\000bytes' > "$AVK/klippy/extras/ace/__pycache__/x.pyc"
    printf 'ORIGINAL temperature_ace\n' > "$AVK/klippy/extras/temperature_ace.py"
    printf '# ORIGINAL template ace_K3.cfg\n[ace]\n' > "$AVK/ace_K3.cfg"
    printf '# USER EDITED live ace_K3.cfg\n[ace]\ntangle_detection: False\n' > "$AR/useremain/home/rinkhals/printer_data/config/ace_K3.cfg"
    rm -rf "$AR.snap"
    mkdir -p "$AR.snap"
    cp -PRp "$AVK" "$AR.snap/vanilla-klipper"
    cp -PRp "$AR/useremain/home/rinkhals/printer_data/config/ace_K3.cfg" "$AR.snap/ace_K3.live.cfg"
}

ace_check_installed() {
    AR="$1"
    AVK="$AR/useremain/home/rinkhals/apps/vanilla-klipper"
    ACFG="$AR/useremain/home/rinkhals/printer_data/config"
    cmp -s "$AVK/klippy/extras/ace/__init__.py" "$FAKE_ACE/klippy/extras/ace/__init__.py" || fail "$2: ace/__init__.py sürücüyle aynı değil"
    cmp -s "$AVK/klippy/extras/ace/manager.py" "$FAKE_ACE/klippy/extras/ace/manager.py" || fail "$2: ace/manager.py sürücüyle aynı değil"
    [ ! -e "$AVK/klippy/extras/ace/vanilla_only.py" ] || fail "$2: sürücünün taşımadığı eski dosya kalmış (dizin bütün olarak değişmeli)"
    [ ! -e "$AVK/klippy/extras/ace/__pycache__" ] || fail "$2: eski __pycache__ kalmış"
    cmp -s "$AVK/klippy/extras/temperature_ace.py" "$FAKE_ACE/klippy/extras/temperature_ace.py" || fail "$2: temperature_ace.py sürücüyle aynı değil"
    cmp -s "$AVK/ace_K3.cfg" "$FAKE_ACE/config/ace_K3.cfg" || fail "$2: vanilla ace_K3.cfg şablonu değişmedi"
    cmp -s "$ACFG/ace_K3.cfg" "$AR.snap/ace_K3.live.cfg" || fail "$2: kullanıcının canlı ace_K3.cfg dosyasına dokunulmamalıydı"
    cmp -s "$ACFG/ace_K3.cfg.new" "$FAKE_ACE/config/ace_K3.cfg" || fail "$2: ace_K3.cfg.new sürücü varsayılanlarını içermeli"
    [ "$(tr -d ' \t\r\n' < "$AR/useremain/home/rinkhals/open-kobra/ace-driver.version")" = "9.9.9-test" ] || fail "$2: ace-driver.version yanlış"
    LEFT_ACE_TMP=$(find "$AR/useremain" "$AR/userdata" -name '*.openkobra.*' | head -n 1 || true)
    [ -z "$LEFT_ACE_TMP" ] || fail "$2: geçici dosya kalmış: $LEFT_ACE_TMP"
}

ace_check_restored() {
    AR="$1"
    diff -r "$AR/useremain/home/rinkhals/apps/vanilla-klipper" "$AR.snap/vanilla-klipper" > "$WORK/ace_diff.txt" 2>&1 || fail "$2: vanilla-klipper dizini bayt bayt geri gelmedi: $(cat "$WORK/ace_diff.txt")"
    cmp -s "$AR/useremain/home/rinkhals/printer_data/config/ace_K3.cfg" "$AR.snap/ace_K3.live.cfg" || fail "$2: canlı ace_K3.cfg değişmiş"
    [ ! -e "$AR/useremain/home/rinkhals/printer_data/config/ace_K3.cfg.new" ] || fail "$2: ace_K3.cfg.new temizlenmedi"
    [ ! -e "$AR/useremain/home/rinkhals/open-kobra" ] || fail "$2: open-kobra durum dizini kalmış"
    LEFT_ACE_TMP=$(find "$AR/useremain" -name '*.openkobra.*' | head -n 1 || true)
    [ -z "$LEFT_ACE_TMP" ] || fail "$2: geçici dosya kalmış: $LEFT_ACE_TMP"
}

# 20a. install -> reinstall -> uninstall: originals come back byte-for-byte
ACE_R="$WORK/ace_root"
ace_make_root "$ACE_R"
run_swu_on_fake_root "$ACE_INSTALL_SWU" "$ACE_R" > "$WORK/ace_install1.log" || fail "ACE sürücülü kurulum başarısız"
ace_check_installed "$ACE_R" "kurulum"
has_lit "$ACE_R/useremain/rinkhals/open-kobra-install.log" "yeniden başlatın" || fail "Kurulum günlüğü Klipper yeniden başlatma notunu içermeli"
has_lit "$ACE_R/useremain/rinkhals/open-kobra-install.log" "kendisi yeniden başlatmaz" || fail "Kurulum günlüğü paketin Klipper'ı zorla başlatmadığını söylemeli"
[ -f "$ACE_R/useremain/bak/open-kobra-baseline/ace-orig.md5" ] || fail "Baseline ACE orijinal MD5 manifesti yok"
has_lit "$ACE_R/useremain/bak/open-kobra-baseline/ace-orig.md5" "klippy/extras/ace/vanilla_only.py" || fail "ACE MD5 manifesti orijinal dosyaları içermiyor"
run_swu_on_fake_root "$ACE_INSTALL_SWU" "$ACE_R" > /dev/null || fail "ACE sürücülü yeniden kurulum başarısız"
ace_check_installed "$ACE_R" "yeniden kurulum"
[ -f "$ACE_R/useremain/bak/open-kobra-baseline/files/useremain/home/rinkhals/apps/vanilla-klipper/klippy/extras/ace/vanilla_only.py" ] || fail "Yeniden kurulum baseline'daki vanilla orijinalini ezmemeli"
run_swu_on_fake_root "$UNINSTALL_SWU" "$ACE_R" > "$WORK/ace_uninstall1.log" || fail "ACE sürücülü kaldırma başarısız"
ace_check_restored "$ACE_R" "kaldırma"
has_lit "$WORK/ace_uninstall1.log" "yeniden başlatın" || fail "Kaldırma günlüğü Klipper yeniden başlatma notunu içermeli"

# 20b. baseline taken by a package WITHOUT the ACE step: the vanilla driver must still come back (never be deleted)
ACE_OLDBASE="$WORK/ace_oldbase_root"
ace_make_root "$ACE_OLDBASE"
run_swu_on_fake_root "$INSTALL_SWU" "$ACE_OLDBASE" > /dev/null || fail "Sürücüsüz kurulum başarısız"
[ ! -f "$ACE_OLDBASE/useremain/bak/open-kobra-baseline/ace-orig.md5" ] || fail "Sürücüsüz kurulum ACE manifesti üretmemeli"
run_swu_on_fake_root "$ACE_INSTALL_SWU" "$ACE_OLDBASE" > /dev/null || fail "Eski baseline üstüne ACE sürücülü kurulum başarısız"
ace_check_installed "$ACE_OLDBASE" "eski baseline kurulum"
[ -f "$ACE_OLDBASE/useremain/bak/open-kobra-baseline/ace-orig.md5" ] || fail "Eski baseline ACE orijinalleriyle genişletilmedi"
run_swu_on_fake_root "$UNINSTALL_SWU" "$ACE_OLDBASE" > /dev/null || fail "Eski baseline ile kaldırma başarısız"
ace_check_restored "$ACE_OLDBASE" "eski baseline kaldırma"

# 20c. injected failure inside the ACE step: full rollback, originals intact
ACE_RB="$WORK/ace_rollback_root"
ace_make_root "$ACE_RB"
if OPEN_KOBRA_FAIL_AT=ace_driver run_swu_on_fake_root "$ACE_INSTALL_SWU" "$ACE_RB" >/dev/null 2>&1; then
    fail "ace_driver adımında simüle edilen hata başarısız olmalıydı"
fi
diff -r "$ACE_RB/useremain/home/rinkhals/apps/vanilla-klipper" "$ACE_RB.snap/vanilla-klipper" > "$WORK/ace_diff.txt" 2>&1 || fail "Geri alma sonrası vanilla-klipper değişmiş: $(cat "$WORK/ace_diff.txt")"
cmp -s "$ACE_RB/useremain/home/rinkhals/printer_data/config/ace_K3.cfg" "$ACE_RB.snap/ace_K3.live.cfg" || fail "Geri alma sonrası canlı ace_K3.cfg değişmiş"
[ ! -e "$ACE_RB/useremain/home/rinkhals/printer_data/config/ace_K3.cfg.new" ] || fail "Geri alma ace_K3.cfg.new bırakmamalıydı"

# 20d. power cut inside the ACE step (SIGKILL): reinstall converges, uninstall still restores the originals
for ACE_STAGE in after_ace_dir after_ace_temp after_ace_cfg; do
    ACE_PWR="$WORK/ace_power_$ACE_STAGE"
    ace_make_root "$ACE_PWR"
    if OPEN_KOBRA_CRASH_AFTER="$ACE_STAGE" run_swu_on_fake_root "$ACE_INSTALL_SWU" "$ACE_PWR" >/dev/null 2>&1; then
        fail "ACE kesinti benzetimi ($ACE_STAGE) başarısız dönmeliydi"
    fi
    run_swu_on_fake_root "$ACE_INSTALL_SWU" "$ACE_PWR" >/dev/null || fail "$ACE_STAGE: kesinti sonrası yeniden kurulum başarısız"
    ace_check_installed "$ACE_PWR" "$ACE_STAGE kesinti sonrası"
    run_swu_on_fake_root "$UNINSTALL_SWU" "$ACE_PWR" >/dev/null || fail "$ACE_STAGE: kesinti sonrası kaldırma başarısız"
    ace_check_restored "$ACE_PWR" "$ACE_STAGE kesinti sonrası kaldırma"
done

# 20e. damaged baseline copy of the vanilla driver: uninstall must refuse BEFORE touching anything
ACE_BAD="$WORK/ace_badbase_root"
ace_make_root "$ACE_BAD"
run_swu_on_fake_root "$ACE_INSTALL_SWU" "$ACE_BAD" >/dev/null || fail "Bozuk baseline testi için kurulum başarısız"
printf 'CORRUPTED' > "$ACE_BAD/useremain/bak/open-kobra-baseline/files/useremain/home/rinkhals/apps/vanilla-klipper/klippy/extras/ace/vanilla_only.py"
cp "$ACE_BAD/useremain/home/rinkhals/printer_data/config/printer.klipper.cfg" "$WORK/ace_bad_before.cfg"
if run_swu_on_fake_root "$UNINSTALL_SWU" "$ACE_BAD" >/dev/null 2>&1; then
    fail "Bozuk ACE orijinal yedeğiyle kaldırma reddedilmeliydi"
fi
cmp -s "$ACE_BAD/useremain/home/rinkhals/apps/vanilla-klipper/klippy/extras/ace/manager.py" "$FAKE_ACE/klippy/extras/ace/manager.py" || fail "Reddedilen kaldırma sürücü dizinine dokunmamalıydı"
cmp -s "$ACE_BAD/useremain/home/rinkhals/printer_data/config/printer.klipper.cfg" "$WORK/ace_bad_before.cfg" || fail "Reddedilen kaldırma printer.klipper.cfg'ye dokunmamalıydı"
[ -d "$ACE_BAD/useremain/home/rinkhals/apps/kobra-screen" ] || fail "Reddedilen kaldırma uygulamaları silmemeliydi"

# 20f. vanilla-klipper only as the built-in Rinkhals copy: uninstall allow-list must accept the ACE targets
ACE_BI="$WORK/ace_builtin_root"
ace_make_root "$ACE_BI"
BI_VK="$ACE_BI/useremain/rinkhals/20250409_01/home/rinkhals/apps/vanilla-klipper"
mkdir -p "$BI_VK/klippy"
cp -PRp "$ACE_BI/useremain/home/rinkhals/apps/vanilla-klipper"/. "$BI_VK"/
rm -rf "$ACE_BI/useremain/home/rinkhals/apps/vanilla-klipper"
rm -rf "$ACE_BI.snap"
mkdir -p "$ACE_BI.snap"
cp -PRp "$BI_VK" "$ACE_BI.snap/vanilla-klipper"
cp -PRp "$ACE_BI/useremain/home/rinkhals/printer_data/config/ace_K3.cfg" "$ACE_BI.snap/ace_K3.live.cfg"
run_swu_on_fake_root "$ACE_INSTALL_SWU" "$ACE_BI" >/dev/null || fail "Yerleşik vanilla-klipper ile ACE kurulumu başarısız"
cmp -s "$BI_VK/klippy/extras/ace/manager.py" "$FAKE_ACE/klippy/extras/ace/manager.py" || fail "Yerleşik vanilla-klipper'a ACE sürücüsü kopyalanmadı"
run_swu_on_fake_root "$UNINSTALL_SWU" "$ACE_BI" >/dev/null || fail "Yerleşik vanilla-klipper ile ACE kaldırma başarısız"
diff -r "$BI_VK" "$ACE_BI.snap/vanilla-klipper" > "$WORK/ace_diff.txt" 2>&1 || fail "Yerleşik vanilla-klipper bayt bayt geri gelmedi: $(cat "$WORK/ace_diff.txt")"

# 20g. no ace-driver dir: build succeeds without it; incomplete/broken tree: build fails unless OPEN_KOBRA_ALLOW_NO_ACE_DRIVER=1 (I-04, tested in 21b)
NO_ACE_LOG="$WORK/build_no_ace.log"
OPEN_KOBRA_ACE_DRIVER_SRC="$WORK/definitely_missing_ace_driver" OPEN_KOBRA_DIST_DIR="$WORK/dist_none" "$PROJECT_ROOT/build.sh" > "$NO_ACE_LOG" 2>&1 || fail "ace-driver yokken derleme başarısız oldu"
has_lit "$NO_ACE_LOG" "atlandı" || fail "ace-driver yokken derleme atlama bilgisini vermedi"
extract_swu "$WORK/dist_none/install/aGVscF9zb3Nf/update.swu" "$WORK/unpack_none"
[ ! -e "$WORK/unpack_none/update_swu/ace-driver" ] || fail "ace-driver yokken pakette ace-driver dizini olmamalı"

INC_ACE="$WORK/incomplete_ace_driver"
mkdir -p "$INC_ACE/klippy/extras/ace"
printf 'X = 1\n' > "$INC_ACE/klippy/extras/ace/__init__.py"
OPEN_KOBRA_ALLOW_NO_ACE_DRIVER=1 OPEN_KOBRA_ACE_DRIVER_SRC="$INC_ACE" OPEN_KOBRA_DIST_DIR="$WORK/dist_inc" "$PROJECT_ROOT/build.sh" > "$WORK/build_inc.log" 2>&1 || fail "İzinli eksik ace-driver ile derleme başarısız oldu"
has_lit "$WORK/build_inc.log" "eksik" || fail "Eksik ace-driver uyarısı verilmedi"
extract_swu "$WORK/dist_inc/install/aGVscF9zb3Nf/update.swu" "$WORK/unpack_inc"
[ ! -e "$WORK/unpack_inc/update_swu/ace-driver" ] || fail "Eksik ace-driver pakete girmemeli"

BRK_ACE="$WORK/broken_ace_driver"
mkdir -p "$BRK_ACE/klippy/extras/ace"
printf 'def broken(:\n' > "$BRK_ACE/klippy/extras/ace/__init__.py"
printf '# t\n' > "$BRK_ACE/klippy/extras/temperature_ace.py"
OPEN_KOBRA_ALLOW_NO_ACE_DRIVER=1 OPEN_KOBRA_ACE_DRIVER_SRC="$BRK_ACE" OPEN_KOBRA_DIST_DIR="$WORK/dist_brk" "$PROJECT_ROOT/build.sh" > "$WORK/build_brk.log" 2>&1 || fail "İzinli sözdizimi hatalı ace-driver ile derleme başarısız oldu"
has_lit "$WORK/build_brk.log" "sözdizimi" || fail "Sözdizimi hatalı ace-driver uyarısı verilmedi"
extract_swu "$WORK/dist_brk/install/aGVscF9zb3Nf/update.swu" "$WORK/unpack_brk"
[ ! -e "$WORK/unpack_brk/update_swu/ace-driver" ] || fail "Sözdizimi hatalı ace-driver pakete girmemeli"

# driver-less package installs fine, logs the skip and leaves the vanilla ACE driver alone
ACE_NONE="$WORK/ace_none_root"
ace_make_root "$ACE_NONE"
run_swu_on_fake_root "$WORK/dist_none/install/aGVscF9zb3Nf/update.swu" "$ACE_NONE" >/dev/null || fail "Sürücüsüz paketle kurulum başarısız"
has_lit "$ACE_NONE/useremain/rinkhals/open-kobra-install.log" "ACE sürücü paketi yok" || fail "Sürücüsüz kurulum günlüğü atlama bilgisini vermedi"
diff -r "$ACE_NONE/useremain/home/rinkhals/apps/vanilla-klipper/klippy/extras/ace" "$ACE_NONE.snap/vanilla-klipper/klippy/extras/ace" >/dev/null 2>&1 || fail "Sürücüsüz kurulum vanilla ACE sürücüsüne dokunmamalıydı"
cmp -s "$ACE_NONE/useremain/home/rinkhals/apps/vanilla-klipper/ace_K3.cfg" "$ACE_NONE.snap/vanilla-klipper/ace_K3.cfg" || fail "Sürücüsüz kurulum ace_K3.cfg şablonuna dokunmamalıydı"
[ ! -e "$ACE_NONE/useremain/home/rinkhals/open-kobra/ace-driver.version" ] || fail "Sürücüsüz kurulum ace-driver.version yazmamalı"

# vanilla-klipper update: it copies its own driver over ours; the boot guard puts ours back and the uninstaller later
# restores the NEW vanilla driver, not the one from before the update
UPD_ACE="$WORK/upd_ace_driver"
cp -PRp "$FAKE_ACE" "$UPD_ACE"
printf '# ACE_TANGLE_PROTECTION\n' > "$UPD_ACE/klippy/extras/ace/commands.py"
OPEN_KOBRA_ACE_DRIVER_SRC="$UPD_ACE" OPEN_KOBRA_DIST_DIR="$WORK/dist_upd" "$PROJECT_ROOT/build.sh" > "$WORK/build_upd.log" 2>&1 || fail "Güncelleme testi paketi derlenemedi"
ACE_UPD="$WORK/ace_upd_root"
ace_make_root "$ACE_UPD"
UPD_EXT="$ACE_UPD/useremain/home/rinkhals/apps/vanilla-klipper/klippy/extras"
run_swu_on_fake_root "$WORK/dist_upd/install/aGVscF9zb3Nf/update.swu" "$ACE_UPD" >/dev/null || fail "Güncelleme testi kurulumu başarısız"
printf 'NEW VANILLA commands\n' > "$UPD_EXT/ace/commands.py"
printf 'NEW VANILLA manager\n' > "$UPD_EXT/ace/manager.py"
printf 'NEW VANILLA temperature_ace\n' > "$UPD_EXT/temperature_ace.py"
cp -PRp "$UPD_EXT/ace" "$WORK/upd_vanilla_ace"
OPEN_KOBRA_ROOT="$ACE_UPD" "$ACE_UPD/useremain/home/rinkhals/apps/05-open-kobra-guard/app.sh" start || fail "Güncelleme sonrası bekçi 0 dönmeli"
cmp -s "$UPD_EXT/ace/commands.py" "$UPD_ACE/klippy/extras/ace/commands.py" || fail "Bekçi ACE sürücüsünü geri yüklemedi (commands.py)"
cmp -s "$UPD_EXT/ace/manager.py" "$UPD_ACE/klippy/extras/ace/manager.py" || fail "Bekçi ACE sürücüsünü geri yüklemedi (manager.py)"
cmp -s "$UPD_EXT/temperature_ace.py" "$UPD_ACE/klippy/extras/temperature_ace.py" || fail "Bekçi temperature_ace.py'yi geri yüklemedi"
run_swu_on_fake_root "$UNINSTALL_SWU" "$ACE_UPD" >/dev/null || fail "Güncelleme sonrası kaldırma başarısız"
diff -r "$UPD_EXT/ace" "$WORK/upd_vanilla_ace" >/dev/null 2>&1 || fail "Kaldırma YENİ vanilla ACE sürücüsünü geri koymalıydı"

# The same update, but uninstalled before the guard ran (or with an old guard): the new vanilla driver stays.
# Then the cuts: guard stopped between its two copies, and baseline renames that were stopped half way.
upd_root() {
    ACE_UPD="$WORK/ace_upd_$1"
    ace_make_root "$ACE_UPD"
    UPD_EXT="$ACE_UPD/useremain/home/rinkhals/apps/vanilla-klipper/klippy/extras"
    UPD_BASE="$ACE_UPD/useremain/bak/open-kobra-baseline/files/useremain/home/rinkhals/apps/vanilla-klipper/klippy/extras"
    run_swu_on_fake_root "$WORK/dist_upd/install/aGVscF9zb3Nf/update.swu" "$ACE_UPD" >/dev/null || fail "$1: kurulum başarısız"
    [ -d "$UPD_BASE/ace" ] || fail "$1: test düzeni bozuk, yedekte ace yok"
    printf 'NEW VANILLA commands\n' > "$UPD_EXT/ace/commands.py"
    printf 'NEW VANILLA temperature_ace\n' > "$UPD_EXT/temperature_ace.py"
}
upd_guard() {
    OPEN_KOBRA_ROOT="$ACE_UPD" "$ACE_UPD/useremain/home/rinkhals/apps/05-open-kobra-guard/app.sh" start || fail "$1: bekçi 0 dönmeli"
    cmp -s "$UPD_EXT/ace/commands.py" "$UPD_ACE/klippy/extras/ace/commands.py" || fail "$1: bekçi commands.py'yi geri yüklemedi"
    cmp -s "$UPD_EXT/temperature_ace.py" "$UPD_ACE/klippy/extras/temperature_ace.py" || fail "$1: bekçi temperature_ace.py'yi geri yüklemedi"
}
upd_uninstall() {
    run_swu_on_fake_root "$UNINSTALL_SWU" "$ACE_UPD" >/dev/null || fail "$1: kaldırma başarısız"
    [ "$(cat "$UPD_EXT/ace/commands.py")" = "NEW VANILLA commands" ] || fail "$1: kaldırma yeni vanilla commands.py'yi korumalıydı"
    [ "$(cat "$UPD_EXT/temperature_ace.py")" = "NEW VANILLA temperature_ace" ] || fail "$1: kaldırma yeni vanilla temperature_ace.py'yi korumalıydı"
}
upd_root kaldirma_hemen
upd_uninstall kaldirma_hemen

upd_root bekci_yarida
upd_guard bekci_yarida
printf 'NEW VANILLA temperature_ace\n' > "$UPD_EXT/temperature_ace.py"
upd_guard bekci_yarida
upd_uninstall bekci_yarida

# Uninstall cut between the two files, then a reinstall: our temperature_ace.py must not become "the original"
ACE_UPD="$WORK/ace_upd_yarim_kaldirma"
ace_make_root "$ACE_UPD"
UPD_EXT="$ACE_UPD/useremain/home/rinkhals/apps/vanilla-klipper/klippy/extras"
run_swu_on_fake_root "$WORK/dist_upd/install/aGVscF9zb3Nf/update.swu" "$ACE_UPD" >/dev/null || fail "yarim_kaldirma: kurulum başarısız"
printf 'ORIGINAL commands\n' > "$UPD_EXT/ace/commands.py"
mkdir -p "$UPD_EXT/ace.openkobra.restore.old"
cp -PRp "$ACE_UPD" "$ACE_UPD.2"
run_swu_on_fake_root "$WORK/dist_upd/install/aGVscF9zb3Nf/update.swu" "$ACE_UPD" >/dev/null || fail "yarim_kaldirma: yeniden kurulum başarısız"
run_swu_on_fake_root "$UNINSTALL_SWU" "$ACE_UPD" >/dev/null || fail "yarim_kaldirma: kaldırma başarısız"
cmp -s "$UPD_EXT/temperature_ace.py" "$ACE_UPD.snap/vanilla-klipper/klippy/extras/temperature_ace.py" || fail "yarim_kaldirma: orijinal temperature_ace.py geri gelmeliydi"
run_swu_on_fake_root "$UNINSTALL_SWU" "$ACE_UPD.2" >/dev/null || fail "yarim_kaldirma: ikinci kaldırma başarısız"
[ ! -e "$ACE_UPD.2/useremain/home/rinkhals/apps/vanilla-klipper/klippy/extras/ace.openkobra.restore.old" ] || fail "yarim_kaldirma: geçici klasör kaldı"

# The first install found no ACE driver at all; it came with a later vanilla-klipper update
for UPD_HOW in hemen bekci kurulum; do
    ACE_UPD="$WORK/ace_upd_sonradan_$UPD_HOW"
    ace_make_root "$ACE_UPD"
    UPD_EXT="$ACE_UPD/useremain/home/rinkhals/apps/vanilla-klipper/klippy/extras"
    rm -rf "$UPD_EXT/ace"; rm -f "$UPD_EXT/temperature_ace.py"
    run_swu_on_fake_root "$WORK/dist_upd/install/aGVscF9zb3Nf/update.swu" "$ACE_UPD" >/dev/null || fail "sonradan_$UPD_HOW: kurulum başarısız"
    printf 'NEW VANILLA init\n' > "$UPD_EXT/ace/__init__.py"
    printf 'NEW VANILLA commands\n' > "$UPD_EXT/ace/commands.py"
    printf 'NEW VANILLA temperature_ace\n' > "$UPD_EXT/temperature_ace.py"
    case "$UPD_HOW" in
        bekci) upd_guard "sonradan_$UPD_HOW" ;;
        kurulum) run_swu_on_fake_root "$WORK/dist_upd/install/aGVscF9zb3Nf/update.swu" "$ACE_UPD" >/dev/null || fail "sonradan_$UPD_HOW: yeniden kurulum başarısız" ;;
    esac
    upd_uninstall "sonradan_$UPD_HOW"
done

for UPD_LEFT in new old; do
    upd_root "yedek_$UPD_LEFT"
    mv "$UPD_BASE/ace" "$UPD_BASE/ace.$UPD_LEFT"
    rm -f "$ACE_UPD/useremain/bak/open-kobra-baseline/ace-orig.md5"
    upd_guard "yedek_$UPD_LEFT"
    [ "$(cat "$UPD_BASE/ace/commands.py")" = "NEW VANILLA commands" ] || fail "yedek_$UPD_LEFT: bekçi yeni orijinali saklamadı"
    upd_uninstall "yedek_$UPD_LEFT"

    upd_root "kurulum_$UPD_LEFT"
    mv "$UPD_BASE/ace" "$UPD_BASE/ace.$UPD_LEFT"
    rm -f "$ACE_UPD/useremain/bak/open-kobra-baseline/ace-orig.md5"
    run_swu_on_fake_root "$WORK/dist_upd/install/aGVscF9zb3Nf/update.swu" "$ACE_UPD" >/dev/null || fail "kurulum_$UPD_LEFT: yeniden kurulum başarısız"
    cmp -s "$UPD_EXT/ace/commands.py" "$UPD_ACE/klippy/extras/ace/commands.py" || fail "kurulum_$UPD_LEFT: sürücü kurulmadı"
    upd_uninstall "kurulum_$UPD_LEFT"
done

pass "ACE sürücüsü: kurulum, yeniden kurulum, kaldırma (bayt bayt), eski baseline, geri alma, kesinti, bozuk yedek, yerleşik klipper ve sürücüsüz paket testleri geçti"

echo "21. start.sh koruması (B-05): bozuk start.sh atomik onarılır, meşru değişikliğe dokunulmaz, çalışan betik etkilenmez..."
RT_BODY="$WORK/rt_stock_body"
cat > "$RT_BODY" <<'EOF'
echo STOCK_LINE_1 >> "${HOOK_LOG:?}"
sleep 0
echo STOCK_LINE_2 >> "$HOOK_LOG"
if [ -n "$HOOK_LOG" ]; then
    echo STOCK_LINE_3 >> "$HOOK_LOG"
fi
echo STOCK_LINE_4 >> "$HOOK_LOG"
./gklib -a /tmp/unix_uds1 printer.cfg &
./gkapi &
./K3SysUi &
EOF
RT_PATCH="$WORK/rt_rinkhals_patch"
printf '\n# Rinkhals/begin\nif [ -f /nonexistent/start-rinkhals.sh ]; then\n    echo Rinkhals is installed, starting...\nfi\n# Rinkhals/end\n' > "$RT_PATCH"

rt_make_root() {
    RTR="$1"
    RTWITH="$2"
    RTFW="${3:-9.9.9.9}"
    RTBODYF="${4:-$RT_BODY}"
    make_fake_root "$RTR"
    mkdir -p "$RTR/useremain/dev" "$RTR/userdata/app/gk"
    printf '%s\n' "$RTFW" > "$RTR/useremain/dev/version"
    cp "$RTBODYF" "$RTR/userdata/app/gk/start.sh"
    if [ "$RTWITH" = "1" ]; then
        cat "$RT_PATCH" >> "$RTR/userdata/app/gk/start.sh"
    fi
    chmod +x "$RTR/userdata/app/gk/start.sh"
    for RTB in gkapi K3SysUi gklib gkcam; do
        printf 'STOCK_VALID_%s\n' "$RTB" > "$RTR/userdata/app/gk/$RTB"
        chmod +x "$RTR/userdata/app/gk/$RTB"
    done
    PATH="$RES_BIN:$PATH" run_swu_on_fake_root "$INSTALL_SWU" "$RTR" >/dev/null || fail "start.sh koruma testi için kurulum başarısız ($RTR)"
}

rt_boot() {
    RT_RC=0
    PATH="$RES_BIN:$PATH" OPEN_KOBRA_ROOT="$1" OPEN_KOBRA_RESCUE_NO_WATCH=1 OPEN_KOBRA_RESCUE_START_STABLE_DELAY=0 \
        sh "$1/useremain/open-kobra/rescue/rescue.sh" boot || RT_RC=$?
}

# Fresh install with and without a Rinkhals block already in start.sh
RT_RK="$WORK/rt_with_rinkhals"
RT_NORK="$WORK/rt_without_rinkhals"
rt_make_root "$RT_RK" 1
rt_make_root "$RT_NORK" 0
for RTX in "$RT_RK" "$RT_NORK"; do
    RTRES="$RTX/useremain/open-kobra/rescue"
    [ -f "$RTRES/hook.block" ] || fail "hook.block kurulmadı: $RTX"
    [ "$(tr -d ' \t\r\n' < "$RTRES/start.sh.orig.fw")" = "9.9.9.9" ] || fail "start.sh.orig.fw yazılmadı: $RTX"
    cat "$RTRES/hook.block" "$RTRES/start.sh.orig" > "$WORK/rt_expected"
    cmp -s "$WORK/rt_expected" "$RTX/userdata/app/gk/start.sh" || fail "Kurulu start.sh = hook.block + start.sh.orig olmalı: $RTX"
    [ "$(head -n 1 "$RTRES/hook.block")" = "# open-kobra-rescue/begin" ] || fail "hook.block ilk satırı yanlış"
    [ "$(tail -n 1 "$RTRES/hook.block")" = "# open-kobra-rescue/end" ] || fail "hook.block son satırı yanlış"
done
# second install keeps the invariant and does not touch start.sh.orig / .fw
cp "$RT_RK/useremain/open-kobra/rescue/start.sh.orig" "$WORK/rt_orig_before"
PATH="$RES_BIN:$PATH" run_swu_on_fake_root "$INSTALL_SWU" "$RT_RK" >/dev/null || fail "start.sh koruma: ikinci kurulum başarısız"
cmp -s "$WORK/rt_orig_before" "$RT_RK/useremain/open-kobra/rescue/start.sh.orig" || fail "İkinci kurulum start.sh.orig'i değiştirdi"
cat "$RT_RK/useremain/open-kobra/rescue/hook.block" "$RT_RK/useremain/open-kobra/rescue/start.sh.orig" | cmp -s - "$RT_RK/userdata/app/gk/start.sh" || fail "İkinci kurulum sonrası start.sh = hook.block + orig bozuldu"

# Pristine file: nothing happens
rt_boot "$RT_RK"
[ "$RT_RC" = "0" ] || fail "Sağlam start.sh'ta boot çıkış kodu 0 olmalı (gelen: $RT_RC)"
[ ! -e "$RT_RK/useremain/open-kobra/rescue/start.sh.bad" ] || fail "Sağlam start.sh için .bad kopyası oluşmamalı"
has_lit "$RT_RK/useremain/open-kobra/rescue/rescue.log" "start.sh beklenen icerikle ayni" || fail "Sağlam start.sh günlüğü yok"

# --- Broken variants are restored atomically ---------------------------------------------------------------------
rt_expect_restored() {
    RTX="$1"
    RTLABEL="$2"
    RTRES="$RTX/useremain/open-kobra/rescue"
    cat "$RTRES/hook.block" "$RTRES/start.sh.orig" > "$WORK/rt_expected"
    cp "$RTX/userdata/app/gk/start.sh" "$WORK/rt_broken_copy" 2>/dev/null || : > "$WORK/rt_broken_copy"
    rt_boot "$RTX"
    [ "$RT_RC" = "75" ] || fail "$RTLABEL: start.sh değiştirildiğinde boot çıkış kodu 75 olmalı (gelen: $RT_RC)"
    cmp -s "$WORK/rt_expected" "$RTX/userdata/app/gk/start.sh" || fail "$RTLABEL: start.sh beklenen içeriğe (hook.block + orig) dönmedi"
    [ -x "$RTX/userdata/app/gk/start.sh" ] || fail "$RTLABEL: onarılan start.sh çalıştırılabilir (+x) olmalı"
    has_lit "$RTRES/rescue.log" "ONARILDI: start.sh beklenen icerikten geri yuklendi" || fail "$RTLABEL: ONARILDI günlüğü yok"
    LEFT_RT=$(find "$RTX/userdata" "$RTRES" -name '*.openkobra.*' -o -name '.start.sh.expected.*' -o -name '.core.*' -o -name '.hook.extract.*' | head -n 1 || true)
    [ -z "$LEFT_RT" ] || fail "$RTLABEL: geçici dosya kalmış: $LEFT_RT"
    if [ -s "$WORK/rt_broken_copy" ]; then
        cmp -s "$WORK/rt_broken_copy" "$RTRES/start.sh.bad" || fail "$RTLABEL: bozuk kopya start.sh.bad olarak saklanmadı"
    fi
    rt_boot "$RTX"
    [ "$RT_RC" = "0" ] || fail "$RTLABEL: onarım sonrası ikinci boot 0 dönmeli (gelen: $RT_RC)"
}

rt_variant() {
    # $1 = label; $2 = root to copy; remaining stdin = new start.sh content
    RTV="$WORK/rt_v_$1"
    rm -rf "$RTV"
    cp -PRp "$2" "$RTV"
    cat > "$RTV/userdata/app/gk/start.sh"
    chmod +x "$RTV/userdata/app/gk/start.sh"
}

HOOKB="$RT_RK/useremain/open-kobra/rescue/hook.block"

# empty file
rt_variant empty "$RT_RK" < /dev/null
rt_expect_restored "$WORK/rt_v_empty" "boş start.sh"
# truncated at a line boundary inside the stock part (still valid shell syntax)
{ cat "$HOOKB"; head -n 2 "$RT_BODY"; } | rt_variant trunc_line "$RT_RK"
rt_expect_restored "$WORK/rt_v_trunc_line" "satır sınırında kesik start.sh"
# truncated inside the if-block (syntax error)
{ cat "$HOOKB"; head -n 4 "$RT_BODY"; } | rt_variant trunc_if "$RT_RK"
rt_expect_restored "$WORK/rt_v_trunc_if" "if bloğu içinde kesik start.sh"
# truncated mid-line without trailing newline
{ cat "$HOOKB"; head -n 1 "$RT_BODY"; printf 'sleep 0\necho STOCK_LI'; } | rt_variant trunc_mid "$RT_RK"
rt_expect_restored "$WORK/rt_v_trunc_mid" "satır ortasında kesik start.sh"
# only the hook survived
cat "$HOOKB" | rt_variant hook_only "$RT_RK"
rt_expect_restored "$WORK/rt_v_hook_only" "yalnız kancası kalan start.sh"
# Rinkhals block started but never finished (interrupted append)
{ cat "$HOOKB" "$RT_BODY"; printf '\n# Rinkhals/begin\nif [ -f /nonexistent/start-rinkhals.sh ]; then\n    echo hi\n'; } | rt_variant rk_half "$RT_NORK"
rt_expect_restored "$WORK/rt_v_rk_half" "yarım Rinkhals bloğu"
# Rinkhals block cut after its last 'fi' (end marker missing)
{ cat "$HOOKB" "$RT_BODY"; printf '\n# Rinkhals/begin\nif [ -f /nonexistent/start-rinkhals.sh ]; then\n    echo hi\nfi\n'; } | rt_variant rk_noend "$RT_NORK"
rt_expect_restored "$WORK/rt_v_rk_noend" "end işaretsiz Rinkhals bloğu"
# CRLF line endings
{ cat "$HOOKB" "$RT_BODY"; } | sed 's/$/\r/' | rt_variant crlf "$RT_NORK"
rt_expect_restored "$WORK/rt_v_crlf" "CRLF start.sh"
# file removed entirely
rm -rf "$WORK/rt_v_gone"
cp -PRp "$RT_RK" "$WORK/rt_v_gone"
rm -f "$WORK/rt_v_gone/userdata/app/gk/start.sh"
rt_expect_restored "$WORK/rt_v_gone" "silinmiş start.sh"
# legacy install without hook.block: the hook found inside start.sh is used
rm -rf "$WORK/rt_v_legacy"
cp -PRp "$RT_RK" "$WORK/rt_v_legacy"
rm -f "$WORK/rt_v_legacy/useremain/open-kobra/rescue/hook.block"
cp "$HOOKB" "$WORK/rt_hook_legacy_copy"
{ cat "$HOOKB"; head -n 2 "$RT_BODY"; } > "$WORK/rt_v_legacy/userdata/app/gk/start.sh"
RT_RC=0
PATH="$RES_BIN:$PATH" OPEN_KOBRA_ROOT="$WORK/rt_v_legacy" OPEN_KOBRA_RESCUE_NO_WATCH=1 OPEN_KOBRA_RESCUE_START_STABLE_DELAY=0 \
    sh "$WORK/rt_v_legacy/useremain/open-kobra/rescue/rescue.sh" boot || RT_RC=$?
[ "$RT_RC" = "75" ] || fail "hook.block'suz eski kurulum: onarım çıkış kodu 75 olmalı ($RT_RC)"
cat "$WORK/rt_hook_legacy_copy" "$WORK/rt_v_legacy/useremain/open-kobra/rescue/start.sh.orig" | cmp -s - "$WORK/rt_v_legacy/userdata/app/gk/start.sh" || fail "hook.block'suz eski kurulum: start.sh içindeki kanca ile geri yükleme yapılmadı"

# --- Legitimate changes are left alone --------------------------------------------------------------------------
rt_expect_untouched() {
    RTX="$1"
    RTLABEL="$2"
    RTEXPECT_LOG="$3"
    cp "$RTX/userdata/app/gk/start.sh" "$WORK/rt_before"
    rt_boot "$RTX"
    [ "$RT_RC" = "0" ] || fail "$RTLABEL: dokunulmaması gereken start.sh için boot çıkış kodu 0 olmalı (gelen: $RT_RC)"
    cmp -s "$WORK/rt_before" "$RTX/userdata/app/gk/start.sh" || fail "$RTLABEL: start.sh'a dokunulmamalıydı"
    [ ! -e "$RTX/useremain/open-kobra/rescue/start.sh.bad" ] || fail "$RTLABEL: .bad oluşmamalıydı"
    has_lit "$RTX/useremain/open-kobra/rescue/rescue.log" "$RTEXPECT_LOG" || fail "$RTLABEL: günlükte '$RTEXPECT_LOG' yok"
}

# Rinkhals installed AFTER open-kobra (block appended, orig has none)
rm -rf "$WORK/rt_v_rk_added"
cp -PRp "$RT_NORK" "$WORK/rt_v_rk_added"
cat "$RT_PATCH" >> "$WORK/rt_v_rk_added/userdata/app/gk/start.sh"
rt_expect_untouched "$WORK/rt_v_rk_added" "sonradan eklenen meşru Rinkhals bloğu" "bozuk gorunmuyor"
# Rinkhals removed by its own uninstaller (orig HAS the block; sed leaves a blank line behind)
rm -rf "$WORK/rt_v_rk_removed"
cp -PRp "$RT_RK" "$WORK/rt_v_rk_removed"
awk '/# Rinkhals\/begin/ { skip = 1 } !skip { print } /# Rinkhals\/end/ { skip = 0 }' "$RT_RK/userdata/app/gk/start.sh" > "$WORK/rt_v_rk_removed/userdata/app/gk/start.sh"
rt_expect_untouched "$WORK/rt_v_rk_removed" "Rinkhals kaldırıldı (orig'de blok var)" "bozuk gorunmuyor"
# Rinkhals block with different content (new Rinkhals version)
rm -rf "$WORK/rt_v_rk_changed"
cp -PRp "$RT_RK" "$WORK/rt_v_rk_changed"
{ cat "$HOOKB" "$RT_BODY"; printf '\n# Rinkhals/begin\nif [ -f /nonexistent/other.sh ]; then\n    echo newer loader\nfi\n# Rinkhals/end\n'; } > "$WORK/rt_v_rk_changed/userdata/app/gk/start.sh"
rt_expect_untouched "$WORK/rt_v_rk_changed" "değişmiş Rinkhals bloğu" "bozuk gorunmuyor"
# manual edit that keeps the file valid
rm -rf "$WORK/rt_v_edit"
cp -PRp "$RT_NORK" "$WORK/rt_v_edit"
{ cat "$HOOKB"; sed 's/STOCK_LINE_2/STOCK_LINE_2_EDITED/' "$RT_BODY"; printf 'echo EXTRA >> "$HOOK_LOG"\n'; } > "$WORK/rt_v_edit/userdata/app/gk/start.sh"
rt_expect_untouched "$WORK/rt_v_edit" "elle düzenlenmiş geçerli start.sh" "bozuk gorunmuyor"
# harmless partial comment fragment at EOF (cannot break boot): not treated as broken
{ cat "$HOOKB" "$RT_BODY"; printf '# Rinkha'; } > "$WORK/rt_v_frag_src"
rm -rf "$WORK/rt_v_frag"
cp -PRp "$RT_NORK" "$WORK/rt_v_frag"
cp "$WORK/rt_v_frag_src" "$WORK/rt_v_frag/userdata/app/gk/start.sh"
rt_expect_untouched "$WORK/rt_v_frag" "zararsız yorum parçası" "bozuk gorunmuyor"

# --- Valid start.sh whose hook disappeared: hook is put back, everything else preserved byte-for-byte -------------
rm -rf "$WORK/rt_v_nohook"
cp -PRp "$RT_NORK" "$WORK/rt_v_nohook"
{ cat "$RT_BODY"; cat "$RT_PATCH"; } > "$WORK/rt_v_nohook/userdata/app/gk/start.sh"
cp "$WORK/rt_v_nohook/userdata/app/gk/start.sh" "$WORK/rt_nohook_before"
rt_boot "$WORK/rt_v_nohook"
cat "$WORK/rt_v_nohook/useremain/open-kobra/rescue/hook.block" "$WORK/rt_nohook_before" | cmp -s - "$WORK/rt_v_nohook/userdata/app/gk/start.sh" || fail "Kancası kaybolan geçerli start.sh: kanca en başa eklenmeli, kalan içerik aynı kalmalı"
has_lit "$WORK/rt_v_nohook/useremain/open-kobra/rescue/rescue.log" "kanca en basa yeniden eklendi" || fail "Kanca yeniden ekleme günlüğü yok"

# --- Gates: nothing is touched when the safety conditions are not met ---------------------------------------------
rt_gate_case() {
    # $1 label, $2 root; start.sh is set to an empty (broken) file and must STAY empty
    : > "$2/userdata/app/gk/start.sh"
    chmod +x "$2/userdata/app/gk/start.sh"
    rt_boot "$2"
    [ "$RT_RC" = "0" ] || fail "$1: boot çıkış kodu 0 olmalı ($RT_RC)"
    [ ! -s "$2/userdata/app/gk/start.sh" ] || fail "$1: kapıya takılan durumda start.sh'a dokunulmamalıydı"
}
rm -rf "$WORK/rt_g_fw"; cp -PRp "$RT_RK" "$WORK/rt_g_fw"; printf '2.4.9.9\n' > "$WORK/rt_g_fw/useremain/dev/version"
rt_gate_case "firmware sürümü farklı" "$WORK/rt_g_fw"
rm -rf "$WORK/rt_g_orig"; cp -PRp "$RT_RK" "$WORK/rt_g_orig"; rm -f "$WORK/rt_g_orig/useremain/open-kobra/rescue/start.sh.orig"
rt_gate_case "start.sh.orig yok" "$WORK/rt_g_orig"
rm -rf "$WORK/rt_g_off"; cp -PRp "$RT_RK" "$WORK/rt_g_off"; : > "$WORK/rt_g_off/useremain/open-kobra/rescue/start_repair.disabled"
rt_gate_case "start_repair.disabled işareti" "$WORK/rt_g_off"
rm -rf "$WORK/rt_g_badorig"; cp -PRp "$RT_RK" "$WORK/rt_g_badorig"; printf 'if [ broken\n' > "$WORK/rt_g_badorig/useremain/open-kobra/rescue/start.sh.orig"
rt_gate_case "bozuk start.sh.orig" "$WORK/rt_g_badorig"
rm -rf "$WORK/rt_g_nofwfile"; cp -PRp "$RT_RK" "$WORK/rt_g_nofwfile"; rm -f "$WORK/rt_g_nofwfile/useremain/open-kobra/rescue/start.sh.orig.fw"
rm -rf "$WORK/rt_g_nofwfile/useremain/open-kobra/rescue/stock"
rt_gate_case "sürüm eşleşmesi kanıtlanamıyor" "$WORK/rt_g_nofwfile"
rm -rf "$WORK/rt_g_nohookblock"; cp -PRp "$RT_RK" "$WORK/rt_g_nohookblock"; rm -f "$WORK/rt_g_nohookblock/useremain/open-kobra/rescue/hook.block"
rt_gate_case "kanca blogu hiçbir yerde yok" "$WORK/rt_g_nohookblock"
# legacy install (no .fw) falls back to the verified stock copy of the current firmware: repair works
RT_REAL="$WORK/rt_real"
rt_make_root "$RT_REAL" 1 2.4.6.7 "$PROJECT_ROOT/rescue/manifests/K3_2.4.6.7.start.sh"
rm -rf "$WORK/rt_g_legacyfw"; cp -PRp "$RT_REAL" "$WORK/rt_g_legacyfw"; rm -f "$WORK/rt_g_legacyfw/useremain/open-kobra/rescue/start.sh.orig.fw"
cat "$WORK/rt_g_legacyfw/useremain/open-kobra/rescue/hook.block" "$WORK/rt_g_legacyfw/useremain/open-kobra/rescue/start.sh.orig" > "$WORK/rt_expected"
: > "$WORK/rt_g_legacyfw/userdata/app/gk/start.sh"
rt_boot "$WORK/rt_g_legacyfw"
cmp -s "$WORK/rt_expected" "$WORK/rt_g_legacyfw/userdata/app/gk/start.sh" || fail ".fw dosyası olmayan eski kurulum doğrulanmış stok kopyayla onarılmalı"
# symlink is never replaced
rm -rf "$WORK/rt_g_link"; cp -PRp "$RT_RK" "$WORK/rt_g_link"
rm -f "$WORK/rt_g_link/userdata/app/gk/start.sh"
: > "$WORK/rt_link_target"
ln -s "$WORK/rt_link_target" "$WORK/rt_g_link/userdata/app/gk/start.sh"
rt_boot "$WORK/rt_g_link"
[ -L "$WORK/rt_g_link/userdata/app/gk/start.sh" ] || fail "Sembolik bağ olan start.sh değiştirilmemeliydi"
# an unwritable rescue.log / dir never makes boot fail
rm -rf "$WORK/rt_g_ro"; cp -PRp "$RT_RK" "$WORK/rt_g_ro"
: > "$WORK/rt_g_ro/userdata/app/gk/start.sh"
rt_boot "$WORK/rt_g_ro"
[ "$RT_RC" = "75" ] || fail "Normal onarım çıkış kodu 75 olmalı"

# --- Running the real hook: broken start.sh is repaired AND this very boot continues on the repaired file ----------
rt_run_start() {
    # $1 root, $2 log file
    : > "$2"
    (cd "$STUBS" && PATH="$RES_BIN:$PATH" OPEN_KOBRA_ROOT="$1" OPEN_KOBRA_RESCUE_NO_WATCH=1 OPEN_KOBRA_RESCUE_START_STABLE_DELAY=0 HOOK_LOG="$2" \
        sh "$1/userdata/app/gk/start.sh") || fail "start.sh çalıştırması başarısız oldu"
}
printf 'STOCK_LINE_1\nSTOCK_LINE_2\nSTOCK_LINE_3\nSTOCK_LINE_4\n' > "$WORK/rt_all_lines"
# pristine: stock lines run exactly once (no re-exec)
rm -rf "$WORK/rt_x_ok"; cp -PRp "$RT_RK" "$WORK/rt_x_ok"
rt_run_start "$WORK/rt_x_ok" "$WORK/rt_x_ok.log"
cmp -s "$WORK/rt_all_lines" "$WORK/rt_x_ok.log" || fail "Sağlam start.sh stok satırları tam bir kez çalıştırmalıydı: $(cat "$WORK/rt_x_ok.log")"
# broken: the old inode is not fully usable, hook restarts once on the repaired file
for RTCASE in trunc_if empty; do
    rm -rf "$WORK/rt_x_$RTCASE"
    cp -PRp "$WORK/rt_v_$RTCASE" "$WORK/rt_x_$RTCASE"
    # rt_v_* were repaired by the earlier boot tests: break them again
    case "$RTCASE" in
        trunc_if) { cat "$HOOKB"; head -n 4 "$RT_BODY"; } > "$WORK/rt_x_$RTCASE/userdata/app/gk/start.sh" ;;
        empty) { cat "$HOOKB"; } > "$WORK/rt_x_$RTCASE/userdata/app/gk/start.sh" ;;
    esac
    rt_run_start "$WORK/rt_x_$RTCASE" "$WORK/rt_x_$RTCASE.log"
    cat "$WORK/rt_x_$RTCASE/useremain/open-kobra/rescue/hook.block" "$WORK/rt_x_$RTCASE/useremain/open-kobra/rescue/start.sh.orig" | cmp -s - "$WORK/rt_x_$RTCASE/userdata/app/gk/start.sh" || fail "$RTCASE: start.sh kanca üzerinden onarılmadı"
    # trunc_if has STOCK_LINE_1..2 already run by the old shell before it hit the broken part? No: the hook is first,
    # the repair happens before any stock line runs, so the repaired file runs each line exactly once.
    cmp -s "$WORK/rt_all_lines" "$WORK/rt_x_$RTCASE.log" || fail "$RTCASE: onarım sonrası aynı açılış onarılmış dosyayla tam bir kez ilerlemeli: $(cat "$WORK/rt_x_$RTCASE.log")"
done
# the re-exec guard stops loops even if rescue.sh keeps reporting a replacement
rm -rf "$WORK/rt_x_loop"; cp -PRp "$RT_RK" "$WORK/rt_x_loop"
cat > "$WORK/rt_x_loop/useremain/open-kobra/rescue/rescue.sh" <<'EOF'
#!/bin/sh
echo run >> "${HOOK_LOG:?}.rescue"
exit 75
EOF
: > "$WORK/rt_x_loop.log.rescue"
rt_run_start "$WORK/rt_x_loop" "$WORK/rt_x_loop.log"
[ "$(wc -l < "$WORK/rt_x_loop.log.rescue" | tr -d ' ')" = "2" ] || fail "Yeniden exec en çok bir kez olmalı (rescue.sh 2 kez çalışmalı): $(cat "$WORK/rt_x_loop.log.rescue")"
cmp -s "$WORK/rt_all_lines" "$WORK/rt_x_loop.log" || fail "Döngü koruması: stok satırları bir kez çalışmalı"
# --- Why mv: a shell that is still reading start.sh keeps its old inode when the file is replaced by rename --------
MV_DIR="$WORK/mv_inode"
mkdir -p "$MV_DIR"
printf 'echo NEW >> "$MV_LOG"\n' > "$MV_DIR/new.sh"
cat > "$MV_DIR/running.sh" <<'EOF'
echo A >> "$MV_LOG"
mv "$MV_DIR/new.sh" "$MV_DIR/running.sh"
echo B >> "$MV_LOG"
echo C >> "$MV_LOG"
EOF
: > "$MV_DIR/log"
env MV_DIR="$MV_DIR" MV_LOG="$MV_DIR/log" sh "$MV_DIR/running.sh"
printf 'A\nB\nC\n' | cmp -s - "$MV_DIR/log" || fail "mv ile değiştirilen çalışan betik eski inode'dan okumaya devam etmeliydi: $(cat "$MV_DIR/log")"
has_lit "$MV_DIR/running.sh" 'echo NEW' || fail "mv sonrası yeni içerik yolda olmalı"

# --- Watcher: corrupt start.sh is repaired even when the hook never ran; uninstall removes every new artefact ------
rm -rf "$WORK/rt_w"; cp -PRp "$RT_RK" "$WORK/rt_w"
: > "$WORK/rt_w/userdata/app/gk/start.sh"
mkdir -p "$WORK/rt_w_bin"
cat > "$WORK/rt_w_bin/pidof" <<'EOF'
#!/bin/sh
[ "${1:-}" = "K3SysUi" ] && { printf '1234\n'; exit 0; }
exit 1
EOF
chmod +x "$WORK/rt_w_bin/pidof"
PATH="$WORK/rt_w_bin:$RES_BIN:$PATH" OPEN_KOBRA_ROOT="$WORK/rt_w" OPEN_KOBRA_RESCUE_INITIAL_DELAY=0 OPEN_KOBRA_RESCUE_START_STABLE_DELAY=0 \
    sh "$WORK/rt_w/useremain/open-kobra/rescue/rescue.sh" watch || fail "watch başarısız"
cat "$WORK/rt_w/useremain/open-kobra/rescue/hook.block" "$WORK/rt_w/useremain/open-kobra/rescue/start.sh.orig" | cmp -s - "$WORK/rt_w/userdata/app/gk/start.sh" || fail "watch modu boş start.sh'ı onarmadı"

run_swu_on_fake_root "$UNINSTALL_SWU" "$RT_RK" >/dev/null || fail "start.sh koruma testi: kaldırma başarısız"
[ ! -e "$RT_RK/useremain/open-kobra" ] || fail "Kaldırma sonrası open-kobra/rescue (hook.block, orig.fw dahil) kalmamalı"
cat "$RT_BODY" "$RT_PATCH" | cmp -s - "$RT_RK/userdata/app/gk/start.sh" || fail "Kaldırma sonrası start.sh bayt bayt kurulum öncesine dönmeli"
pass "start.sh koruması: bozuk start.sh onarılır, meşru Rinkhals değişikliğine dokunulmaz, kapılar çalışır, kanca yeniden exec ile açılışı sürdürür"

echo "21b. Birleşik hata raporu düzeltmeleri (docs/32): B-01 B-02 B-03 B-05 B-06 B-07 B-08 I-01 I-04 I-05 I-06..."
# the step-21 root with Rinkhals was uninstalled at its end: build a fresh installed one for these checks
RT_B="$WORK/rt_b21"
rt_make_root "$RT_B" 1
HOOKB="$RT_B/useremain/open-kobra/rescue/hook.block"

# ---- B-01: K3SysUi must be found through /proc (the printer has no pidof); zombie / stopped is not healthy ----------
B1_BIN="$WORK/b1_bin"
mkdir -p "$B1_BIN"
printf '#!/bin/sh\nexit 1\n' > "$B1_BIN/pidof"
printf '#!/bin/sh\nprintf "reboot\\n" >> "${MOCK_REBOOT_LOG:?}"\n' > "$B1_BIN/reboot"
printf '#!/bin/sh\nprintf "%%s\\n" "{\\"result\\":{\\"status\\":{\\"print_stats\\":{\\"state\\":\\"standby\\"}}}}"\n' > "$B1_BIN/wget"
chmod +x "$B1_BIN/pidof" "$B1_BIN/reboot" "$B1_BIN/wget"
b1_case() {
    # $1 label, $2 comm-or-empty, $3 cmdline-or-empty, $4 stat state letter-or-empty, $5 expected: healthy|dead
    B1R="$WORK/b1_$1"
    rm -rf "$B1R"
    cp -PRp "$RT_B" "$B1R"
    mkdir -p "$B1R/proc"
    sleep 30 &
    B1PID=$!
    mkdir -p "$B1R/proc/$B1PID"
    [ -z "$2" ] || printf '%s\n' "$2" > "$B1R/proc/$B1PID/comm"
    [ -z "$3" ] || printf '%b' "$3" > "$B1R/proc/$B1PID/cmdline"
    [ -z "$4" ] || printf '%s (K3SysUi) %s 1 1 1 0 -1\n' "$B1PID" "$4" > "$B1R/proc/$B1PID/stat"
    printf '2\n' > "$B1R/useremain/open-kobra/rescue/state"
    : > "$WORK/b1_reboots"
    PATH="$B1_BIN:$RES_BIN:$PATH" OPEN_KOBRA_ROOT="$B1R" OPEN_KOBRA_RESCUE_INITIAL_DELAY=0 OPEN_KOBRA_RESCUE_RECHECK_DELAY=0 \
        OPEN_KOBRA_RESCUE_START_STABLE_DELAY=0 MOCK_REBOOT_LOG="$WORK/b1_reboots" \
        sh "$B1R/useremain/open-kobra/rescue/rescue.sh" watch || fail "B-01 $1: watch başarısız"
    kill "$B1PID" 2>/dev/null || true
    wait "$B1PID" 2>/dev/null || true
    B1ST=$(tr -d ' \t\r\n' < "$B1R/useremain/open-kobra/rescue/state")
    if [ "$5" = "healthy" ]; then
        [ "$B1ST" = "0" ] || fail "B-01 $1: pidof yokken /proc'ta çalışan K3SysUi sağlıklı sayılmalıydı (state=$B1ST)"
        [ ! -s "$WORK/b1_reboots" ] || fail "B-01 $1: sağlıklı UI için reboot çağrılmamalıydı"
    else
        # not healthy: the watcher logs it; with auto recovery off (default) it changes nothing (PK-R04)
        [ "$B1ST" = "2" ] || fail "B-01 $1: ölü/durmuş K3SysUi sağlıklı sayılmamalı, sayaç da değişmemeli (state=$B1ST)"
        [ ! -s "$WORK/b1_reboots" ] || fail "B-01 $1: varsayılanda reboot yok"
        has_lit "$B1R/useremain/open-kobra/rescue/rescue.log" "UI sureci bulunamadi" || fail "B-01 $1: sağlıksız UI günlüğe yazılmalı"
    fi
}
b1_case comm K3SysUi "" "" healthy
b1_case cmdline "" './K3SysUi\0' "" healthy
b1_case sleeping K3SysUi "" S healthy
b1_case zombie K3SysUi "" Z dead
b1_case stopped K3SysUi "" T dead
b1_case other "otherprog" "" "" dead

# ---- B-02: firmware update then reinstall refreshes start.sh.orig / .fw; legacy install without .fw gets it backfilled
B2R="$WORK/b2_fwupdate"
rm -rf "$B2R"
cp -PRp "$RT_NORK" "$B2R"
printf '2.4.7.0\n' > "$B2R/useremain/dev/version"
{ cat "$RT_BODY"; printf 'echo NEW_FW_2470 >> "$HOOK_LOG"\n'; } > "$B2R/userdata/app/gk/start.sh"   # Anycubic update: fresh start.sh, no hook
chmod +x "$B2R/userdata/app/gk/start.sh"
cp "$B2R/userdata/app/gk/start.sh" "$WORK/b2_new_stock"
PATH="$RES_BIN:$PATH" run_swu_on_fake_root "$INSTALL_SWU" "$B2R" >/dev/null || fail "B-02: firmware güncellemesi sonrası yeniden kurulum başarısız"
cmp -s "$WORK/b2_new_stock" "$B2R/useremain/open-kobra/rescue/start.sh.orig" || fail "B-02: start.sh.orig yeni firmware'in start.sh'ından yenilenmedi"
[ "$(tr -d ' \t\r\n' < "$B2R/useremain/open-kobra/rescue/start.sh.orig.fw")" = "2.4.7.0" ] || fail "B-02: start.sh.orig.fw 2.4.7.0 olmalı"
cat "$B2R/useremain/open-kobra/rescue/hook.block" "$WORK/b2_new_stock" | cmp -s - "$B2R/userdata/app/gk/start.sh" || fail "B-02: kurulu start.sh = hook.block + yeni orig olmalı"
: > "$B2R/userdata/app/gk/start.sh"
rt_boot "$B2R"
[ "$RT_RC" = "75" ] || fail "B-02: yenilenen referansla boş start.sh onarılmalı (rc=$RT_RC)"
has_lit "$B2R/userdata/app/gk/start.sh" "NEW_FW_2470" || fail "B-02: onarılan start.sh yeni firmware içeriğini taşımalı"
# same firmware, hook present: orig is NOT touched on reinstall
cp "$B2R/useremain/open-kobra/rescue/start.sh.orig" "$WORK/b2_orig_keep"
PATH="$RES_BIN:$PATH" run_swu_on_fake_root "$INSTALL_SWU" "$B2R" >/dev/null || fail "B-02: aynı firmware yeniden kurulum başarısız"
cmp -s "$WORK/b2_orig_keep" "$B2R/useremain/open-kobra/rescue/start.sh.orig" || fail "B-02: aynı firmware'de start.sh.orig değişmemeli"
# legacy: hook + orig present, .fw missing, verified stock copy of this firmware exists
B2L="$WORK/b2_legacy"
rm -rf "$B2L"
cp -PRp "$RT_REAL" "$B2L"
rm -f "$B2L/useremain/open-kobra/rescue/start.sh.orig.fw"
PATH="$RES_BIN:$PATH" run_swu_on_fake_root "$INSTALL_SWU" "$B2L" >/dev/null || fail "B-02: eski kurulum üstüne yeniden kurulum başarısız"
[ "$(tr -d ' \t\r\n' < "$B2L/useremain/open-kobra/rescue/start.sh.orig.fw" 2>/dev/null)" = "2.4.6.7" ] || fail "B-02: eksik start.sh.orig.fw doğrulanmış stok kopyaya dayanarak yazılmalı"

# ---- ERR-05: hook present + stale/invalid start.sh.orig gets candidate rebuilt from start.sh non-hook body
STOCK_REF="$PROJECT_ROOT/rescue/manifests/K3_2.4.6.7.start.sh"
B5_ERR="$WORK/b5_err05"
rm -rf "$B5_ERR"
cp -PRp "$RT_REAL" "$B5_ERR"
# Simulate older 0.1.0/0.2.0 install: hook already in start.sh, but start.sh.orig is stale/corrupt (e.g. truncated)
head -n 5 "$STOCK_REF" > "$B5_ERR/useremain/open-kobra/rescue/start.sh.orig"
rm -f "$B5_ERR/useremain/open-kobra/rescue/start.sh.orig.fw"
PATH="$RES_BIN:$PATH" run_swu_on_fake_root "$INSTALL_SWU" "$B5_ERR" >/dev/null || fail "ERR-05: kanca var + eski start.sh.orig ile kurulum başarısız"
[ "$(tr -d ' \t\r\n' < "$B5_ERR/useremain/open-kobra/rescue/start.sh.orig.fw")" = "2.4.6.7" ] || fail "ERR-05: start.sh.orig.fw güncellenmeli"
cat "$STOCK_REF" "$RT_PATCH" > "$WORK/b5_orig_expected"
cmp -s "$WORK/b5_orig_expected" "$B5_ERR/useremain/open-kobra/rescue/start.sh.orig" || fail "ERR-05: start.sh.orig kanca dışı gövdeden yeniden üretilip beklenen stokla eşleşmeli"
cat "$B5_ERR/useremain/open-kobra/rescue/hook.block" "$WORK/b5_orig_expected" > "$WORK/b5_expected"
: > "$B5_ERR/userdata/app/gk/start.sh"
rt_boot "$B5_ERR"
[ "$RT_RC" = "75" ] || fail "ERR-05: boş start.sh yenilenen orig referansıyla onarılmalı (rc=$RT_RC)"
cmp -s "$WORK/b5_expected" "$B5_ERR/userdata/app/gk/start.sh" || fail "ERR-05: onarılan start.sh beklenen içeriğe dönmedi"
pass "ERR-05: kanca var + eski start.sh.orig senaryosunda referans yenilendi ve boot onarımı başarılı"

# ---- B-03: guard rejects half-written open_kobra_homing.cfg ---------------------------------------------------------
B3R="$WORK/b3_root"
make_fake_root "$B3R"
run_swu_on_fake_root "$INSTALL_SWU" "$B3R" >/dev/null || fail "B-03: kurulum başarısız"
B3CFG="$B3R/useremain/home/rinkhals/printer_data/config/open_kobra_homing.cfg"
B3MAIN="$B3R/useremain/home/rinkhals/printer_data/config/printer.klipper.cfg"
B3GUARD="$B3R/useremain/home/rinkhals/apps/05-open-kobra-guard/app.sh"
B3SHIP="$PROJECT_ROOT/config/open_kobra_homing.cfg"
b3_guard() { OPEN_KOBRA_ROOT="$B3R" "$B3GUARD" start || fail "B-03: guard 0 dönmeli"; }
b3_guard
cmp -s "$B3CFG" "$B3SHIP" || fail "B-03: sağlam dosyaya dokunulmamalı"
# cut right after the first opening "{% if" of the G28 body: a half-written file with an unclosed Jinja block
B3CUT=$(awk '/^\[gcode_macro G28\]/ { g = 1 } g && /\{% *if / { print NR; exit }' "$B3SHIP")
[ -n "$B3CUT" ] || fail "B-03: G28 içinde {% if bulunamadı"
head -n "$B3CUT" "$B3SHIP" > "$B3CFG"
b3_guard
cmp -s "$B3CFG" "$B3SHIP" || fail "B-03: Jinja bloğu ortasında kesilen dosya kalıcı kopyadan geri yüklenmeli"
has_line "$B3MAIN" "[include open_kobra_homing.cfg]" || fail "B-03: geri yüklenince include etkin kalmalı"
# cut exactly at a section boundary (balanced Jinja, still a strict prefix of the shipped file)
FORCE_LN=$(awk '/^\[gcode_macro FORCE_HOME\]/ { print NR; exit }' "$B3SHIP")
head -n $((FORCE_LN - 1)) "$B3SHIP" > "$B3CFG"
b3_guard
cmp -s "$B3CFG" "$B3SHIP" || fail "B-03: bölüm sınırında kesilen dosya geri yüklenmeli"
# user-edited but intact: untouched
sed 's/variable_backoff_mm: 10.0/variable_backoff_mm: 12.5/' "$B3SHIP" > "$B3CFG"
cp "$B3CFG" "$WORK/b3_user_edit"
b3_guard
cmp -s "$B3CFG" "$WORK/b3_user_edit" || fail "B-03: kullanıcının sağlam düzenlemesi ezilmemeli"
# no persistent copy: broken file cannot be restored -> include is switched off instead of crashing Klipper
head -n "$B3CUT" "$B3SHIP" > "$B3CFG"
rm -f "$B3R/useremain/home/rinkhals/open-kobra/open_kobra_homing.cfg"
b3_guard
has_lit "$B3MAIN" "# [include open_kobra_homing.cfg] # open-kobra/guard-disabled" || fail "B-03: geri yüklenemeyen bozuk dosyada include kapatılmalı"

# ---- B-07 / B-08: guard timeout default is clearly below Rinkhals' 5 s; no usable timeout -> never unbounded ---------
B7BIN="$WORK/b7_bin"
mkdir -p "$B7BIN"
cat > "$B7BIN/timeout" <<'EOF'
#!/bin/sh
printf '%s\n' "$*" >> "${MOCK_TIMEOUT_LOG:?}"
if [ "${1:-}" = "-t" ]; then shift 2; else shift 1; fi
exec "$@"
EOF
chmod +x "$B7BIN/timeout"
: > "$WORK/b7_timeout.log"
PATH="$B7BIN:$PATH" MOCK_TIMEOUT_LOG="$WORK/b7_timeout.log" OPEN_KOBRA_ROOT="$B3R" "$B3GUARD" start || fail "B-07: guard 0 dönmeli"
has_lit "$WORK/b7_timeout.log" "-t 3 sh " || fail "B-07: varsayılan bekçi zaman aşımı 3 sn olmalı: $(cat "$WORK/b7_timeout.log")"
: > "$WORK/b7_timeout.log"
PATH="$B7BIN:$PATH" MOCK_TIMEOUT_LOG="$WORK/b7_timeout.log" OPEN_KOBRA_GUARD_TIMEOUT=2 OPEN_KOBRA_ROOT="$B3R" "$B3GUARD" start || fail "B-07: guard 0 dönmeli"
has_lit "$WORK/b7_timeout.log" "-t 2 sh " || fail "B-07: OPEN_KOBRA_GUARD_TIMEOUT geçersiz kılma çalışmalı"

B8BIN="$WORK/b8_bin"
mkdir -p "$B8BIN"
printf '#!/bin/sh\nexit 127\n' > "$B8BIN/timeout"
chmod +x "$B8BIN/timeout"
rm -f "$WORK/b8_trace"
PATH="$B8BIN:$PATH" OPEN_KOBRA_GUARD_TEST_SLEEP=0 OPEN_KOBRA_GUARD_TRACE_FILE="$WORK/b8_trace" OPEN_KOBRA_ROOT="$B3R" "$B3GUARD" start || fail "B-08: kullanılabilir timeout yokken guard 0 dönmeli"
[ ! -e "$WORK/b8_trace" ] || fail "B-08: kullanılabilir timeout yokken guard_main sınırsız çalıştırılmamalı"
has_lit "$B3R/tmp/rinkhals/app-05-open-kobra-guard.log" "timeout" || fail "B-08: guard günlüğü timeout uyarısını içermeli"
# the start.sh hook: no usable timeout -> rescue.sh is not run unbounded, stock flow continues
B8R="$WORK/b8_hook"
rm -rf "$B8R"
cp -PRp "$RT_B" "$B8R"
{ cat "$HOOKB"; head -n 2 "$RT_BODY"; } > "$B8R/userdata/app/gk/start.sh"
cp "$B8R/userdata/app/gk/start.sh" "$WORK/b8_start_before"
: > "$WORK/b8_hook.log"
PATH="$B8BIN:$RES_BIN:$PATH" OPEN_KOBRA_ROOT="$B8R" OPEN_KOBRA_RESCUE_NO_WATCH=1 HOOK_LOG="$WORK/b8_hook.log" \
    sh "$B8R/userdata/app/gk/start.sh" || fail "B-08: timeout yokken start.sh durmamalıydı"
cmp -s "$WORK/b8_start_before" "$B8R/userdata/app/gk/start.sh" || fail "B-08: timeout yokken rescue.sh çalıştırılmamalıydı (start.sh değişti)"
printf 'STOCK_LINE_1\n' | cmp -s - "$WORK/b8_hook.log" || fail "B-08: timeout yokken stok akış sürmeliydi: $(cat "$WORK/b8_hook.log")"

# ---- B-06: a user's commented-out include outside our block must not abort the uninstall ---------------------------
B6R="$WORK/b6_root"
make_fake_root "$B6R"
run_swu_on_fake_root "$INSTALL_SWU" "$B6R" >/dev/null || fail "B-06: kurulum başarısız"
B6CFG="$B6R/useremain/home/rinkhals/printer_data/config/printer.klipper.cfg"
awk '/^#\*# <---/ && !done { print "# [include leviq3.cfg]"; print "#[include open_kobra_limits*.cfg]"; done = 1 } { print }' "$B6CFG" > "$B6CFG.new" && mv "$B6CFG.new" "$B6CFG"
has_line "$B6CFG" "# [include leviq3.cfg]" || fail "B-06: test hazırlığı başarısız"
run_swu_on_fake_root "$UNINSTALL_SWU" "$B6R" >/dev/null || fail "B-06: yorum satırındaki include kaldırmayı iptal etmemeli"
has_line "$B6CFG" "# [include leviq3.cfg]" || fail "B-06: kullanıcının yorum satırına dokunulmamalı"
[ ! -e "$B6R/useremain/home/rinkhals/apps/05-open-kobra-guard" ] || fail "B-06: kaldırma tamamlanmalıydı"
if has_lit "$B6CFG" "# open-kobra/begin"; then
    fail "B-06: open-kobra bloğu temizlenmeli"
fi

# ---- B-05: a running kobra-screen is stopped by install/uninstall -> the stock UI must come back -------------------
b5_prepare() {
    B5R="$1"
    make_fake_root "$B5R"
    mkdir -p "$B5R/userdata/app/gk" "$B5R/useremain/home/rinkhals/apps/kobra-screen"
    printf '#!/bin/sh\n: > "%s/tmp/k3sysui_started"\n' "$B5R" > "$B5R/userdata/app/gk/K3SysUi"
    chmod +x "$B5R/userdata/app/gk/K3SysUi"
    b5_mock_screen "$B5R"
}
b5_mock_screen() {
    : > "$1/tmp/ks_is_running"
    cat > "$1/useremain/home/rinkhals/apps/kobra-screen/app.sh" <<'EOF'
#!/bin/sh
R="${OPEN_KOBRA_ROOT:-}"
case "${1:-}" in
    status)
        if [ -f "$R/tmp/ks_is_running" ]; then printf 'Status: started\nPIDs: 9999\nLog: x\n'; else printf 'Status: stopped\nPIDs: \nLog: x\n'; fi
        ;;
    stop) rm -f "$R/tmp/ks_is_running" ;;
    start) : > "$R/tmp/ks_is_running" ;;
esac
EOF
    chmod +x "$1/useremain/home/rinkhals/apps/kobra-screen/app.sh"
}
b5_wait_marker() {
    B5I=0
    while [ ! -f "$1/tmp/k3sysui_started" ] && [ "$B5I" -lt 30 ]; do
        sleep 0.1
        B5I=$((B5I + 1))
    done
    [ -f "$1/tmp/k3sysui_started" ]
}
# install: kobra-screen was started by hand (no .enabled) -> it is stopped for the update and not restarted
b5_prepare "$WORK/b5_install"
OPEN_KOBRA_ENSURE_STOCK_UI=1 run_swu_on_fake_root "$INSTALL_SWU" "$WORK/b5_install" >/dev/null || fail "B-05: kurulum başarısız"
b5_wait_marker "$WORK/b5_install" || fail "B-05: kurulum kobra-screen'i durdurup geri başlatmadığında stok K3SysUi başlatılmalıydı"
# install, nothing was running: stock UI must NOT be touched
b5_prepare "$WORK/b5_idle"
rm -f "$WORK/b5_idle/tmp/ks_is_running"
OPEN_KOBRA_ENSURE_STOCK_UI=1 run_swu_on_fake_root "$INSTALL_SWU" "$WORK/b5_idle" >/dev/null || fail "B-05: boşta kurulum başarısız"
[ ! -e "$WORK/b5_idle/tmp/k3sysui_started" ] || fail "B-05: kobra-screen çalışmıyorken K3SysUi başlatılmamalı"
# uninstall with kobra-screen running
b5_prepare "$WORK/b5_uninstall"
run_swu_on_fake_root "$INSTALL_SWU" "$WORK/b5_uninstall" >/dev/null || fail "B-05: kurulum başarısız (kaldırma testi)"
rm -f "$WORK/b5_uninstall/tmp/k3sysui_started"
b5_mock_screen "$WORK/b5_uninstall"
OPEN_KOBRA_ENSURE_STOCK_UI=1 run_swu_on_fake_root "$UNINSTALL_SWU" "$WORK/b5_uninstall" >/dev/null || fail "B-05: kaldırma başarısız"
b5_wait_marker "$WORK/b5_uninstall" || fail "B-05: çalışan kobra-screen kaldırılınca stok K3SysUi başlatılmalıydı"
# (the baseline restores the pre-existing kobra-screen dir, as for any pre-existing app)
# tests never launch the real binary unless asked to
b5_prepare "$WORK/b5_off"
run_swu_on_fake_root "$INSTALL_SWU" "$WORK/b5_off" >/dev/null || fail "B-05: varsayılan kurulum başarısız"
[ ! -e "$WORK/b5_off/tmp/k3sysui_started" ] || fail "B-05: ENSURE_STOCK_UI olmadan test kökünde K3SysUi başlatılmamalı"

# ---- I-01: one version everywhere ------------------------------------------------------------------------------------
PKG_V=$(tr -d ' \t\r\n' < "$PROJECT_ROOT/VERSION")
GUARD_V=$(sed -n 's/.*"version"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' "$PROJECT_ROOT/apps/05-open-kobra-guard/app.json" | head -n 1)
[ "$PKG_V" = "$GUARD_V" ] || fail "I-01: VERSION ($PKG_V) ile guard app.json ($GUARD_V) aynı olmalı"
[ "$(tr -d ' \t\r\n' < "$WORK/unpack_install/update_swu/VERSION")" = "$PKG_V" ] || fail "I-01: paket VERSION'ı kaynak VERSION ile aynı olmalı"
[ "$(sed -n 's/.*"version"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' "$WORK/unpack_install/update_swu/apps/kobra-screen/app.json" | head -n 1)" = "$PKG_V" ] || fail "I-01: paket kobra-screen/app.json sürümü ($PKG_V) olmalı"
[ "$(sed -n 's/.*"version"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' "$WORK/unpack_install/update_swu/apps/ace-standalone/app.json" | head -n 1)" = "$PKG_V" ] || fail "I-01: paket ace-standalone/app.json sürümü ($PKG_V) olmalı"
I1R="$WORK/i1_root"
make_fake_root "$I1R"
printf '0.1.0\n' > "$I1R/useremain/home/rinkhals/.open-kobra-version"
run_swu_on_fake_root "$INSTALL_SWU" "$I1R" > "$WORK/i1_install.log" || fail "I-01: yükseltme kurulumu başarısız"
[ "$(tr -d ' \t\r\n' < "$I1R/useremain/home/rinkhals/.open-kobra-version")" = "$PKG_V" ] || fail "I-01: .open-kobra-version paket sürümüne güncellenmeli"
has_lit "$I1R/useremain/rinkhals/open-kobra-install.log" "sürüm değişikliği: 0.1.0 -> $PKG_V" || fail "I-01: yükseltme günlüğü eski -> yeni sürümü göstermeli"
[ "$(OPEN_KOBRA_ROOT="$I1R" "$I1R/useremain/home/rinkhals/apps/05-open-kobra-guard/app.sh" version)" = "$PKG_V" ] || fail "I-01: guard sürümü paket sürümüyle aynı olmalı"
# build refuses a guard/VERSION mismatch
VT="$WORK/vt"
rm -rf "$VT"
mkdir -p "$VT/open-kobra"
(cd "$PROJECT_ROOT" && tar -cf - --exclude=./dist .) | (cd "$VT/open-kobra" && tar -xf -)
for LNK in kobra-screen ace-standalone leviq3-klipper ace-driver; do
    ln -s "$PARENT_ROOT/$LNK" "$VT/$LNK"
done
sed 's/"version": "[^"]*"/"version": "9.9.9"/' "$VT/open-kobra/apps/05-open-kobra-guard/app.json" > "$VT/guard_app.json.new"
mv "$VT/guard_app.json.new" "$VT/open-kobra/apps/05-open-kobra-guard/app.json"
if (cd "$VT/open-kobra" && OPEN_KOBRA_DIST_DIR="$VT/out" ./build.sh >/dev/null 2>&1); then
    fail "I-01: VERSION ile guard app.json uyuşmazken derleme başarısız olmalıydı"
fi

# build refuses a kobra-screen/VERSION mismatch
VT_KS="$WORK/vt_ks"
rm -rf "$VT_KS"
mkdir -p "$VT_KS/open-kobra" "$VT_KS/fake_kobra_screen"
(cd "$PROJECT_ROOT" && tar -cf - --exclude=./dist .) | (cd "$VT_KS/open-kobra" && tar -xf -)
for LNK in ace-standalone leviq3-klipper ace-driver; do
    ln -s "$PARENT_ROOT/$LNK" "$VT_KS/$LNK"
done
(cd "$PARENT_ROOT/kobra-screen" && tar -cf - --exclude=./tools/lvgl_sim/.cache --exclude=./preview .) | (cd "$VT_KS/fake_kobra_screen" && tar -xf -)
sed 's/"version": "[^"]*"/"version": "9.9.9"/' "$VT_KS/fake_kobra_screen/app.json" > "$VT_KS/ks_app.json.new"
mv "$VT_KS/ks_app.json.new" "$VT_KS/fake_kobra_screen/app.json"
ln -s "$VT_KS/fake_kobra_screen" "$VT_KS/kobra-screen"
if (cd "$VT_KS/open-kobra" && OPEN_KOBRA_DIST_DIR="$VT_KS/out" ./build.sh >/dev/null 2>&1); then
    fail "I-01: VERSION ile kobra-screen app.json uyuşmazken derleme başarısız olmalıydı"
fi

# build refuses an ace-standalone/VERSION mismatch
VT_AS="$WORK/vt_as"
rm -rf "$VT_AS"
mkdir -p "$VT_AS/open-kobra" "$VT_AS/fake_ace_standalone"
(cd "$PROJECT_ROOT" && tar -cf - --exclude=./dist .) | (cd "$VT_AS/open-kobra" && tar -xf -)
for LNK in kobra-screen leviq3-klipper ace-driver; do
    ln -s "$PARENT_ROOT/$LNK" "$VT_AS/$LNK"
done
(cd "$PARENT_ROOT/ace-standalone" && tar -cf - .) | (cd "$VT_AS/fake_ace_standalone" && tar -xf -)
sed 's/"version": "[^"]*"/"version": "9.9.9"/' "$VT_AS/fake_ace_standalone/app.json" > "$VT_AS/as_app.json.new"
mv "$VT_AS/as_app.json.new" "$VT_AS/fake_ace_standalone/app.json"
ln -s "$VT_AS/fake_ace_standalone" "$VT_AS/ace-standalone"
if (cd "$VT_AS/open-kobra" && OPEN_KOBRA_DIST_DIR="$VT_AS/out" ./build.sh >/dev/null 2>&1); then
    fail "I-01: VERSION ile ace-standalone app.json uyuşmazken derleme başarısız olmalıydı"
fi

# ---- I-04: a present-but-broken ace-driver fails the build (explicit opt-out only); missing dir still builds -------
if OPEN_KOBRA_ACE_DRIVER_SRC="$INC_ACE" OPEN_KOBRA_DIST_DIR="$WORK/dist_i4a" "$PROJECT_ROOT/build.sh" > "$WORK/i4a.log" 2>&1; then
    fail "I-04: eksik ace-driver ile derleme başarısız olmalıydı"
fi
has_lit "$WORK/i4a.log" "HATA: ace-driver paketlenemedi" || fail "I-04: eksik ace-driver hata mesajı yok"
if OPEN_KOBRA_ACE_DRIVER_SRC="$BRK_ACE" OPEN_KOBRA_DIST_DIR="$WORK/dist_i4b" "$PROJECT_ROOT/build.sh" > "$WORK/i4b.log" 2>&1; then
    fail "I-04: sözdizimi hatalı ace-driver ile derleme başarısız olmalıydı"
fi
OPEN_KOBRA_ALLOW_NO_ACE_DRIVER=1 OPEN_KOBRA_ACE_DRIVER_SRC="$BRK_ACE" OPEN_KOBRA_DIST_DIR="$WORK/dist_i4c" "$PROJECT_ROOT/build.sh" > "$WORK/i4c.log" 2>&1 || fail "I-04: OPEN_KOBRA_ALLOW_NO_ACE_DRIVER=1 ile sürücüsüz derleme başarılı olmalı"
has_lit "$WORK/i4c.log" "atlandı" || fail "I-04: izinli atlama bilgisi yok"
# real tree: when it is there and complete, the dist package must carry it
if [ -f "$PARENT_ROOT/ace-driver/klippy/extras/ace/__init__.py" ] && [ -f "$PARENT_ROOT/ace-driver/klippy/extras/temperature_ace.py" ]; then
    [ -d "$WORK/unpack_install/update_swu/ace-driver" ] || fail "I-04: gerçek ace-driver tam ama dist paketinde yok"
fi
# driver-less package over an installed driver: driver stays, log says so
ACE_UP="$WORK/ace_upgrade_root"
ace_make_root "$ACE_UP"
run_swu_on_fake_root "$ACE_INSTALL_SWU" "$ACE_UP" >/dev/null || fail "I-04: sürücülü kurulum başarısız"
run_swu_on_fake_root "$WORK/dist_none/install/aGVscF9zb3Nf/update.swu" "$ACE_UP" >/dev/null || fail "I-04: sürücüsüz yükseltme başarısız"
has_lit "$ACE_UP/useremain/rinkhals/open-kobra-install.log" "olduğu gibi bırakıldı" || fail "I-04: sürücüsüz yükseltme günlüğü mevcut sürücüyü belirtmeli"
cmp -s "$ACE_UP/useremain/home/rinkhals/apps/vanilla-klipper/klippy/extras/ace/manager.py" "$FAKE_ACE/klippy/extras/ace/manager.py" || fail "I-04: sürücüsüz yükseltme kurulu sürücüye dokunmamalı"
run_swu_on_fake_root "$UNINSTALL_SWU" "$ACE_UP" >/dev/null || fail "I-04: yükseltme sonrası kaldırma başarısız"
ace_check_restored "$ACE_UP" "sürücüsüz yükseltme sonrası kaldırma"

# ---- I-05: PC-only render_pil.py is not shipped -----------------------------------------------------------------------
[ ! -e "$WORK/unpack_install/update_swu/apps/kobra-screen/kobra_screen/render_pil.py" ] || fail "I-05: render_pil.py pakete girmemeli"

# ---- I-06: relative OPEN_KOBRA_DIST_DIR ------------------------------------------------------------------------------
mkdir -p "$WORK/rel_cwd"
(cd "$WORK/rel_cwd" && OPEN_KOBRA_ACE_DRIVER_SRC="$FAKE_ACE" OPEN_KOBRA_DIST_DIR="rel_out/dist" "$PROJECT_ROOT/build.sh" >/dev/null 2>&1) || fail "I-06: göreli OPEN_KOBRA_DIST_DIR ile derleme başarısız"
[ -f "$WORK/rel_cwd/rel_out/dist/install/aGVscF9zb3Nf/update.swu" ] || fail "I-06: göreli hedefte kurulum paketi yok"
[ -f "$WORK/rel_cwd/rel_out/dist/uninstall/aGVscF9zb3Nf/update.swu" ] || fail "I-06: göreli hedefte kaldırma paketi yok"
pass "Hata raporu düzeltmeleri (B-01 B-02 B-03 B-05 B-06 B-07 B-08 I-01 I-04 I-05 I-06) testleri geçti"

echo "21c. PK-R01..R05 (denetçi): altın kopya doğrulaması, küçük kanca, exec yok, hızlı ikili denetimi..."

# ---- PK-R01: the official start.sh travels with the package; a cut-off start.sh never becomes the reference ---------
[ "$(md5sum "$WORK/unpack_install/update_swu/rescue/manifests/K3_2.4.6.7.start.sh" | awk '{print $1}')" = "b29684d20aa7e5d73bdfdab543d72d9f" ] || fail "PK-R01: paketteki resmi start.sh md5 uyuşmuyor"
pr1_root() {
    # $1 dir, $2 fw, $3 start.sh source file
    PR1R="$1"
    make_fake_root "$PR1R"
    mkdir -p "$PR1R/useremain/dev" "$PR1R/userdata/app/gk"
    printf '%s\n' "$2" > "$PR1R/useremain/dev/version"
    cp "$3" "$PR1R/userdata/app/gk/start.sh"
    chmod +x "$PR1R/userdata/app/gk/start.sh"
    for PRB in gkapi K3SysUi gklib gkcam; do
        printf 'STOCK_VALID_%s\n' "$PRB" > "$PR1R/userdata/app/gk/$PRB"
        chmod +x "$PR1R/userdata/app/gk/$PRB"
    done
}
pr1_expect_refused() {
    cmp -s "$WORK/pr1_src" "$1/userdata/app/gk/start.sh" || fail "PK-R01 $2: start.sh'a dokunulmamalıydı"
    if has_lit "$1/userdata/app/gk/start.sh" "# open-kobra-rescue/begin"; then
        fail "PK-R01 $2: doğrulama başarısızken kanca EKLENMEMELİYDİ"
    fi
    [ ! -e "$1/useremain/open-kobra/rescue/start.sh.orig" ] || fail "PK-R01 $2: bozuk start.sh referans (orig) olarak kaydedilmemeli"
    has_lit "$1/useremain/rinkhals/open-kobra-install.log" "EKLENMEDİ" || fail "PK-R01 $2: kurulum günlüğü kancanın eklenmediğini söylemeli"
}
STOCK_REF="$PROJECT_ROOT/rescue/manifests/K3_2.4.6.7.start.sh"
# the auditor's "badorig": first 14 lines of the stock start.sh (valid syntax, no launch lines)
head -n 14 "$STOCK_REF" > "$WORK/pr1_src"
sh -n "$WORK/pr1_src" || fail "PK-R01: badorig senaryosu geçerli sözdizimli olmalı"
pr1_root "$WORK/pr1_badorig" 2.4.6.7 "$WORK/pr1_src"
PATH="$RES_BIN:$PATH" run_swu_on_fake_root "$INSTALL_SWU" "$WORK/pr1_badorig" >/dev/null || fail "PK-R01: kurulum başarısız (kesik stok)"
pr1_expect_refused "$WORK/pr1_badorig" "ilk 14 satır"
# launch lines present but the stock part differs from the official one (a line missing)
awk '$0 != "killall adbd"' "$STOCK_REF" > "$WORK/pr1_src"
pr1_root "$WORK/pr1_altered" 2.4.6.7 "$WORK/pr1_src"
PATH="$RES_BIN:$PATH" run_swu_on_fake_root "$INSTALL_SWU" "$WORK/pr1_altered" >/dev/null || fail "PK-R01: kurulum başarısız (değişmiş stok)"
pr1_expect_refused "$WORK/pr1_altered" "resmi içerikten farklı"
# unknown firmware without launch lines
printf 'echo hello\n' > "$WORK/pr1_src"
pr1_root "$WORK/pr1_nolaunch" 9.9.9.9 "$WORK/pr1_src"
PATH="$RES_BIN:$PATH" run_swu_on_fake_root "$INSTALL_SWU" "$WORK/pr1_nolaunch" >/dev/null || fail "PK-R01: kurulum başarısız (başlatma satırsız)"
pr1_expect_refused "$WORK/pr1_nolaunch" "başlatma satırı yok"
# the official file itself is accepted (and with the Rinkhals block appended)
for PRWITH in 0 1; do
    cp "$STOCK_REF" "$WORK/pr1_src"
    [ "$PRWITH" = "0" ] || cat "$RT_PATCH" >> "$WORK/pr1_src"
    pr1_root "$WORK/pr1_ok$PRWITH" 2.4.6.7 "$WORK/pr1_src"
    PATH="$RES_BIN:$PATH" run_swu_on_fake_root "$INSTALL_SWU" "$WORK/pr1_ok$PRWITH" >/dev/null || fail "PK-R01: resmi start.sh ile kurulum başarısız"
    [ -f "$WORK/pr1_ok$PRWITH/useremain/open-kobra/rescue/start.sh.orig" ] || fail "PK-R01: resmi start.sh referans olarak kaydedilmeli ($PRWITH)"
    [ "$(head -n 1 "$WORK/pr1_ok$PRWITH/userdata/app/gk/start.sh")" = "# open-kobra-rescue/begin" ] || fail "PK-R01: resmi start.sh'a kanca eklenmeli ($PRWITH)"
done
# boot-time: a damaged reference is never used to "repair" anything
rt_gate_orig() {
    rm -rf "$WORK/pr1_g"
    cp -PRp "$RT_REAL" "$WORK/pr1_g"
    cat "$2" > "$WORK/pr1_g/useremain/open-kobra/rescue/start.sh.orig"
    rt_gate_case "$1" "$WORK/pr1_g"
}
head -n 14 "$STOCK_REF" > "$WORK/pr1_src"
rt_gate_orig "PK-R01 orig ilk 14 satır" "$WORK/pr1_src"
awk '$0 != "killall adbd"' "$STOCK_REF" > "$WORK/pr1_src"
rt_gate_orig "PK-R01 orig resmi içerikten farklı" "$WORK/pr1_src"

# ---- PK-R02 / PK-R03: tiny hook, no exec, same stock lines once ---------------------------------------------------------
HK_N=$(wc -l < "$RT_B/useremain/open-kobra/rescue/hook.block" | tr -d ' ')
[ "$HK_N" -le 14 ] || fail "PK-R02: kanca küçük kalmalı (satır sayısı $HK_N)"
for NOPE in "exec " "timeout" "command -v"; do
    if has_lit "$RT_B/useremain/open-kobra/rescue/hook.block" "$NOPE"; then
        fail "PK-R02/R03: kanca '$NOPE' içermemeli (mantık rescue.sh'ta; exec yok)"
    fi
done
if command -v dash >/dev/null 2>&1; then
    for DSH in "$PROJECT_ROOT/rescue/rescue.sh" "$PROJECT_ROOT/swu/install/update.sh" "$PROJECT_ROOT/swu/uninstall/update.sh" \
        "$PROJECT_ROOT/apps/05-open-kobra-guard/app.sh" "$RT_B/useremain/open-kobra/rescue/hook.block" "$RT_B/userdata/app/gk/start.sh"; do
        dash -n "$DSH" || fail "PK-R02: dash -n başarısız: $DSH"
    done
    rm -rf "$WORK/pk2_dash"
    cp -PRp "$RT_B" "$WORK/pk2_dash"
    { cat "$RT_B/useremain/open-kobra/rescue/hook.block"; head -n 4 "$RT_BODY"; } > "$WORK/pk2_dash/userdata/app/gk/start.sh"
    : > "$WORK/pk2_dash.log"
    (cd "$STUBS" && PATH="$RES_BIN:$PATH" OPEN_KOBRA_ROOT="$WORK/pk2_dash" OPEN_KOBRA_RESCUE_NO_WATCH=1 OPEN_KOBRA_RESCUE_START_STABLE_DELAY=0 HOOK_LOG="$WORK/pk2_dash.log" \
        dash "$WORK/pk2_dash/userdata/app/gk/start.sh") || fail "PK-R02: dash altında onarım+yeniden çalıştırma başarısız"
    cmp -s "$WORK/rt_all_lines" "$WORK/pk2_dash.log" || fail "PK-R02: dash altında stok satırlar bir kez çalışmalı: $(cat "$WORK/pk2_dash.log")"
else
    echo "  [INFO] dash yok: kanca/rescue.sh yalnızca bash (sh) altında çalıştırıldı; gerçek BusyBox ash doğrulaması yazıcıda yapılmalı"
fi

# ---- PK-R05: untouched binaries are not hashed at boot; truncated / same-size-different-mtime ones are --------------
PR5="$WORK/pr5_root"
rm -rf "$PR5"
cp -PRp "$RT_REAL" "$PR5"
pr5_boot() {
    : > "$WORK/pr5_md5.log"
    PATH="$RES_BIN:$PATH" MD5_CALL_LOG="$WORK/pr5_md5.log" OPEN_KOBRA_ROOT="$PR5" OPEN_KOBRA_RESCUE_NO_WATCH=1 OPEN_KOBRA_RESCUE_START_STABLE_DELAY=0 \
        sh "$PR5/useremain/open-kobra/rescue/rescue.sh" boot || fail "PK-R05: boot başarısız"
}
pr5_boot
if awk '/userdata\/app\/gk\/(gkapi|K3SysUi|gklib|gkcam)$/ { f = 1 } END { exit !f }' "$WORK/pr5_md5.log"; then
    fail "PK-R05: dokunulmamış ikililer her açılışta md5'lenmemeli: $(cat "$WORK/pr5_md5.log")"
fi
printf 'XXXXXXXXXXXXXXXXXX' > "$PR5/userdata/app/gk/gkapi"          # same size as 'STOCK_VALID_gkapi\n'
touch -d '2001-01-01 00:00:00' "$PR5/userdata/app/gk/gkapi"
pr5_boot
has_line "$PR5/userdata/app/gk/gkapi" "STOCK_VALID_gkapi" || fail "PK-R05: aynı boyutlu ama mtime'ı farklı bozuk ikili onarılmalı"
pr5_boot
if has_lit "$WORK/pr5_md5.log" "userdata/app/gk/gkapi"; then
    fail "PK-R05: onarım sonrası ikili (mtime korunarak) tekrar md5'lenmemeli"
fi
printf 'HALF' > "$PR5/userdata/app/gk/K3SysUi"
pr5_boot
has_line "$PR5/userdata/app/gk/K3SysUi" "STOCK_VALID_K3SysUi" || fail "PK-R05: kesik ikili onarılmalı"
pass "PK-R01..R05: altın kopya doğrulaması, küçük/exec'siz kanca, hızlı ikili denetimi testleri geçti"

echo "22. ERR-05: start.sh.orig güvenli yeniden üretimi (kanca var + eski/uyumsuz start.sh.orig)..."
# 22a. Scenario: Hook already exists in start.sh, but start.sh.orig is stale/incompatible (e.g. from 0.1.0/0.2.0).
# Underlying start.sh has intact stock 2.4.6.7 content (outside the hook).
# update.sh must regenerate start.sh.orig from the hook-free part of start.sh, verify it against official 2.4.6.7,
# and write start.sh.orig.fw so 'start.sh.orig resmi-start.sh-ile-uyusmuyor' is prevented and repair works.
ERR5_ROOT="$WORK/err05_root"
rm -rf "$ERR5_ROOT"
rt_make_root "$ERR5_ROOT" 1 2.4.6.7 "$PROJECT_ROOT/rescue/manifests/K3_2.4.6.7.start.sh"
printf 'echo OLD_STALE_ORIG\n' > "$ERR5_ROOT/useremain/open-kobra/rescue/start.sh.orig"
printf '0.1.0\n' > "$ERR5_ROOT/useremain/open-kobra/rescue/start.sh.orig.fw"

PATH="$RES_BIN:$PATH" run_swu_on_fake_root "$INSTALL_SWU" "$ERR5_ROOT" >/dev/null || fail "ERR-05: kanca varken yeniden kurulum başarısız"

[ -f "$ERR5_ROOT/useremain/open-kobra/rescue/start.sh.orig" ] || fail "ERR-05: start.sh.orig oluşturulmadı"
[ "$(tr -d ' \t\r\n' < "$ERR5_ROOT/useremain/open-kobra/rescue/start.sh.orig.fw")" = "2.4.6.7" ] || fail "ERR-05: start.sh.orig.fw 2.4.6.7 olmalı"
if has_lit "$ERR5_ROOT/useremain/open-kobra/rescue/start.sh.orig" "OLD_STALE_ORIG"; then
    fail "ERR-05: eski start.sh.orig yenilenmedi"
fi

awk '
/^# open-kobra-rescue\/begin/ { skip = 1; next }
/^# open-kobra-rescue\/end/ { skip = 0; next }
skip == 0 { print }
' "$ERR5_ROOT/userdata/app/gk/start.sh" > "$WORK/err05_hook_free_expected"
cmp -s "$WORK/err05_hook_free_expected" "$ERR5_ROOT/useremain/open-kobra/rescue/start.sh.orig" || fail "ERR-05: start.sh.orig kanca dışı içerikle birebir eşleşmeli"

# Verify rescue boot diagnoses start.sh.orig as healthy (no "resmi-start.sh-ile-uyusmuyor")
# and successfully repairs a damaged start.sh:
: > "$ERR5_ROOT/userdata/app/gk/start.sh"
rt_boot "$ERR5_ROOT"
[ "$RT_RC" = "75" ] || fail "ERR-05: onarım sonrası boot 75 dönmeli (dönen: $RT_RC)"
cat "$ERR5_ROOT/useremain/open-kobra/rescue/hook.block" "$ERR5_ROOT/useremain/open-kobra/rescue/start.sh.orig" > "$WORK/err05_repaired_expected"
cmp -s "$WORK/err05_repaired_expected" "$ERR5_ROOT/userdata/app/gk/start.sh" || fail "ERR-05: start.sh hook + yenilenen orig ile onarılmalı"

# Verify rescue boot does not reject intact start.sh (does not log resmi-start.sh-ile-uyusmuyor)
rt_boot "$ERR5_ROOT"
[ "$RT_RC" = "0" ] || fail "ERR-05: onarılan start.sh ile rescue boot 0 dönmeli (dönen: $RT_RC)"
[ -f "$ERR5_ROOT/useremain/open-kobra/rescue/rescue.log" ] || fail "ERR-05: rescue.log oluşturulmalı"
if has_lit "$ERR5_ROOT/useremain/open-kobra/rescue/rescue.log" "resmi-start.sh-ile-uyusmuyor"; then
    fail "ERR-05: rescue boot start.sh.orig için resmi-start.sh-ile-uyusmuyor hatası vermemeli"
fi
has_lit "$ERR5_ROOT/useremain/open-kobra/rescue/rescue.log" "start.sh beklenen icerikle ayni" || fail "ERR-05: rescue boot sağlam start.sh için beklenen günlük kaydını yazmalı"

# 22a-2. The hook runs before Rinkhals: the stock firmware has no cmp. The repair must work without it.
NOCMP_BIN="$WORK/nocmp_bin"
mkdir -p "$NOCMP_BIN"
ln -s /usr/bin/* "$NOCMP_BIN/" 2>/dev/null || true
rm -f "$NOCMP_BIN/cmp"
: > "$ERR5_ROOT/userdata/app/gk/start.sh"
NOCMP_RC=0
PATH="$NOCMP_BIN" OPEN_KOBRA_ROOT="$ERR5_ROOT" OPEN_KOBRA_RESCUE_NO_WATCH=1 OPEN_KOBRA_RESCUE_START_STABLE_DELAY=0 \
    sh "$ERR5_ROOT/useremain/open-kobra/rescue/rescue.sh" boot || NOCMP_RC=$?
[ "$NOCMP_RC" = "75" ] || fail "cmp olmayan stok ortamda start.sh onarımı 75 dönmeli (dönen: $NOCMP_RC)"
cmp -s "$WORK/err05_repaired_expected" "$ERR5_ROOT/userdata/app/gk/start.sh" || fail "cmp olmayan stok ortamda start.sh onarılmadı"

# 22b. Scenario: Hook already exists, but the hook-free part is ITSELF broken/insane
# (e.g. truncated or syntax error). update.sh must NOT produce a broken start.sh.orig or write .fw.
ERR5_BROKEN="$WORK/err05_broken"
rm -rf "$ERR5_BROKEN"
rt_make_root "$ERR5_BROKEN" 1 2.4.6.7 "$PROJECT_ROOT/rescue/manifests/K3_2.4.6.7.start.sh"
{
    cat "$ERR5_BROKEN/useremain/open-kobra/rescue/hook.block"
    printf 'if [ broken_syntax_no_fi\n'
} > "$ERR5_BROKEN/userdata/app/gk/start.sh"
rm -f "$ERR5_BROKEN/useremain/open-kobra/rescue/start.sh.orig"
rm -f "$ERR5_BROKEN/useremain/open-kobra/rescue/start.sh.orig.fw"

PATH="$RES_BIN:$PATH" run_swu_on_fake_root "$INSTALL_SWU" "$ERR5_BROKEN" >/dev/null || fail "ERR-05: bozuk start.sh ile kurulum başarısız olmamalı (uyarı vermeli)"
[ ! -f "$ERR5_BROKEN/useremain/open-kobra/rescue/start.sh.orig" ] || fail "ERR-05: bozuk kanca dışı içerik start.sh.orig olarak kaydedilmemeli"
[ ! -f "$ERR5_BROKEN/useremain/open-kobra/rescue/start.sh.orig.fw" ] || fail "ERR-05: doğrulanamayan orig için .fw yazılmamalı"

pass "ERR-05: kanca varken eski/uyumsuz start.sh.orig güvenli yeniden üretimi ve doğrulama testleri geçti"

echo "23. ERR-07: build.sh app.json version alanları VERSION ile aynı olmalı..."
# (1) Check root VERSION file
[ -f "$PROJECT_ROOT/VERSION" ] || fail "ERR-07: VERSION dosyası bulunamadı"
EXP_VER=$(tr -d ' \t\r\n' < "$PROJECT_ROOT/VERSION")
[ -n "$EXP_VER" ] || fail "ERR-07: VERSION dosyası boş"

# (2) Check source app.json files
SRC_KS_VER=$(sed -n 's/.*"version"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' "$PARENT_ROOT/kobra-screen/app.json" | head -n 1)
[ "$SRC_KS_VER" = "$EXP_VER" ] || fail "ERR-07: kobra-screen/app.json version $EXP_VER olmalı (mevcut: $SRC_KS_VER)"

SRC_ACE_VER=$(sed -n 's/.*"version"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' "$PARENT_ROOT/ace-standalone/app.json" | head -n 1)
[ "$SRC_ACE_VER" = "$EXP_VER" ] || fail "ERR-07: ace-standalone/app.json version $EXP_VER olmalı (mevcut: $SRC_ACE_VER)"

SRC_GUARD_VER=$(sed -n 's/.*"version"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' "$PROJECT_ROOT/apps/05-open-kobra-guard/app.json" | head -n 1)
[ "$SRC_GUARD_VER" = "$EXP_VER" ] || fail "ERR-07: apps/05-open-kobra-guard/app.json version $EXP_VER olmalı (mevcut: $SRC_GUARD_VER)"

# (3) Check unpack_install packaged app.json files
PKG_KS_VER=$(sed -n 's/.*"version"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' "$WORK/unpack_install/update_swu/apps/kobra-screen/app.json" | head -n 1)
[ "$PKG_KS_VER" = "$EXP_VER" ] || fail "ERR-07: paket kobra-screen/app.json version $EXP_VER olmalı (mevcut: $PKG_KS_VER)"

PKG_ACE_VER=$(sed -n 's/.*"version"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' "$WORK/unpack_install/update_swu/apps/ace-standalone/app.json" | head -n 1)
[ "$PKG_ACE_VER" = "$EXP_VER" ] || fail "ERR-07: paket ace-standalone/app.json version $EXP_VER olmalı (mevcut: $PKG_ACE_VER)"

PKG_GUARD_VER=$(sed -n 's/.*"version"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' "$WORK/unpack_install/update_swu/apps/05-open-kobra-guard/app.json" | head -n 1)
[ "$PKG_GUARD_VER" = "$EXP_VER" ] || fail "ERR-07: paket 05-open-kobra-guard/app.json version $EXP_VER olmalı (mevcut: $PKG_GUARD_VER)"

# (4) Verify that build.sh strictly enforces version match for all three app.json files
ERR7_VT="$WORK/err07_vt"
rm -rf "$ERR7_VT"
mkdir -p "$ERR7_VT/open-kobra" "$ERR7_VT/fake_ks" "$ERR7_VT/fake_as"
(cd "$PROJECT_ROOT" && tar -cf - --exclude=./dist .) | (cd "$ERR7_VT/open-kobra" && tar -xf -)
for LNK in leviq3-klipper ace-driver; do
    ln -s "$PARENT_ROOT/$LNK" "$ERR7_VT/$LNK"
done
(cd "$PARENT_ROOT/kobra-screen" && tar -cf - --exclude=./tools/lvgl_sim/.cache --exclude=./preview .) | (cd "$ERR7_VT/fake_ks" && tar -xf -)
(cd "$PARENT_ROOT/ace-standalone" && tar -cf - .) | (cd "$ERR7_VT/fake_as" && tar -xf -)
ln -s "$ERR7_VT/fake_ks" "$ERR7_VT/kobra-screen"
ln -s "$ERR7_VT/fake_as" "$ERR7_VT/ace-standalone"

# Test build fails if kobra-screen/app.json is mismatched
sed 's/"version": "[^"]*"/"version": "0.1.0"/' "$ERR7_VT/fake_ks/app.json" > "$ERR7_VT/fake_ks/app.json.tmp"
mv "$ERR7_VT/fake_ks/app.json.tmp" "$ERR7_VT/fake_ks/app.json"
if (cd "$ERR7_VT/open-kobra" && OPEN_KOBRA_DIST_DIR="$ERR7_VT/out" ./build.sh >/dev/null 2>&1); then
    fail "ERR-07: kobra-screen/app.json sürüm uyuşmazlığında build.sh başarısız olmalıydı"
fi

# Restore kobra-screen version and test ace-standalone mismatch
sed "s/\"version\": \"[^\"]*\"/\"version\": \"$EXP_VER\"/" "$ERR7_VT/fake_ks/app.json" > "$ERR7_VT/fake_ks/app.json.tmp"
mv "$ERR7_VT/fake_ks/app.json.tmp" "$ERR7_VT/fake_ks/app.json"
sed 's/"version": "[^"]*"/"version": "0.1"/' "$ERR7_VT/fake_as/app.json" > "$ERR7_VT/fake_as/app.json.tmp"
mv "$ERR7_VT/fake_as/app.json.tmp" "$ERR7_VT/fake_as/app.json"
if (cd "$ERR7_VT/open-kobra" && OPEN_KOBRA_DIST_DIR="$ERR7_VT/out" ./build.sh >/dev/null 2>&1); then
    fail "ERR-07: ace-standalone/app.json sürüm uyuşmazlığında build.sh başarısız olmalıydı"
fi

# Restore ace-standalone version and test 05-open-kobra-guard mismatch
sed "s/\"version\": \"[^\"]*\"/\"version\": \"$EXP_VER\"/" "$ERR7_VT/fake_as/app.json" > "$ERR7_VT/fake_as/app.json.tmp"
mv "$ERR7_VT/fake_as/app.json.tmp" "$ERR7_VT/fake_as/app.json"
sed 's/"version": "[^"]*"/"version": "0.2.1"/' "$ERR7_VT/open-kobra/apps/05-open-kobra-guard/app.json" > "$ERR7_VT/guard.tmp"
mv "$ERR7_VT/guard.tmp" "$ERR7_VT/open-kobra/apps/05-open-kobra-guard/app.json"
if (cd "$ERR7_VT/open-kobra" && OPEN_KOBRA_DIST_DIR="$ERR7_VT/out" ./build.sh >/dev/null 2>&1); then
    fail "ERR-07: 05-open-kobra-guard/app.json sürüm uyuşmazlığında build.sh başarısız olmalıydı"
fi

pass "ERR-07: tüm app.json dosyalarının VERSION ($EXP_VER) ile aynı olduğu ve uyuşmazlıkta build.sh'ın reddettiği doğrulandı"

echo "24. ERR-08: rescue.sh, 05-open-kobra-guard/app.sh ve update.sh içinde {32} regex kalmamalı..."
# (1) grep check across the 3 updated files: grep -n '{32}' MUST return empty (exit code 1)
ERR8_MATCHES=""
if ERR8_MATCHES=$(grep -n '{32}' \
    "$PROJECT_ROOT/rescue/rescue.sh" \
    "$PROJECT_ROOT/apps/05-open-kobra-guard/app.sh" \
    "$PROJECT_ROOT/swu/install/update.sh" 2>/dev/null); then
    fail "ERR-08: dosyalarda {32} regex ifadesi bulundu: $ERR8_MATCHES"
fi
[ -z "$ERR8_MATCHES" ] || fail "ERR-08: {32} regex boş dönmeli"

# (2) Unit-test the BusyBox-compatible awk validation expression
test_md5_regex() {
    TEST_STR="$1"
    printf '%s\n' "$TEST_STR" | awk 'length($0) == 32 && $0 ~ /^[0-9a-fA-F]+$/ { ok=1 } END { exit !ok }'
}

# Valid 32-hex digests (lower, upper, mixed) must pass
test_md5_regex "b29684d20aa7e5d73bdfdab543d72d9f" || fail "ERR-08: geçerli küçük harf 32 hex reddedildi"
test_md5_regex "B29684D20AA7E5D73BDFDAB543D72D9F" || fail "ERR-08: geçerli büyük harf 32 hex reddedildi"
test_md5_regex "B29684d20aa7e5d73bdfdab543d72d9F" || fail "ERR-08: geçerli karışık harf 32 hex reddedildi"

# Invalid digests must be rejected
if test_md5_regex "b29684d20aa7e5d73bdfdab543d72d9"; then
    fail "ERR-08: 31 karakter kabul edilmemeli"
fi
if test_md5_regex "b29684d20aa7e5d73bdfdab543d72d9fa"; then
    fail "ERR-08: 33 karakter kabul edilmemeli"
fi
if test_md5_regex "b29684d20aa7e5d73bdfdab543d72d9g"; then
    fail "ERR-08: hex dışı karakter kabul edilmemeli"
fi
if test_md5_regex "b29684d2 0aa7e5d73bdfdab543d72d9"; then
    fail "ERR-08: boşluk içeren metin kabul edilmemeli"
fi
if test_md5_regex ""; then
    fail "ERR-08: boş metin kabul edilmemeli"
fi

pass "ERR-08: 3 dosyada {32} regex kalmadığı ve BusyBox uyumlu awk MD5 kontrolünün doğruluğu onaylandı"

echo "24b. Paket 5: REV-04 (yeni davranış), REV-26, REV-27, tek Python derleme, rescue -nt/-ot ve guard yorum toleransı..."
# (1) Yeni davranış: Temiz kurulum open_kobra_limits_zz_ekstruzyon_yasak.cfg OLUŞTURMAZ
# ve kobra-screen.config extrusion_lock OLMAZ (boş {} veya extrusion_lock: false).
P5_R="$WORK/p5_rev04_clean"
make_fake_root "$P5_R"
run_swu_on_fake_root "$INSTALL_SWU" "$P5_R" >/dev/null || fail "Yeni davranış: temiz kurulum başarısız"
ZZ_CFG="$P5_R/useremain/home/rinkhals/printer_data/config/open_kobra_limits_zz_ekstruzyon_yasak.cfg"
KS_CFG="$P5_R/useremain/home/rinkhals/apps/kobra-screen.config"
[ ! -e "$ZZ_CFG" ] || fail "Yeni davranış: temiz kurulumda open_kobra_limits_zz_ekstruzyon_yasak.cfg oluşturulmamalı"
[ -f "$KS_CFG" ] || fail "Yeni davranış: kobra-screen.config oluşturulmalı"
python3 - "$KS_CFG" <<'PY'
import json, sys
d = json.load(open(sys.argv[1], encoding="utf-8"))
# extrusion_lock yok veya false olmalı
assert d.get("extrusion_lock") is not True, d
PY

# (2) Eski şablon dosyası (open-kobra varsayilan guvenlik kilidi yorumu + min_extrude_temp: 320)
# yükseltmede silinmeli.
P5_UPG_OLD="$WORK/p5_upg_old_template"
make_fake_root "$P5_UPG_OLD"
# Eski şablon dosyasını oluştur (install.sh'n eski mantığıyla üretilmiş gibi)
printf '# open-kobra varsayilan guvenlik kilidi (hotend sogutma fani yokken nozuldan ekstruzyon yasak)\n[extruder]\nmin_extrude_temp: 320\n' > "$P5_UPG_OLD/useremain/home/rinkhals/printer_data/config/open_kobra_limits_zz_ekstruzyon_yasak.cfg"
# kobra-screen.config'te extrusion_lock yok
printf '{"language": "en"}\n' > "$P5_UPG_OLD/useremain/home/rinkhals/apps/kobra-screen.config"
run_swu_on_fake_root "$INSTALL_SWU" "$P5_UPG_OLD" >/dev/null || fail "Yeni davranış: eski şablon dosyası olan yükseltme başarısız"
# Eski şablon dosyası silinmeli
[ ! -e "$P5_UPG_OLD/useremain/home/rinkhals/printer_data/config/open_kobra_limits_zz_ekstruzyon_yasak.cfg" ] || fail "Yeni davranış: eski şablon _zz_ dosyası yükseltmede silinmeli"
# Log'da silme mesajı olmalı (test için sadece dosya yokluğunu kontrol ediyoruz)
# kobra-screen.config extrusion_lock eklenmemeli
python3 - "$P5_UPG_OLD/useremain/home/rinkhals/apps/kobra-screen.config" <<'PY'
import json, sys
d = json.load(open(sys.argv[1], encoding="utf-8"))
assert d.get("extrusion_lock") is not True, d
assert d.get("language") == "en", d
PY

# (2b) Elle konmuş geçici kilit ("open-kobra GECICI GUVENLIK" yorumu, yazıcıdaki gerçek dosya) silinmeli;
# aynı yorumla ama değeri değiştirilmiş dosya korunmalı
P5_GEC="$WORK/p5_gecici"
make_fake_root "$P5_GEC"
ZZ_GEC="$P5_GEC/useremain/home/rinkhals/printer_data/config/open_kobra_limits_zz_ekstruzyon_yasak.cfg"
printf '# open-kobra GECICI GUVENLIK: hotend sogutma fani takili degil -> nozuldan ekstruzyon yasak (2026-11-18).\n# Fan takilinca bu dosyayi silin ve FIRMWARE_RESTART yapin.\n[extruder]\nmin_extrude_temp: 320\n' > "$ZZ_GEC"
run_swu_on_fake_root "$INSTALL_SWU" "$P5_GEC" >/dev/null || fail "GECICI kilit dosyası olan yükseltme başarısız"
[ ! -e "$ZZ_GEC" ] || fail "GECICI kilit dosyası yükseltmede silinmeli"
P5_GEC2="$WORK/p5_gecici_degisik"
make_fake_root "$P5_GEC2"
ZZ_GEC2="$P5_GEC2/useremain/home/rinkhals/printer_data/config/open_kobra_limits_zz_ekstruzyon_yasak.cfg"
printf '# open-kobra varsayilan guvenlik kilidi\n[extruder]\nmin_extrude_temp: 250\n' > "$ZZ_GEC2"
run_swu_on_fake_root "$INSTALL_SWU" "$P5_GEC2" >/dev/null || fail "Değiştirilmiş şablon dosyası olan yükseltme başarısız"
has_lit "$ZZ_GEC2" "min_extrude_temp: 250" || fail "Değeri değiştirilmiş şablon dosyası korunmalı"

# (3) Kullanıcı düzenlemesi olan _zz_ dosyası (şablon dışı) korunmalı
P5_KEEP="$WORK/p5_keep_user"
make_fake_root "$P5_KEEP"
# Kullanıcının kendi min_extrude_temp ve yorumu
printf '# kullanıcı kendi ayarı\n[extruder]\nmin_extrude_temp: 175\n' > "$P5_KEEP/useremain/home/rinkhals/printer_data/config/open_kobra_limits_zz_ekstruzyon_yasak.cfg"
# extrusion_lock=false olan kobra-screen.config
printf '{"extrusion_lock": false, "language": "en"}\n' > "$P5_KEEP/useremain/home/rinkhals/apps/kobra-screen.config"
run_swu_on_fake_root "$INSTALL_SWU" "$P5_KEEP" >/dev/null || fail "Yeni davranış: kullanıcı düzenlemesi koruma kurulumu başarısız"
# _zz_ dosyası korunmalı
has_lit "$P5_KEEP/useremain/home/rinkhals/printer_data/config/open_kobra_limits_zz_ekstruzyon_yasak.cfg" "min_extrude_temp: 175" || fail "Yeni davranış: kullanıcı _zz_ dosyası ezilmemeli"
# kobra-screen.config extrusion_lock=false korunmalı
python3 - "$P5_KEEP/useremain/home/rinkhals/apps/kobra-screen.config" <<'PY'
import json, sys
d = json.load(open(sys.argv[1], encoding="utf-8"))
assert d.get("extrusion_lock") is False, d
assert d.get("language") == "en", d
PY

# (4) REV-27: Uninstall must preserve kobra-screen.config (and ace-standalone.config), and clean _zz_ file.
run_swu_on_fake_root "$UNINSTALL_SWU" "$P5_KEEP" >/dev/null || fail "REV-27: kaldırma başarısız"
[ -f "$P5_KEEP/useremain/home/rinkhals/apps/kobra-screen.config" ] || fail "REV-27: kaldırma kobra-screen.config dosyasını silmemeliydi"
python3 - "$P5_KEEP/useremain/home/rinkhals/apps/kobra-screen.config" <<'PY'
import json, sys
d = json.load(open(sys.argv[1], encoding="utf-8"))
assert d.get("extrusion_lock") is False and d.get("language") == "en", d
PY
# Temiz kurulum rootunda _zz_ dosyası zaten yok, uninstall da temiz
run_swu_on_fake_root "$UNINSTALL_SWU" "$P5_R" >/dev/null || fail "Yeni davranış: temiz kaldırma başarısız"
[ ! -e "$ZZ_CFG" ] || fail "Yeni davranış: kaldırma sonrası open_kobra_limits_zz_ekstruzyon_yasak.cfg temizlenmeliydi"

# (3) REV-27 & REV-30: No -nt/-ot in rescue.sh, no find -maxdepth/-path in update.sh/uninstall/update.sh
if grep -nE '\[.*-(nt|ot)[[:space:]]' "$PROJECT_ROOT/rescue/rescue.sh"; then
    fail "REV-27: rescue.sh içinde POSIX dışı -nt/-ot bulundu"
fi
if grep -nE 'find[[:space:]].*-(maxdepth|path)' "$PROJECT_ROOT/swu/install/update.sh" "$PROJECT_ROOT/swu/uninstall/update.sh"; then
    fail "REV-30: update.sh içinde BusyBox dışı find -maxdepth/-path bulundu"
fi

# (4) REV-27: guard/app.sh tolerates user comments (# {% if ..., gcode: # note) in open_kobra_homing.cfg
P5_GRD="$WORK/p5_guard_cmt"
make_fake_root "$P5_GRD"
run_swu_on_fake_root "$INSTALL_SWU" "$P5_GRD" >/dev/null || fail "REV-27 guard: kurulum başarısız"
HOMING_LIVE="$P5_GRD/useremain/home/rinkhals/printer_data/config/open_kobra_homing.cfg"
printf '\n%s\n' '# user comment with unclosed {% if foo' >> "$HOMING_LIVE"
awk '/^[[:space:]]*gcode:[[:space:]]*$/ { print "gcode: # user note"; next } { print }' "$HOMING_LIVE" > "$HOMING_LIVE.tmp" && mv "$HOMING_LIVE.tmp" "$HOMING_LIVE"
cp -p "$HOMING_LIVE" "$WORK/p5_homing_expected"
OPEN_KOBRA_ROOT="$P5_GRD" "$P5_GRD/useremain/home/rinkhals/apps/05-open-kobra-guard/app.sh" start || fail "REV-27 guard start başarısız"
cmp -s "$HOMING_LIVE" "$WORK/p5_homing_expected" || fail "REV-27: guard yorumlu open_kobra_homing.cfg dosyasını bozuk sanıp ezdi"
has_lit "$P5_GRD/useremain/home/rinkhals/printer_data/config/printer.klipper.cfg" "[include open_kobra_homing.cfg]" || fail "REV-27: guard homing include satırını kapattı"

# (5) REV-27: Upgrade rollback restores stock/$FW_VER, targets.list, and kobra-screen.config;
# and update.sh refuses hook when existing start.sh.orig is corrupt & live start.sh is bad.
P5_UPG="$WORK/p5_upg_rb"
rt_make_root "$P5_UPG" 0 2.4.6.7 "$PROJECT_ROOT/rescue/manifests/K3_2.4.6.7.start.sh"
printf '{"language": "tr"}\n' > "$P5_UPG/useremain/home/rinkhals/apps/kobra-screen.config"
PATH="$RES_BIN:$PATH" run_swu_on_fake_root "$INSTALL_SWU" "$P5_UPG" >/dev/null || fail "REV-27: ilk kurulum başarısız"
cp -p "$P5_UPG/useremain/bak/open-kobra-targets.list" "$WORK/p5_targets_before"
cp -p "$P5_UPG/useremain/open-kobra/rescue/stock/2.4.6.7/gkapi" "$WORK/p5_gkapi_before"
# Trigger rollback at version_marker on upgrade when binary check fails (modifies rescue/stock + binary_repair.disabled + targets)
printf 'CORRUPT_NOW\n' > "$P5_UPG/userdata/app/gk/gkapi"
if OPEN_KOBRA_FAIL_AT=version_marker PATH="$RES_BIN:$PATH" run_swu_on_fake_root "$INSTALL_SWU" "$P5_UPG" >/dev/null 2>&1; then
    fail "REV-27: version_marker hatası başarısız olmalıydı"
fi
[ -f "$P5_UPG/useremain/open-kobra/rescue/stock/2.4.6.7/.verified" ] || fail "REV-27: yükseltme rollback stock/2.4.6.7/.verified geri yüklemedi"
cmp -s "$P5_UPG/useremain/open-kobra/rescue/stock/2.4.6.7/gkapi" "$WORK/p5_gkapi_before" || fail "REV-27: yükseltme rollback stock/2.4.6.7/gkapi geri yüklemedi"
[ ! -e "$P5_UPG/useremain/open-kobra/rescue/binary_repair.disabled" ] || fail "REV-27: yükseltme rollback binary_repair.disabled temizlemedi"
cmp -s "$P5_UPG/useremain/bak/open-kobra-targets.list" "$WORK/p5_targets_before" || fail "REV-27: yükseltme rollback open-kobra-targets.list geri yüklemedi"

# Corrupt start.sh.orig with matching .fw + unhooked truncated start.sh -> update.sh:1506 must NOT add hook!
P5_ORIG="$WORK/p5_bad_orig_1506"
rt_make_root "$P5_ORIG" 0 2.4.6.7 "$PROJECT_ROOT/rescue/manifests/K3_2.4.6.7.start.sh"
mkdir -p "$P5_ORIG/useremain/open-kobra/rescue"
printf 'echo CORRUPT_ORIG\n' > "$P5_ORIG/useremain/open-kobra/rescue/start.sh.orig"
printf '2.4.6.7\n' > "$P5_ORIG/useremain/open-kobra/rescue/start.sh.orig.fw"
head -n 8 "$PROJECT_ROOT/rescue/manifests/K3_2.4.6.7.start.sh" > "$P5_ORIG/userdata/app/gk/start.sh"
cp -p "$P5_ORIG/userdata/app/gk/start.sh" "$WORK/p5_orig_start_saved"
PATH="$RES_BIN:$PATH" run_swu_on_fake_root "$INSTALL_SWU" "$P5_ORIG" >/dev/null || fail "REV-27: bad_orig kurulumu başarısız olmamalı"
cmp -s "$P5_ORIG/userdata/app/gk/start.sh" "$WORK/p5_orig_start_saved" || fail "REV-27: bozuk start.sh.orig + yarım start.sh varken kanca EKLENMEMELİYDİ"

# (6) Single Python compilation process during install (18 separate spawns avoided)
P5_ACE="$WORK/p5_ace_fake"
mkdir -p "$P5_ACE/klippy/extras/ace"
printf '# __init__\n' > "$P5_ACE/klippy/extras/ace/__init__.py"
for MOD_I in 1 2 3 4 5; do
    printf 'X = %d\n' "$MOD_I" > "$P5_ACE/klippy/extras/ace/mod_${MOD_I}.py"
done
printf '# temp\n' > "$P5_ACE/klippy/extras/temperature_ace.py"
printf '0.3.0\n' > "$P5_ACE/VERSION"
OPEN_KOBRA_ACE_DRIVER_SRC="$P5_ACE" OPEN_KOBRA_DIST_DIR="$WORK/p5_ace_dist" "$PROJECT_ROOT/build.sh" >/dev/null 2>&1 || fail "Tek Python testi için build başarısız"
P5_PY_SWU="$WORK/p5_ace_dist/install/aGVscF9zb3Nf/update.swu"
P5_PY_BIN="$WORK/p5_py_bin"
P5_PY_LOG="$WORK/p5_py_calls.log"
mkdir -p "$P5_PY_BIN"
: > "$P5_PY_LOG"
REAL_PY3=$(command -v python3)
cat > "$P5_PY_BIN/python3" <<EOF
#!/bin/sh
printf 'call:%s\n' "\$*" >> "$P5_PY_LOG"
exec "$REAL_PY3" "\$@"
EOF
chmod +x "$P5_PY_BIN/python3"
P5_PY_R="$WORK/p5_py_root"
make_fake_root "$P5_PY_R"
PATH="$P5_PY_BIN:$PATH" run_swu_on_fake_root "$P5_PY_SWU" "$P5_PY_R" >/dev/null || fail "Tek Python testi kurulumu başarısız"
PY_COMPILE_CALLS=$(awk -v p="$P5_PY_R/useremain/update_swu/leviq3/leviq3.py" 'index($0, p) > 0 { c++ } END { print c+0 }' "$P5_PY_LOG")
[ "$PY_COMPILE_CALLS" -eq 1 ] || fail "update.sh leviq3 + ace-driver derleme denetimini tek Python sürecinde yapmalıydı (çağrı: $PY_COMPILE_CALLS)"

# (7) REV-26: kobra-screen/app.sh stop/supervisor race and touch_swap_axes default override
KS_APP_SH="$PARENT_ROOT/kobra-screen/app.sh"
P5_KS="$WORK/p5_ks_test"
mkdir -p "$P5_KS/rinkhals/opt/rinkhals/ui" "$P5_KS/home/apps/kobra-screen" "$P5_KS/proc" "$P5_KS/logs" "$P5_KS/gk"
K3_FLAG="$P5_KS/k3_started.flag"
K3_BIN="$P5_KS/gk/K3SysUi"
printf '#!/bin/sh\n: > "%s"\n' "$K3_FLAG" > "$K3_BIN"
chmod +x "$K3_BIN"
cat > "$P5_KS/rinkhals/tools.sh" <<'EOF'
APP_STATUS_STARTED='started'
APP_STATUS_STOPPED='stopped'
log() { :; }
report_status() { echo "Status: $1,$2,$3"; }
get_app_property() {
    if [ "$2" = "touch_swap_axes" ]; then
        echo "false"
    else
        echo ""
    fi
}
EOF
KS_ENV_OUT="$P5_KS/ks_env.out"
KS_RUN_COUNT="$P5_KS/ks_run.count"
KS_FAKE_PY="$P5_KS/fake_py.sh"
cat > "$KS_FAKE_PY" <<EOF
#!/bin/sh
echo "run" >> "$KS_RUN_COUNT"
printf 'SWAP=%s\n' "\${KOBRA_TOUCH_SWAP_AXES:-UNSET}" > "$KS_ENV_OUT"
if [ "\${KS_CRASH_ONCE:-0}" = "1" ] && [ "\$(wc -l < "$KS_RUN_COUNT" | tr -d ' ')" -eq 1 ]; then
    exit 1
fi
trap 'exit 143' TERM
while :; do sleep 0.1; done
EOF
chmod +x "$KS_FAKE_PY"

ks_run_sh() {
    RINKHALS_ROOT="$P5_KS/rinkhals" \
    RINKHALS_HOME="$P5_KS/home" \
    RINKHALS_LOGS="$P5_KS/logs" \
    TEMPORARY_APP_PATH="$P5_KS/tmp_apps" \
    USER_APP_PATH="$P5_KS/home/apps" \
    KOBRA_PID_FILE="$P5_KS/ks.pid" \
    KOBRA_HEARTBEAT_FILE="$P5_KS/ks.hb" \
    KOBRA_STOP_MARKER="$P5_KS/ks.stopping" \
    KOBRA_TRIAL_MARKER="$P5_KS/ks.trial" \
    KOBRA_SUPERVISOR_PID_FILE="$P5_KS/ks.sup.pid" \
    KOBRA_PROC_ROOT="$P5_KS/proc" \
    KOBRA_SYS_NET="$P5_KS/sys_net" \
    KOBRA_STOCK_GK_DIR="$P5_KS/gk" \
    KOBRA_PYTHON_BIN="$KS_FAKE_PY" \
    KOBRA_MAX_CRASHES="3" \
    sh "$KS_APP_SH" "$@"
}

# 7a) app.json default touch_swap_axes="false" without .config entry must NOT export KOBRA_TOUCH_SWAP_AXES
ks_run_sh start || fail "REV-26: kobra-screen app.sh start başarısız"
sleep 0.4
has_line "$KS_ENV_OUT" "SWAP=UNSET" || fail "REV-26: varsayılan touch_swap_axes='false' KOBRA_TOUCH_SWAP_AXES dışa aktarmamalıydı ($(cat "$KS_ENV_OUT"))"

# 7b) app.sh stop when child exits non-zero (143 on TERM) must NOT start K3SysUi
ks_run_sh stop || fail "REV-26: kobra-screen app.sh stop başarısız"
sleep 0.3
[ ! -e "$K3_FLAG" ] || fail "REV-26: app.sh stop sırasında K3SysUi başlatılmamalıydı"

# 7c) app.sh start while supervisor is in 1s restart sleep window must stop old supervisor cleanly
: > "$KS_RUN_COUNT"
KS_CRASH_ONCE=1 ks_run_sh start || fail "REV-26: crash-once start başarısız"
sleep 0.3
# Now supervisor #1 is sleeping 1s before relaunch; call start again!
KS_CRASH_ONCE=0 ks_run_sh start || fail "REV-26: ikinci start başarısız"
sleep 1.4
SUP_ALIVE=0
if [ -f "$P5_KS/ks.sup.pid" ]; then
    SP_ID=$(tr -d '[:space:]' < "$P5_KS/ks.sup.pid")
    kill -0 "$SP_ID" 2>/dev/null && SUP_ALIVE=1
fi
[ "$SUP_ALIVE" -eq 1 ] || fail "REV-26: yeni supervisor ayakta olmalı"
LIVE_PY_CNT=$(wc -l < "$KS_RUN_COUNT" | tr -d ' ')
[ "$LIVE_PY_CNT" -eq 2 ] || fail "REV-26: eski supervisor sleep penceresinde durdurulmalıydı (beklenen 2 çalıştırma, gerçek: $LIVE_PY_CNT)"
ks_run_sh stop || fail "REV-26: temizlik stop başarısız"

# 7d) Explicit .config touch_swap_axes="false" IS exported
printf '{"touch_swap_axes": "false"}\n' > "$P5_KS/home/apps/kobra-screen.config"
ks_run_sh start || fail "REV-26: explicit config start başarısız"
sleep 0.4
has_line "$KS_ENV_OUT" "SWAP=false" || fail "REV-26: açık kobra-screen.config touch_swap_axes='false' dışa aktarılmalıydı"
ks_run_sh stop || fail "REV-26: final stop başarısız"

pass "Paket 5 (REV-04, REV-26, REV-27, tek Python, POSIX rescue/guard) testleri geçti"

echo "25. numpy (isteğe bağlı) paketleme, kurulum ve kaldırma testleri..."
# 25a. Build includes numpy wheel and MANIFEST.md5 entry
[ -f "$WORK/unpack_install/update_swu/python/numpy-1.24.4-cp311-cp311-linux_armv7l.whl" ] || fail "numpy wheel pakette yok"
has_lit "$WORK/unpack_install/update_swu/MANIFEST.md5" "./python/numpy-1.24.4-cp311-cp311-linux_armv7l.whl" || fail "MANIFEST.md5 numpy wheel'i kapsamıyor"

# 25b. Build without numpy (OPEN_KOBRA_NUMPY_WHEEL=/yok) succeeds and summary says "atlandı"
NO_NUMPY_DIST="$WORK/dist_no_numpy"
OPEN_KOBRA_NUMPY_WHEEL=/yok OPEN_KOBRA_DIST_DIR="$NO_NUMPY_DIST" "$PROJECT_ROOT/build.sh" > "$WORK/build_no_numpy.log" 2>&1 || fail "numpy yokken derleme başarısız"
has_lit "$WORK/build_no_numpy.log" "numpy" && has_lit "$WORK/build_no_numpy.log" "atlandı" || fail "Derleme özeti 'numpy' ve 'atlandı' içermiyor: $(cat "$WORK/build_no_numpy.log")"
# Check the package doesn't have numpy
rm -rf "$WORK/unpack_no_numpy"
extract_swu "$NO_NUMPY_DIST/install/aGVscF9zb3Nf/update.swu" "$WORK/unpack_no_numpy"
[ ! -e "$WORK/unpack_no_numpy/update_swu/python/numpy-1.24.4-cp311-cp311-linux_armv7l.whl" ] || fail "numpy atlandığında pakette numpy wheel olmamalı"

# 25c. Install creates numpy files and marker in fake vanilla-klipper site-packages
NP_TEST="$WORK/numpy_test_root"
make_fake_root "$NP_TEST"
# Create the site-packages directory that the installer expects
mkdir -p "$NP_TEST/useremain/home/rinkhals/apps/vanilla-klipper/lib/python3.11/site-packages"
run_swu_on_fake_root "$INSTALL_SWU" "$NP_TEST" >/dev/null || fail "numpy test kurulumu başarısız"
NP_SITE="$NP_TEST/useremain/home/rinkhals/apps/vanilla-klipper/lib/python3.11/site-packages"
[ -f "$NP_SITE/numpy/__init__.py" ] || fail "numpy/__init__.py oluşturulmadı"
[ -f "$NP_SITE/numpy-1.24.4.dist-info/METADATA" ] || fail "numpy-1.24.4.dist-info/METADATA oluşturulmadı"
[ -f "$NP_SITE/numpy/.open-kobra-installed" ] || fail "numpy/.open-kobra-installed işaret dosyası oluşturulmadı"

# 25d. Second install says "zaten kurulu" and leaves files intact
run_swu_on_fake_root "$INSTALL_SWU" "$NP_TEST" >/dev/null || fail "numpy ikinci kurulum başarısız"
[ -f "$NP_SITE/numpy/__init__.py" ] || fail "İkinci kurulum numpy/__init__.py'yi silmedi"
[ -f "$NP_SITE/numpy-1.24.4.dist-info/METADATA" ] || fail "İkinci kurulum numpy-1.24.4.dist-info'yi silmedi"

# 25e. Install succeeds with warning when site-packages dir is missing
NP_NOSITE="$WORK/numpy_nosite_root"
make_fake_root "$NP_NOSITE"
rm -rf "$NP_NOSITE/useremain/home/rinkhals/apps/vanilla-klipper/lib"
run_swu_on_fake_root "$INSTALL_SWU" "$NP_NOSITE" >/dev/null || fail "site-packages yokken kurulum başarısız olmamalı (sadece uyarı)"
has_lit "$NP_NOSITE/useremain/rinkhals/open-kobra-install.log" "numpy hedef dizini yok" || fail "site-packages yokken uyarı loglanmalı"

# 25f. Uninstall removes numpy when marker exists, leaves user-installed numpy alone
run_swu_on_fake_root "$UNINSTALL_SWU" "$NP_TEST" >/dev/null || fail "numpy işaretli kaldırma başarısız"
[ ! -e "$NP_SITE/numpy" ] || fail "Kaldırma numpy/ dizinini silmedi"
[ ! -e "$NP_SITE/numpy-1.24.4.dist-info" ] || fail "Kaldırma numpy-1.24.4.dist-info'yi silmedi"

# User-installed numpy (no marker) should not be touched
NP_USER="$WORK/numpy_user_root"
make_fake_root "$NP_USER"
mkdir -p "$NP_USER/useremain/home/rinkhals/apps/vanilla-klipper/lib/python3.11/site-packages"
run_swu_on_fake_root "$INSTALL_SWU" "$NP_USER" >/dev/null || fail "kullanıcı numpy testi kurulumu başarısız"
USER_NP_SITE="$NP_USER/useremain/home/rinkhals/apps/vanilla-klipper/lib/python3.11/site-packages"
# Remove marker to simulate user-installed numpy
rm -f "$USER_NP_SITE/numpy/.open-kobra-installed"
run_swu_on_fake_root "$UNINSTALL_SWU" "$NP_USER" >/dev/null || fail "kullanıcı numpy'suz kaldırma başarısız"
[ -f "$USER_NP_SITE/numpy/__init__.py" ] || fail "Kullanıcının numpy'su işaretsiz kaldırılmamalıydı"

pass "numpy paketleme, kurulum ve kaldırma testleri geçti"

echo "25b. T3 makro doğrulama (PAUSE/RESUME/FLUSH_POOP/fan, renk değişimi purge/chunk, G9111/UNDERLINE)..."
python3 - "$PROJECT_ROOT/config/open_kobra_homing.cfg" "$PARENT_ROOT" <<'PY'
import ast
import configparser
import os
import re
import shlex
import sys

cfg_path = sys.argv[1]
repo_root = sys.argv[2]
raw_text = open(cfg_path, encoding="utf-8").read()
assert "{#" not in raw_text and "#}" not in raw_text, "Klipper cfg icinde {# #} yorum yasak!"

cp = configparser.RawConfigParser(strict=False)
cp.read(cfg_path, encoding="utf-8")

# Klipper rejects duplicate section names when loading printer configuration.
section_names = re.findall(r"^\[([^]]+)\]\s*$", raw_text, re.MULTILINE)
duplicates = sorted({name for name in section_names if section_names.count(name) > 1})
assert not duplicates, f"Yinelenen Klipper bolumu: {duplicates}"

# Tool detection and selection must be separate macro invocations. Klipper
# renders each macro template before executing its G-code commands, so a
# variable set by ACE_DETECT_INITIAL_TOOL is visible in the selector's render.
detect_body = cp.get("gcode_macro _OK_START_DETECT_TOOL", "gcode")
assert detect_body.index("ACE_DETECT_INITIAL_TOOL") < detect_body.index("_OK_START_SELECT_TOOL"), detect_body
assert "_OK_START_SELECT_TOOL" not in detect_body[:detect_body.index("ACE_DETECT_INITIAL_TOOL")], detect_body

# Verify every macro variable is a valid Python literal, and no { ... } expr contains nested '{'
for sec in cp.sections():
    if sec.startswith("gcode_macro "):
        for opt, val in cp.items(sec):
            if opt.startswith("variable_"):
                ast.literal_eval(val)
        body = cp.get(sec, "gcode")
        for tok in re.findall(r"\{%[\s\S]*?%\}|\{[\s\S]*?\}", body):
            if not tok.startswith("{%"):
                assert "{" not in tok[1:-1], f"Ic ice '{{' Klipper Jinja ifadesinde yasak ({sec}): {tok}"

class _Undef:
    pass

_UNDEF = _Undef()

class _Obj(dict):
    def __getattr__(self, k):
        if k in self:
            return self[k]
        return _UNDEF

def _split_top(s, sep):
    parts, cur, depth, q = [], [], 0, None
    i = 0
    while i < len(s):
        ch = s[i]
        if q:
            cur.append(ch)
            if ch == "\\" and i + 1 < len(s):
                cur.append(s[i + 1]); i += 2; continue
            if ch == q:
                q = None
        else:
            if ch in ("'", '"'): q = ch
            elif ch in "([{": depth += 1
            elif ch in ")]}": depth -= 1
            elif ch == sep and depth == 0:
                parts.append("".join(cur).strip()); cur = []; i += 1; continue
            cur.append(ch)
        i += 1
    parts.append("".join(cur).strip())
    return parts

def _split_kw(s, kw):
    parts, cur, depth, q = [], [], 0, None
    i = 0
    n = len(kw)
    while i < len(s):
        ch = s[i]
        if q:
            cur.append(ch)
            if ch == "\\" and i + 1 < len(s):
                cur.append(s[i + 1]); i += 2; continue
            if ch == q:
                q = None
        else:
            if ch in ("'", '"'): q = ch
            elif ch in "([{": depth += 1
            elif ch in ")]}": depth -= 1
            elif depth == 0 and s[i:i + n] == kw and (i == 0 or s[i - 1].isspace() or s[i - 1] in ")]}") and (i + n == len(s) or s[i + n].isspace() or s[i + n] in "([{"):
                parts.append("".join(cur).strip()); cur = []; i += n; continue
            cur.append(ch)
        i += 1
    parts.append("".join(cur).strip())
    return parts

def _lookup_path(expr, env):
    # Resolve dotted/indexed path for "X is defined"
    expr = expr.strip()
    m = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)(.*)$", expr)
    if not m or m.group(1) not in env:
        return False
    cur = env[m.group(1)]
    rest = m.group(2)
    while rest:
        if rest.startswith("."):
            m2 = re.match(r"^\.([A-Za-z_][A-Za-z0-9_]*)(.*)$", rest)
            if not m2:
                return False
            k, rest = m2.group(1), m2.group(2)
            if isinstance(cur, dict) and k in cur:
                cur = cur[k]
            else:
                return False
        elif rest.startswith("["):
            end = rest.index("]")
            key = eval(rest[1:end], {"__builtins__": {}}, env)
            rest = rest[end + 1:]
            if isinstance(cur, dict) and key in cur:
                cur = cur[key]
            else:
                return False
        else:
            return False
    return cur is not _UNDEF

def _eval_expr(expr, env):
    expr = expr.strip()
    # Handle Python/Jinja inline conditional: A if COND else B
    if_parts = _split_kw(expr, "if")
    if len(if_parts) == 2:
        else_parts = _split_kw(if_parts[1], "else")
        if len(else_parts) == 2:
            return _eval_expr(if_parts[0], env) if _eval_expr(else_parts[0], env) else _eval_expr(else_parts[1], env)

    or_parts = _split_kw(expr, "or")
    if len(or_parts) > 1:
        for p in or_parts:
            r = _eval_expr(p, env)
            if r:
                return r
        return False

    and_parts = _split_kw(expr, "and")
    if len(and_parts) > 1:
        r = True
        for p in and_parts:
            r = _eval_expr(p, env)
            if not r:
                return False
        return r

    # Handle comparison operators (lower precedence than Jinja '|' filters)
    def _split_cmp(s):
        depth, q = 0, None
        i = 0
        while i < len(s):
            ch = s[i]
            if q:
                if ch == "\\" and i + 1 < len(s):
                    i += 2; continue
                if ch == q:
                    q = None
            else:
                if ch in ("'", '"'): q = ch
                elif ch in "([{": depth += 1
                elif ch in ")]}": depth -= 1
                elif depth == 0:
                    for op in ("==", "!=", "<=", ">=", "<", ">"):
                        if s[i:i + len(op)] == op:
                            return s[:i].strip(), op, s[i + len(op):].strip()
            i += 1
        return None

    cmp_split = _split_cmp(expr)
    if cmp_split is not None:
        lhs_s, op, rhs_s = cmp_split
        lv, rv = _eval_expr(lhs_s, env), _eval_expr(rhs_s, env)
        if op == "==": return lv == rv
        if op == "!=": return lv != rv
        if op == "<=": return lv <= rv
        if op == ">=": return lv >= rv
        if op == "<": return lv < rv
        if op == ">": return lv > rv

    # Handle membership operators ('not in', 'in') below '|' filter precedence
    not_in_parts = _split_kw(expr, "not in")
    if len(not_in_parts) == 2:
        return _eval_expr(not_in_parts[0], env) not in _eval_expr(not_in_parts[1], env)
    in_parts = _split_kw(expr, "in")
    if len(in_parts) == 2:
        return _eval_expr(in_parts[0], env) in _eval_expr(in_parts[1], env)

    # Handle top-level binary '+' and '-' (lower precedence than Jinja '|' filters)
    def _split_addsub(s):
        terms, ops = [], []
        cur, depth, q = [], 0, None
        i = 0
        while i < len(s):
            ch = s[i]
            if q:
                cur.append(ch)
                if ch == "\\" and i + 1 < len(s):
                    cur.append(s[i + 1]); i += 2; continue
                if ch == q:
                    q = None
            else:
                if ch in ("'", '"'):
                    q = ch
                    cur.append(ch)
                elif ch in "([{":
                    depth += 1
                    cur.append(ch)
                elif ch in ")]}":
                    depth -= 1
                    cur.append(ch)
                elif depth == 0 and ch in "+-":
                    prev_s = "".join(cur).rstrip()
                    is_bin = bool(prev_s) and (prev_s[-1] not in "([,=<>!+-*/%|") and not re.search(r"(?:^|\W)(?:and|or|not|in|if|else)$", prev_s)
                    if is_bin:
                        terms.append(prev_s)
                        ops.append(ch)
                        cur = []
                        i += 1
                        continue
                    cur.append(ch)
                else:
                    cur.append(ch)
            i += 1
        if ops:
            terms.append("".join(cur).strip())
            return terms, ops
        return None

    addsub = _split_addsub(expr)
    if addsub is not None:
        terms, ops = addsub
        acc = _eval_expr(terms[0], env)
        for op, term in zip(ops, terms[1:]):
            rv = _eval_expr(term, env)
            acc = (acc + rv) if op == "+" else (acc - rv)
        return acc

    # Handle "X is defined"
    def _rep_def(m):
        return repr(_lookup_path(m.group(1), env))
    expr_d = re.sub(r"([A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*|\[[^\]]+\])*)\s+is\s+defined\b", _rep_def, expr)
    if expr_d != expr:
        expr = expr_d

    # Resolve top-level Jinja pipe filters
    segs = _split_top(expr, "|")
    if len(segs) > 1:
        base_s = segs[0].strip()
        # Allow missing dict/attr lookup when followed by |default(...)
        try:
            val = _eval_expr(base_s, env)
        except (KeyError, AttributeError):
            val = _UNDEF
        for flt in segs[1:]:
            m = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)(?:\((.*)\))?$", flt)
            assert m, f"Unsupported filter: {flt}"
            fn, fa = m.group(1), m.group(2)
            args = [_eval_expr(a, env) for a in _split_top(fa, ",")] if fa else []
            if fn == "default":
                if val is _UNDEF or val is None:
                    val = args[0]
            elif fn == "float":
                val = float(val)
            elif fn == "int":
                try:
                    val = int(val)
                except (ValueError, TypeError):
                    val = args[0] if args else 0
            elif fn == "round":
                val = round(float(val), int(args[0])) if args else float(round(float(val)))
            elif fn == "string":
                val = str(val)
            elif fn == "lower":
                val = str(val).lower()
            elif fn == "trim":
                val = str(val).strip()
            elif fn == "abs":
                val = abs(val)
            elif fn == "min":
                val = min(val)
            elif fn == "max":
                val = max(val)
            elif fn == "length":
                val = len(val)
            elif fn == "replace":
                if len(args) == 3:
                    val = str(val).replace(args[0], args[1], int(args[2]))
                else:
                    val = str(val).replace(args[0], args[1])
            else:
                raise AssertionError(f"Unknown filter: {fn}")
        return val

    # Resolve innermost (...) or [...] containing '|' or 'is defined'
    base = expr
    while True:
        replaced = False
        stack = []
        q = None
        i = 0
        while i < len(base):
            ch = base[i]
            if q:
                if ch == "\\" and i + 1 < len(base):
                    i += 2; continue
                if ch == q:
                    q = None
            else:
                if ch in ("'", '"'):
                    q = ch
                elif ch in "([":
                    stack.append((ch, i))
                elif ch in ")]" and stack:
                    open_ch, st = stack.pop()
                    inner = base[st + 1:i]
                    needs = ("|" in inner) or ("is defined" in inner)
                    if needs:
                        if open_ch == "[":
                            items = [_eval_expr(x, env) for x in _split_top(inner, ",")]
                            rep = repr(items)
                        else:
                            parts = _split_top(inner, ",")
                            if len(parts) == 1:
                                rep = repr(_eval_expr(inner, env))
                            else:
                                rep = "(" + ", ".join(repr(_eval_expr(x, env)) for x in parts) + ")"
                        base = base[:st] + rep + base[i + 1:]
                        replaced = True
                        break
            i += 1
        if not replaced:
            break

    return eval(
        base,
        {
            "__builtins__": {
                "min": min, "max": max, "abs": abs, "float": float, "int": int,
                "str": str, "len": len, "round": round, "range": range,
                "True": True, "False": False, "None": None,
            }
        },
        env,
    )

class MacroError(Exception):
    """What action_raise_error() raises inside Klipper (a G-code error that stops the macro)."""

def _raise_macro_error(msg):
    raise MacroError(str(msg))

def render_macro(name, printer_state, params=None):
    sec = f"gcode_macro {name}"
    script = cp.get(sec, "gcode")
    env = {}
    for opt, val in cp.items(sec):
        if opt.startswith("variable_"):
            env[opt[len("variable_"):]] = ast.literal_eval(val)
    if sec in printer_state and isinstance(printer_state[sec], dict):
        env.update(printer_state[sec])
    env["params"] = _Obj(params or {})
    env["rawparams"] = " ".join(f"{k}={v}" for k, v in (params or {}).items())
    env["printer"] = printer_state
    infos = []
    env["action_respond_info"] = lambda msg: (infos.append(str(msg)), "")[1]
    env["action_raise_error"] = _raise_macro_error

    tokens = re.split(r"(\{%[\s\S]*?%\}|\{[\s\S]*?\})", script)

    def _run_block(toks, start, env_cur):
        out = []
        i = start
        while i < len(toks):
            tok = toks[i]
            if not tok:
                i += 1
                continue
            if tok.startswith("{%") and tok.endswith("%}"):
                stmt = tok[2:-2].strip()
                if stmt.startswith("set "):
                    lhs, rhs = stmt[4:].split("=", 1)
                    env_cur[lhs.strip()] = _eval_expr(rhs.strip(), env_cur)
                    i += 1
                elif stmt.startswith("if "):
                    # Collect branches up to matching endif
                    branches = [(stmt[3:].strip(), [])]
                    depth = 1
                    j = i + 1
                    while j < len(toks) and depth > 0:
                        t2 = toks[j]
                        if t2.startswith("{%") and t2.endswith("%}"):
                            s2 = t2[2:-2].strip()
                            if s2.startswith("if "):
                                depth += 1
                                branches[-1][1].append(t2)
                            elif s2 == "endif":
                                depth -= 1
                                if depth > 0:
                                    branches[-1][1].append(t2)
                            elif depth == 1 and s2.startswith("elif "):
                                branches.append((s2[5:].strip(), []))
                            elif depth == 1 and s2 == "else":
                                branches.append((None, []))
                            else:
                                branches[-1][1].append(t2)
                        else:
                            branches[-1][1].append(t2)
                        j += 1
                    assert depth == 0, f"Unclosed if in {name}"
                    for cond_s, btoks in branches:
                        if cond_s is None or bool(_eval_expr(cond_s, env_cur)):
                            out.extend(_run_block(btoks, 0, env_cur))
                            break
                    i = j
                elif stmt.startswith("for "):
                    m = re.match(r"^for\s+([A-Za-z_][A-Za-z0-9_]*)\s+in\s+(.+)$", stmt)
                    assert m, f"Bad for: {stmt}"
                    var_name, iter_expr = m.group(1), m.group(2)
                    body = []
                    depth = 1
                    j = i + 1
                    while j < len(toks) and depth > 0:
                        t2 = toks[j]
                        if t2.startswith("{%") and t2.endswith("%}"):
                            s2 = t2[2:-2].strip()
                            if s2.startswith("for "):
                                depth += 1
                                body.append(t2)
                            elif s2 == "endfor":
                                depth -= 1
                                if depth > 0:
                                    body.append(t2)
                            else:
                                body.append(t2)
                        else:
                            body.append(t2)
                        j += 1
                    assert depth == 0, f"Unclosed for in {name}"
                    for item in _eval_expr(iter_expr, env_cur):
                        env_cur[var_name] = item
                        out.extend(_run_block(body, 0, env_cur))
                    i = j
                else:
                    raise AssertionError(f"Unsupported stmt in {name}: {stmt}")
            elif tok.startswith("{") and tok.endswith("}"):
                out.append(str(_eval_expr(tok[1:-1].strip(), env_cur)))
                i += 1
            else:
                out.append(tok)
                i += 1
        return out

    rendered = "".join(_run_block(tokens, 0, env))
    lines = [ln.strip() for ln in rendered.splitlines() if ln.strip() and not ln.strip().startswith("#")]
    return lines, infos

_render_macro_std = render_macro

def render_macro(name, printer_state, params=None):
    try:
        lines, infos = _render_macro_std(name, printer_state, params)
    except MacroError as exc:
        if JENV is not None:
            try:
                render_real(name, printer_state, params)
            except MacroError as real_exc:
                assert str(real_exc) == str(exc), f"action_raise_error iletisi farkli: {exc} / {real_exc}"
            else:
                raise AssertionError(f"stdlib action_raise_error verdi, gercek Jinja2 vermedi ({name}): {exc}")
        raise
    if JENV is not None:
        real_lines, real_infos = render_real(name, printer_state, params)
        assert lines == real_lines, f"stdlib ve gerçek Jinja2 çıktısı farklı ({name}):\n--- stdlib\n{lines}\n--- jinja2\n{real_lines}"
        assert infos == real_infos, f"action_respond_info çıktısı farklı ({name}):\n{infos}\n{real_infos}"
    return lines, infos

# ---------------------------------------------------------------------------------------------
# Real Jinja2 (the engine Klipper uses) when it is importable: every render below is cross-checked
# against it, so the stdlib renderer above can never hide a template Klipper would render differently.
# jinja2 is not part of a stock Python: it is taken from the interpreter, from JINJA2_SITE, or from the
# GNOME flatpak runtime; without it the cross-check is skipped (the static checks still run).
# ---------------------------------------------------------------------------------------------
def _find_jinja2():
    if os.environ.get("OK_TEST_NO_JINJA"):
        return None
    try:
        import jinja2
        return jinja2
    except ImportError:
        pass
    import glob
    cands = [d for d in os.environ.get("JINJA2_SITE", "").split(":") if d]
    cands += sorted(glob.glob("/var/lib/flatpak/runtime/org.gnome.Platform/*/*/*/files/lib/python3*/site-packages"), reverse=True)
    for d in cands:
        if os.path.isdir(os.path.join(d, "jinja2")) and os.path.isdir(os.path.join(d, "markupsafe")):
            sys.path.insert(0, d)
            try:
                import jinja2
                return jinja2
            except Exception:
                sys.path.remove(d)
                for mod in [m for m in sys.modules if m.split(".")[0] in ("jinja2", "markupsafe")]:
                    del sys.modules[mod]
    return None

JINJA2 = _find_jinja2()
# Klipper: jinja2.Environment('{%', '%}', '{', '}')   (klippy/extras/gcode_macro.py)
JENV = JINJA2.Environment("{%", "%}", "{", "}") if JINJA2 else None
print("   jinja2 çapraz denetimi: " + (("açık (jinja2 %s)" % JINJA2.__version__) if JINJA2 else "KAPALI (jinja2 bulunamadı; JINJA2_SITE ile verin)"))

def _plain(x):
    if isinstance(x, dict):
        return {k: _plain(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_plain(v) for v in x]
    return x

def render_real(name, printer_state, params=None):
    sec = f"gcode_macro {name}"
    env = {}
    for opt, val in cp.items(sec):
        if opt.startswith("variable_"):
            env[opt[len("variable_"):]] = ast.literal_eval(val)
    if sec in printer_state and isinstance(printer_state[sec], dict):
        env.update(_plain(printer_state[sec]))
    env["params"] = {str(k).upper(): v for k, v in (params or {}).items()}
    env["rawparams"] = " ".join(f"{k}={v}" for k, v in (params or {}).items())
    env["printer"] = _plain(printer_state)
    infos = []
    env["action_respond_info"] = lambda msg: (infos.append(str(msg)), "")[1]
    env["action_raise_error"] = _raise_macro_error
    rendered = JENV.from_string(cp.get(sec, "gcode")).render(env)
    return [ln.strip() for ln in rendered.splitlines() if ln.strip() and not ln.strip().startswith("#")], infos

def make_printer(fan_speed=0.8, is_paused=0, curz=30.0, curx=120.0, cury=120.0, etemp=220.0,
                 cur_temp=220.0, can_extrude=True, ace_on=True, tool_map=None,
                 purged_in_resume=0, startup_purged=0, startup_toolchange=0,
                 pre_pause_fan_pwm=204, pre_toolchange_fan=180, active_tool=0, orig_target=220,
                 initial_tool=-1, current_index=-1, external_spool_mode=False,
                 homed_axes="xyz", origin_z=0.0, has_leviq3=True, bed_mesh=1, home_z=1,
                 prime_length=80, saved_fan=-1, pause_x=-1000, pause_y=-1000,
                 detected_tool=-1, nozzle_filament=None, nozzle_sensor_enabled=False,
                 print_state="standby", has_resonance=True,
                 save_pending=False, pressure_advance=0.02, pending_items=None,
                 min_extrude_temp=170, mesh_profile_name="", mesh_profiles=None,
                 mesh_min=(15.0, 15.0), mesh_max=(240.0, 235.0), exclude_objects=None,
                 ace_pin_value=1, startup_min_purge=0):
    settings = _Obj({
        "extruder": _Obj({"min_extrude_temp": min_extrude_temp}),
        "bed_mesh": _Obj({"mesh_min": mesh_min, "mesh_max": mesh_max}),
        "pause_resume": _Obj({"recover_velocity": 50.0}),
        "idle_timeout": _Obj({"timeout": 600}),
        "tmc2209 stepper_x": _Obj({"run_current": 1.5, "hold_current": 1.1}),
        "force_move": _Obj({"enable_force_move": True}),
        "delayed_gcode pause_nozzle_timeout": _Obj({}),
    })
    if has_leviq3:
        settings["leviq3"] = _Obj({})
    if has_resonance:
        settings["resonance_tester"] = _Obj({})
    p = _Obj({
        "print_stats": _Obj({"state": print_state}),
        "fan": _Obj({"speed": fan_speed}),
        "pause_resume": _Obj({"is_paused": is_paused}),
        "extruder": _Obj({"target": etemp, "temperature": cur_temp, "can_extrude": can_extrude,
                          "pressure_advance": pressure_advance, "smooth_time": 0.04}),
        "gcode_move": _Obj({
            "gcode_position": _Obj({"x": curx, "y": cury, "z": curz, "e": 0.0}),
            "homing_origin": _Obj({"x": 0.0, "y": 0.0, "z": origin_z}),
        }),
        "toolhead": _Obj({
            "homed_axes": homed_axes,
            "extruder": "extruder",
            "position": _Obj({"x": curx, "y": cury, "z": curz, "e": 0.0}),
            "axis_maximum": _Obj({"x": 278.5, "y": 260.0, "z": 250.0}),
            "max_velocity": 600.0, "minimum_cruise_ratio": 0.5, "max_accel": 20000.0, "square_corner_velocity": 20.0,
        }),
        "bed_mesh": _Obj({
            "profile_name": mesh_profile_name,
            "profiles": {"default": {}} if mesh_profiles is None else mesh_profiles,
        }),
        "configfile": _Obj({"settings": settings, "save_config_pending": save_pending,
                                "save_config_pending_items": pending_items or {}}),
        "gcode_macro VEL_PUSH": _Obj({}),
        "gcode_macro VEL_POP": _Obj({}),
        "gcode_macro logo_light_on": _Obj({}),
        "gcode_macro nozzle_light_on": _Obj({}),
        "gcode_macro lights_off": _Obj({}),
        "gcode_macro PAUSE": _Obj({"nozzle_timeout_seconds": 600, "standby_nozzle_temp": 150, "retract_length": 2.0}),
        "gcode_macro RESUME": _Obj({
            "zhop": 10.0, "etemp": etemp, "default_purge": 80,
            "saved_fan": saved_fan, "pause_x": pause_x, "pause_y": pause_y,
        }),
        "gcode_macro FLUSH_POOP": _Obj({"cool_ms": 3000, "throw_speed": 1200}),
        "gcode_macro _OK_COOLDOWN_FAN": _Obj({"speed": 204, "seconds": 60}),
        "gcode_macro _OK_CHUTE_SNAP": _Obj({"strokes": 5, "speed": 400, "accel": 20000}),
        "gcode_macro NOZZLE_WIPE_SEQUENCE": _Obj({"use_probe": 0, "max_probe_temp": 150.0}),
        "gcode_macro _ACE_POST_TOOLCHANGE": _Obj({"startup_min_purge": startup_min_purge}),
        "gcode_macro _PAUSE_RESUME_STATE": _Obj({
            "pause_nozzle_timeout_triggered": 0,
            "pre_pause_temp": int(etemp),
            "pre_pause_fan_pwm": pre_pause_fan_pwm,
            "purged_in_resume": purged_in_resume,
            "startup_purged": startup_purged,
        }),
        "gcode_macro PURGE_IN_CHUNKS": _Obj({"max_chunk_length": 150.0}),
        "gcode_macro _ACE_DETECTED_TOOL": _Obj({"tool": detected_tool}),
        "gcode_macro G9111": _Obj({
            "wipe_temp": 170, "probe_temp": 140, "purge_retract": 3, "prime_length": prime_length,
            "bed_mesh": bed_mesh, "home_z": home_z, "initial_tool": initial_tool,
        }),
        "gcode_macro CUT_TIP": _Obj({"cut_x": -15.0, "cut_current": 1.8, "cut_hold_current": 1.1}),
    })
    if exclude_objects is not None:
        p["exclude_object"] = _Obj({
            "objects": exclude_objects,
            "excluded_objects": [],
            "current_object": None,
        })
    if ace_on:
        p["output_pin ACE_Pro"] = _Obj({"value": ace_pin_value})
        p["gcode_macro _ACE_STATE"] = _Obj({
            "orig_target": orig_target,
            "startup_toolchange": startup_toolchange,
            "active": active_tool,
            "pre_toolchange_fan": pre_toolchange_fan,
        })
        p["ace"] = _Obj({
            "tool_map": dict(tool_map or {}),
            "current_index": current_index,
            "external_spool_mode": external_spool_mode,
        })
        p["gcode_macro _ACE_DETECTED_TOOL"] = _Obj({"tool": detected_tool})
        p["ace"]["toolhead_sensor"] = bool(nozzle_filament) if nozzle_filament is not None else (current_index >= 0)
    if nozzle_filament is not None:
        p["filament_switch_sensor filament_runout_nozzle"] = _Obj({
            "filament_detected": bool(nozzle_filament),
            "enabled": bool(nozzle_sensor_enabled),
        })
    return p

# --- (a) PAUSE / RESUME / FLUSH_POOP / fan ---
pause_lines, _ = render_macro("PAUSE", make_printer(fan_speed=0.8, is_paused=0, curz=30.0, curx=120.0, cury=85.0))
# The fan is read by a helper behind an M400 (printer.fan.speed lags behind a queued M106), before it is switched off
assert pause_lines.index("BASE_PAUSE") < pause_lines.index("G1 E-2.00 F1800") < pause_lines.index("_OK_SAVE_PAUSE_FAN") < pause_lines.index("M106 S0"), pause_lines
assert pause_lines[pause_lines.index("_OK_SAVE_PAUSE_FAN") - 1] == "M400", pause_lines
spf, _ = render_macro("_OK_SAVE_PAUSE_FAN", make_printer(is_paused=1, fan_speed=0.8))
assert "SET_GCODE_VARIABLE MACRO=RESUME VARIABLE=saved_fan VALUE=204" in spf, spf
assert "SET_GCODE_VARIABLE MACRO=RESUME VARIABLE=pause_x VALUE=120.000" in pause_lines, pause_lines
assert "SET_GCODE_VARIABLE MACRO=RESUME VARIABLE=pause_y VALUE=85.000" in pause_lines, pause_lines
assert "SET_GCODE_VARIABLE MACRO=_PAUSE_RESUME_STATE VARIABLE=pre_pause_fan_pwm VALUE=204" in spf, spf
assert "BASE_PAUSE" in pause_lines
assert "M106 S0" in pause_lines
assert "M83" in pause_lines and "G1 E-2.00 F1800" in pause_lines and "M82" not in pause_lines, pause_lines
assert "G1 Z40.000 F1800" in pause_lines
assert "_OK_PAUSE_PARK" in pause_lines

# _OK_PAUSE_PARK moves to stock Y240 + TO_THROW_POSITION when homed, skips when unhomed
pp_homed, _ = render_macro("_OK_PAUSE_PARK", make_printer(homed_axes="xyz"))
assert pp_homed.index("G1 Y240 F9600") < pp_homed.index("TO_THROW_POSITION"), pp_homed
pp_unhomed, _ = render_macro("_OK_PAUSE_PARK", make_printer(homed_axes=""))
assert not pp_unhomed, pp_unhomed

# PAUSE near Z max clamps Z safely
pause_top, _ = render_macro("PAUSE", make_printer(curz=245.0))
assert "G1 Z249.500 F1800" in pause_top, pause_top

# RESUME: uses safe MOVE_HEAT_POS (never lowers Z), ACE RAW=1 (no double tool_map), defaults to PURGE=80,
# passes FAN_PWM=204 and ETEMP=220, returns horizontally to pause_x/pause_y BEFORE BASE_RESUME
res_lines, _ = render_macro("RESUME", make_printer(is_paused=1, curz=40.0, saved_fan=204, pause_x=120.0, pause_y=85.0))
assert "MOVE_HEAT_POS" in res_lines and not any("Z2" in l for l in res_lines), res_lines
assert "ACE_CHANGE_TOOL TOOL=0 RAW=1 RESUME=1" in res_lines and "T0" not in res_lines, res_lines
assert "_OK_RESUME_PURGE PURGE=80.0 EXPLICIT=0 FAN_PWM=204 ETEMP=220.0" in res_lines, res_lines
assert res_lines.index("G1 X120.000 Y85.000 F6000") < res_lines.index("BASE_RESUME VELOCITY=50.0"), res_lines

# _OK_RESUME_PURGE: purges 80mm, calls PURGE_IN_CHUNKS, exits X250, NO G1 E1, restores M106 S204
rp_lines, _ = render_macro("_OK_RESUME_PURGE", make_printer(is_paused=1, purged_in_resume=0), {"PURGE": 80, "EXPLICIT": 0, "FAN_PWM": 204, "ETEMP": 220})
assert "MOVE_FLUSH_POS" in rp_lines
assert any("PURGE_IN_CHUNKS PURGELENGTH=80.0 PURGESPEED=300" in l and "RESTORE_FAN=0" in l for l in rp_lines), rp_lines
assert not any("G1 E1" in l for l in rp_lines), f"Wipe sonrasi G1 E1 olmamali: {rp_lines}"
assert "G1 X250 F3600" in rp_lines
assert "M106 S204" in rp_lines

# _OK_RESUME_PURGE: skips duplicate purge if ACE already purged during resume, STILL exits chute and restores fan
rp_dup, _ = render_macro("_OK_RESUME_PURGE", make_printer(is_paused=1, purged_in_resume=1, curx=271.5), {"PURGE": 80, "EXPLICIT": 0, "FAN_PWM": 204, "ETEMP": 220})
assert not any("PURGE_IN_CHUNKS" in l for l in rp_dup), rp_dup
assert "G1 X250 F3600" in rp_dup
assert "M106 S204" in rp_dup

# _OK_RESUME_PURGE: skips purge on cold nozzle (probing 140C or can_extrude=False), STILL restores fan
rp_cold, _ = render_macro("_OK_RESUME_PURGE", make_printer(is_paused=1, etemp=140.0, cur_temp=140.0, can_extrude=False, curx=271.5), {"PURGE": 80, "EXPLICIT": 0, "FAN_PWM": 204, "ETEMP": 140})
assert not any("PURGE_IN_CHUNKS" in l for l in rp_cold), rp_cold
assert "G1 X250 F3600" in rp_cold and "M106 S204" in rp_cold

# _OK_RESUME_PURGE: PURGE=0 (endless_spool) skips purge, STILL restores fan
rp_zero, _ = render_macro("_OK_RESUME_PURGE", make_printer(is_paused=1), {"PURGE": 0, "EXPLICIT": 1, "FAN_PWM": 153})
assert not any("PURGE_IN_CHUNKS" in l for l in rp_zero), rp_zero
assert "M106 S153" in rp_zero

# FLUSH_POOP: M106 S255, G4 P3000, X250 F1200 slow flick, wipe pass, restores caller fan when RESTORE_FAN=1
fp_lines, _ = render_macro("FLUSH_POOP", make_printer(fan_speed=0.6))
assert "G28" not in fp_lines, fp_lines
assert fp_lines.index("M106 S255") < fp_lines.index("G4 P3000") < fp_lines.index("G1 X250 F1200.0"), fp_lines
assert "G1 X271.5 F1200" in fp_lines and "G1 X250 F3600" in fp_lines
assert fp_lines[-1] == "M106 S153", f"FLUSH_POOP fan geri yuklemeli: {fp_lines}"
fp_unhomed, _ = render_macro("FLUSH_POOP", make_printer(homed_axes="", fan_speed=0.6), {"SPEED": 1500, "RESTORE_FAN": 0})
assert "G28" in fp_unhomed and "G1 X250 F1500.0" in fp_unhomed and "M106 S153" not in fp_unhomed, fp_unhomed

# RESUME_NOZZLE_WIPE_SEQUENCE: double controlled wipe + clean X250 exit
rnw, _ = render_macro("RESUME_NOZZLE_WIPE_SEQUENCE", make_printer())
assert rnw.index("TO_THROW_POSITION SPEED=1200") < rnw.index("TO_THROW_POSITION SPEED=2000") < rnw.index("G1 X250 F3600"), rnw

# MOVE_HEAT_POS + _OK_MOVE_HEAT_POS_EXEC: homes if needed, stock Z15, NEVER lowers Z below curz
mhp_unhomed, _ = render_macro("MOVE_HEAT_POS", make_printer(homed_axes=""))
assert mhp_unhomed == ["G28", "_OK_MOVE_HEAT_POS_EXEC"], mhp_unhomed
mhp_low, _ = render_macro("_OK_MOVE_HEAT_POS_EXEC", make_printer(curz=2.0))
assert "G1 Z15.000 F4800" in mhp_low and "G1 X278 F9600" in mhp_low, mhp_low
mhp_hi, _ = render_macro("_OK_MOVE_HEAT_POS_EXEC", make_printer(curz=50.0))
assert not any(l.startswith("G1 Z") for l in mhp_hi) and "G1 X278 F9600" in mhp_hi, mhp_hi

# --- (b) PURGE_IN_CHUNKS / PURGE_AND_POOP / _ACE_POST_TOOLCHANGE / CUT_TIP ---
# Chunk cap 150 even when ace_K3.cfg passes 250; already=60 + purge=140 -> 90 + 50
pic1, _ = render_macro("PURGE_IN_CHUNKS", make_printer(), {"PURGELENGTH": 140, "PURGESPEED": 300, "ALREADY_PURGED": 60, "PURGE_MAX_CHUNK_LENGTH": 250, "RESTORE_FAN": 0})
chunks1 = [l for l in pic1 if l.startswith("PURGE_AND_POOP ")]
assert chunks1 == [
    "PURGE_AND_POOP PURGELENGTH=90.0 PURGESPEED=300.0 RESTORE_FAN=0",
    "PURGE_AND_POOP PURGELENGTH=50.0 PURGESPEED=300.0 RESTORE_FAN=0",
], chunks1

# Zero purge with hanging 60mm pre-load STILL flushes poop
pic0, _ = render_macro("PURGE_IN_CHUNKS", make_printer(), {"PURGELENGTH": 0, "ALREADY_PURGED": 60, "RESTORE_FAN": 0})
assert "FLUSH_POOP RESTORE_FAN=0" in pic0, pic0

# Already >= 150 flushes first, then purges 50 in single chunk
pic_ov, _ = render_macro("PURGE_IN_CHUNKS", make_printer(), {"PURGELENGTH": 50, "ALREADY_PURGED": 160, "RESTORE_FAN": 0})
assert pic_ov.index("FLUSH_POOP RESTORE_FAN=0") < next(i for i, l in enumerate(pic_ov) if l.startswith("PURGE_AND_POOP ")), pic_ov

# PURGE_AND_POOP: M106 S0 during extrude, G1 E-1 F1800, NO G1 E1, FLUSH_POOP
pap, _ = render_macro("PURGE_AND_POOP", make_printer(), {"PURGELENGTH": 80, "PURGESPEED": 300, "RESTORE_FAN": 0})
assert "M106 S0" in pap and "G1 E-1 F1800" in pap and "FLUSH_POOP RESTORE_FAN=0" in pap
assert not any("G1 E1" in l for l in pap), pap

# _ACE_POST_TOOLCHANGE: restores exact pre_toolchange_fan (even 0!), sets purged_in_resume when paused,
# wipes cleanly, and uses MOVE=0 on purge_state when paused or startup_toolchange so nozzle is not dragged back into chute.
apt_p, _ = render_macro("_ACE_POST_TOOLCHANGE", make_printer(is_paused=1, pre_toolchange_fan=0, fan_speed=1.0), {"PURGELENGTH": 40, "PURGESPEED": 300, "PURGED_AMOUNT": 10})
assert "SET_GCODE_VARIABLE MACRO=_PAUSE_RESUME_STATE VARIABLE=purged_in_resume VALUE=1" in apt_p, apt_p
assert "RESUME_NOZZLE_WIPE_SEQUENCE" in apt_p, apt_p
assert "RESTORE_GCODE_STATE NAME=purge_state MOVE=0" in apt_p, apt_p
assert not any("NAME=purge_state MOVE=1" in l for l in apt_p), apt_p
assert "M106 S0" in apt_p and "M106 S255" not in apt_p, apt_p

apt_startup, _ = render_macro("_ACE_POST_TOOLCHANGE", make_printer(is_paused=0, startup_toolchange=1, pre_toolchange_fan=0), {"PURGELENGTH": 40, "PURGESPEED": 300, "PURGED_AMOUNT": 10})
assert "SET_GCODE_VARIABLE MACRO=_PAUSE_RESUME_STATE VARIABLE=startup_purged VALUE=1" in apt_startup, apt_startup
assert "RESUME_NOZZLE_WIPE_SEQUENCE" in apt_startup, apt_startup
assert "RESTORE_GCODE_STATE NAME=purge_state MOVE=0" in apt_startup, apt_startup
assert not any("NAME=purge_state MOVE=1" in l for l in apt_startup), apt_startup

apt_run, _ = render_macro("_ACE_POST_TOOLCHANGE", make_printer(is_paused=0, startup_toolchange=0, pre_toolchange_fan=180), {"PURGELENGTH": 0, "PURGESPEED": 300, "PURGED_AMOUNT": 60})
assert any("PURGE_IN_CHUNKS PURGELENGTH=0.0" in l for l in apt_run), apt_run
assert "RESUME_NOZZLE_WIPE_SEQUENCE" in apt_run and "M106 S180" in apt_run
assert "RESTORE_GCODE_STATE NAME=purge_state MOVE=1 MOVE_SPEED=100" in apt_run, apt_run

# Print start: the ACE purge is topped up to startup_min_purge (total = pre-loaded + purge); a colour change is not, and nothing is added when nothing was purged
apt_top, _ = render_macro("_ACE_POST_TOOLCHANGE", make_printer(startup_toolchange=1, startup_min_purge=80), {"PURGELENGTH": 40, "PURGED_AMOUNT": 10})
assert any(l.startswith("PURGE_IN_CHUNKS PURGELENGTH=70.0 ") and "ALREADY_PURGED=10.0" in l for l in apt_top), apt_top
apt_more, _ = render_macro("_ACE_POST_TOOLCHANGE", make_printer(startup_toolchange=1, startup_min_purge=80), {"PURGELENGTH": 120, "PURGED_AMOUNT": 10})
assert any(l.startswith("PURGE_IN_CHUNKS PURGELENGTH=120.0 ") for l in apt_more), apt_more
apt_mid, _ = render_macro("_ACE_POST_TOOLCHANGE", make_printer(startup_toolchange=0, startup_min_purge=80), {"PURGELENGTH": 40, "PURGED_AMOUNT": 10})
assert any(l.startswith("PURGE_IN_CHUNKS PURGELENGTH=40.0 ") for l in apt_mid), apt_mid
apt_zero, _ = render_macro("_ACE_POST_TOOLCHANGE", make_printer(startup_toolchange=1, startup_min_purge=80), {"PURGELENGTH": 0, "PURGED_AMOUNT": 0})
assert not any(l.startswith("PURGE_IN_CHUNKS") for l in apt_zero), apt_zero

# _OK_CHUTE_SNAP: 5 fast strokes, leaves the fan at FAN= (never the 100 % read back from the throw), restores the limits, never moves unhomed
snap, _ = render_macro("_OK_CHUTE_SNAP", make_printer(fan_speed=1.0))
assert snap.count("G1 X276 F24000.0") == 5 and snap.count("G1 X252 F24000.0") == 5, snap
assert snap[-1] == "M106 S0" and "SET_VELOCITY_LIMIT VELOCITY=600.0 ACCEL=20000.0 MINIMUM_CRUISE_RATIO=0.5" in snap, snap
assert render_macro("_OK_CHUTE_SNAP", make_printer(homed_axes="xy"))[0] == [], "unhomed: no move"

# _ACE_PREPARE_FOR_RETRACTION parks BEFORE heating, uses _OK_RETRACT_IF_HOT (M83), calls CUT_TIP
apr, _ = render_macro("_ACE_PREPARE_FOR_RETRACTION", make_printer(cur_temp=50.0), {"PRE_CUT_RETRACT": 2, "TARGET_TEMP": 210})
assert apr.index("_OK_PARK_PURGE") < apr.index("M109 S210") < apr.index("_OK_RETRACT_IF_HOT LENGTH=2.0 SPEED=600") < apr.index("CUT_TIP"), apr
rih, _ = render_macro("_OK_RETRACT_IF_HOT", make_printer(), {"LENGTH": 2, "SPEED": 600})
assert rih.index("M83") < rih.index("G1 E-2.00 F600.0"), rih

# CUT_TIP homes if unhomed; _OK_CUT_TIP_EXEC uses M83 retract, stock 1.8A cut current + restore, X-15.0, never lowers Z
cut_unhomed, _ = render_macro("CUT_TIP", make_printer(homed_axes=""))
assert cut_unhomed == ["G28", "_OK_CUT_TIP_EXEC"], cut_unhomed
cut, _ = render_macro("_OK_CUT_TIP_EXEC", make_printer(curz=5.0))
assert cut.index("M83") < cut.index("G1 E-2 F300") and "M82" not in cut, cut
assert "G1 Z15.000 F4800" in cut
assert cut.index("SET_TMC_CURRENT STEPPER=stepper_x CURRENT=1.800 HOLDCURRENT=1.100") < cut.index("G1 X-15.0 F600") < cut.index("SET_TMC_CURRENT STEPPER=stepper_x CURRENT=1.500 HOLDCURRENT=1.100") < cut.index("MOVE_FLUSH_POS"), cut
cut_top, _ = render_macro("_OK_CUT_TIP_EXEC", make_printer(curz=249.9))
assert not any(l.startswith("G1 Z") for l in cut_top) and "G1 X-15.0 F600" in cut_top, cut_top

# --- (c) G9111, LeviQ3 hooks, PRIME=, PRINT_END, CANCEL_PRINT & UNDERLINE ---
# ACE_DETECT_INITIAL_TOOL must NOT have a rename_existing macro wrapper (crashes Klipper on non-ACE setups).
assert not cp.has_section("gcode_macro ACE_DETECT_INITIAL_TOOL"), "ACE_DETECT_INITIAL_TOOL makro sarmalayicisi olmamali!"

# G9111 cancels cooldown fan, resets one-shot vars, calls LEVIQ_AUTO_ZOFFSET & LEVIQ_TEMP_OFFSET, delegates tool detection
g9_ace, _ = render_macro("G9111", make_printer(ace_on=True, tool_map={}, initial_tool=2), {"BEDTEMP": "60", "EXTRUDERTEMP": "220"})
assert "UPDATE_DELAYED_GCODE ID=ok_cooldown_fan_off DURATION=0" in g9_ace, g9_ace
assert "LEVIQ_AUTO_ZOFFSET" in g9_ace and "LEVIQ_TEMP_OFFSET TEMP=220.0" in g9_ace, g9_ace
assert any(l.startswith("_OK_START_DETECT_TOOL TOOL=2 ") for l in g9_ace), g9_ace
assert g9_ace.count("SET_GCODE_VARIABLE MACRO=G9111 VARIABLE=initial_tool VALUE=-1") >= 2, g9_ace
assert g9_ace.count("SET_GCODE_VARIABLE MACRO=_ACE_DETECTED_TOOL VARIABLE=tool VALUE=-1") >= 2, g9_ace
assert g9_ace.count("SET_GCODE_VARIABLE MACRO=G9111 VARIABLE=bed_mesh VALUE=1") >= 2, g9_ace
assert g9_ace.count("SET_GCODE_VARIABLE MACRO=G9111 VARIABLE=home_z VALUE=1") >= 2, g9_ace
assert not any("G1 E80" in l for l in g9_ace), g9_ace
# the old 0.3.8 names are gone: Klipper cut "_OK_G9111_X" at the digits ("Unknown command")
assert not any("_OK_G9111" in l for l in g9_ace), g9_ace
# default chute prime is 25 mm (0.3.7 behaviour), passed on to the start chain
assert any("_OK_START_DETECT_TOOL" in l and "PRIME=80.0" in l for l in g9_ace), g9_ace

# G9111 S60 T210: T is nozzle temp (NOT tool), PRIME==25 strips Klipper traditional '=' prefix,
# and when xyz is already homed initial G28 / G28 X Y is skipped (F3+F4)
g9_st, _ = render_macro("G9111", make_printer(ace_on=False, home_z=0, homed_axes="xyz"), {"S": "60", "T": "210", "PRIME": "=25"})
assert "M104 S210.0" in g9_st and "G28" not in g9_st and "G28 X Y" not in g9_st, g9_st
assert "LEVIQ_AUTO_ZOFFSET" not in g9_st and "LEVIQ_TEMP_OFFSET TEMP=210.0" in g9_st, g9_st
assert "_OK_START_DETECT_TOOL TOOL=-1 RETRACT=3.0 PRIME=25.0" in g9_st, g9_st

g9_noace, _ = render_macro("G9111", make_printer(ace_on=False), {"BEDTEMP": "60", "EXTRUDERTEMP": "220"})
assert any("_OK_START_DETECT_TOOL" in l for l in g9_noace), g9_noace
assert not any("G1 E80" in l for l in g9_noace), g9_noace

# PRIME=0 on the command line switches the chute prime off
g9_p0, _ = render_macro("G9111", make_printer(ace_on=False), {"BEDTEMP": "60", "EXTRUDERTEMP": "220", "PRIME": "0"})
assert "_OK_START_DETECT_TOOL TOOL=-1 RETRACT=3.0" in g9_p0 and not any("PRIME=" in l and "_OK_START" in l for l in g9_p0), g9_p0

# Detection clears stale _ACE_DETECTED_TOOL before running ACE_DETECT_INITIAL_TOOL.
detect_tool, _ = render_macro("_OK_START_DETECT_TOOL", make_printer(ace_on=True, tool_map={}), {"TOOL": -1, "RETRACT": 3})
assert detect_tool.index("SET_GCODE_VARIABLE MACRO=_ACE_DETECTED_TOOL VARIABLE=tool VALUE=-1") < detect_tool.index("ACE_DETECT_INITIAL_TOOL"), detect_tool
assert "ACE_DETECT_INITIAL_TOOL" in detect_tool and detect_tool.index("ACE_DETECT_INITIAL_TOOL") < detect_tool.index("_OK_START_SELECT_TOOL TOOL=-1 RETRACT=3.0"), detect_tool
# a known tool (TOOL= / screen) needs no file scan
detect_known, _ = render_macro("_OK_START_DETECT_TOOL", make_printer(ace_on=True, tool_map={}), {"TOOL": 2, "RETRACT": 3})
assert "ACE_DETECT_INITIAL_TOOL" not in detect_known and "_OK_START_SELECT_TOOL TOOL=2 RETRACT=3.0" in detect_known, detect_known

def _sel(printer, params=None):
    p = {"TOOL": -1, "RETRACT": 3}
    p.update(params or {})
    lines, _ = render_macro("_OK_START_SELECT_TOOL", printer, p)
    return lines

def _tool_lines(lines):
    return [l for l in lines if re.fullmatch(r"T\d+", l)]

def _underline_calls(lines):
    return [l for l in lines if l.startswith("_OK_START_UNDERLINE")]

# 1. TOOL= beats everything; the purge line always follows the toolchange
sel = _sel(make_printer(ace_on=True, tool_map={"2": 1}, initial_tool=3, detected_tool=1, current_index=0), {"TOOL": 2})
assert _tool_lines(sel) == ["T2"], sel
assert sel.index("SET_GCODE_VARIABLE MACRO=_ACE_STATE VARIABLE=startup_toolchange VALUE=1") < sel.index("T2") < sel.index("SET_GCODE_VARIABLE MACRO=_ACE_STATE VARIABLE=startup_toolchange VALUE=0") < sel.index("_OK_START_UNDERLINE RETRACT=3.0"), sel
# 2. screen initial_tool beats the file scan
sel = _sel(make_printer(ace_on=True, tool_map={"2": 1, "3": 2}, initial_tool=2, detected_tool=3))
assert _tool_lines(sel) == ["T2"], sel
# 3. file scan result is used when nothing else names a tool
sel = _sel(make_printer(ace_on=True, tool_map={"2": 1}, detected_tool=2))
assert _tool_lines(sel) == ["T2"] and _underline_calls(sel) == ["_OK_START_UNDERLINE RETRACT=3.0"], sel
# PRIME is handed on to the underline step
sel = _sel(make_printer(ace_on=True, detected_tool=2), {"PRIME": 25})
assert _underline_calls(sel) == ["_OK_START_UNDERLINE RETRACT=3.0 PRIME=25.0"], sel
# 4. nothing named: T0 goes through the tool map when the map is EMPTY (ACE auto map looks at the file's material and
#    prefers the loaded tool, the driver does nothing for the same tool) or routes file tool 0 (kobra-screen MAP=0:<slot>)
for tm_, loaded in (({}, -1), ({}, 1), ({"0": 3}, -1), ({"0": 3}, 2)):
    sel = _sel(make_printer(ace_on=True, tool_map=tm_, current_index=loaded))
    assert _tool_lines(sel) == ["T0"] and _underline_calls(sel) == ["_OK_START_UNDERLINE RETRACT=3.0"], (tm_, loaded, sel)
    assert any("T0 goes through the tool map" in l for l in sel), sel
# 5. nothing named, map filled WITHOUT file tool 0: no toolchange, keep what is loaded, warn, purge line with it
sel = _sel(make_printer(ace_on=True, tool_map={"2": 1}, current_index=1))
assert _tool_lines(sel) == [] and _underline_calls(sel) == ["_OK_START_UNDERLINE RETRACT=3.0"], sel
assert any("WARNING" in l and "no T0" in l and "loaded T1" in l for l in sel), sel
# 6. nothing named, map without T0, nothing loaded (or only unknown filament): the start is stopped, no purge line, heaters off
for kw in ({"current_index": -1, "nozzle_filament": False}, {"current_index": -1, "nozzle_filament": True}):
    sel = _sel(make_printer(ace_on=True, tool_map={"2": 1}, **kw))
    assert _tool_lines(sel) == [] and not _underline_calls(sel), sel
    assert sel.index("M104 S0") < sel.index("M140 S0") < next(i for i, l in enumerate(sel) if l.startswith("_OK_START_ABORT MSG=")), sel
# 7. the first tool is NOT in a filled tool map (map {"2": 1}, file says T3 / explicit TOOL=3): never load the unmapped slot
#    (wrong colour risk): keep the loaded tool with a warning, or stop when nothing is loaded
sel = _sel(make_printer(ace_on=True, tool_map={"2": 1}, detected_tool=3, current_index=1))
assert _tool_lines(sel) == [] and _underline_calls(sel) and any("T3 is not in the tool map" in l and "WARNING" in l for l in sel), sel
sel = _sel(make_printer(ace_on=True, tool_map={"2": 1}, current_index=1), {"TOOL": 3})
assert _tool_lines(sel) == [] and any("T3 is not in the tool map" in l for l in sel), sel
sel = _sel(make_printer(ace_on=True, tool_map={"2": 1}, detected_tool=3, current_index=-1))
assert _tool_lines(sel) == [] and not _underline_calls(sel) and any(l.startswith("_OK_START_ABORT MSG=") and "T3 is not in the tool map" in l for l in sel), sel
assert "M104 S0" in sel and "M140 S0" in sel and "M106 S0" in sel, sel
sel = _sel(make_printer(ace_on=True, tool_map={"2": 1}, detected_tool=3, current_index=1, nozzle_filament=False))
assert not _underline_calls(sel) and any(l.startswith("_OK_START_ABORT") for l in sel), "ACE says T1 but the nozzle sensor is empty: nothing to print with"
# a mapped tool is untouched by this rule
sel = _sel(make_printer(ace_on=True, tool_map={"2": 1, "3": 2}, detected_tool=3, current_index=1))
assert _tool_lines(sel) == ["T3"], sel
# the abort macro really raises (that is what stops G9111)
try:
    render_macro("_OK_START_ABORT", make_printer(), {"MSG": "stop here"})
    raise AssertionError("_OK_START_ABORT hata vermeli")
except MacroError as exc:
    assert str(exc) == "stop here"
# 8. no ACE (or ACE unplugged = external spool): no T, no ACE state touched, purge line + prime still run
for kw in ({"ace_on": False}, {"ace_on": True, "external_spool_mode": True, "current_index": -1}):
    sel = _sel(make_printer(**kw), {"PRIME": 25})
    assert _tool_lines(sel) == [] and "ACE_DETECT_INITIAL_TOOL" not in sel, (kw, sel)
    assert not any("startup_toolchange" in l for l in sel), (kw, sel)
    assert _underline_calls(sel) == ["_OK_START_UNDERLINE RETRACT=3.0 PRIME=25.0"], (kw, sel)
assert not any(l.startswith("G1 E80") for l in sel), sel
# 9. what the nozzle holds is reported (sensor vs ace_current_index)
sel = _sel(make_printer(ace_on=True, detected_tool=2, current_index=-1, nozzle_filament=True))
assert any("UNKNOWN filament in the nozzle" in l for l in sel) and _tool_lines(sel) == ["T2"], sel
sel = _sel(make_printer(ace_on=True, detected_tool=2, current_index=2, nozzle_filament=True))
assert any("nozzle holds T2" in l for l in sel), sel
sel = _sel(make_printer(ace_on=True, detected_tool=2, current_index=2, nozzle_filament=False))
assert any("sees no filament" in l for l in sel), sel
sel = _sel(make_printer(ace_on=True, detected_tool=2, current_index=-1, nozzle_filament=False))
assert any("nozzle is empty" in l for l in sel), sel

# _OK_START_UNDERLINE: REPRIME=1.0 if ACE just purged (and skips explicit PRIME to prevent double purge), else REPRIME=3.0
u_ace, _ = render_macro("_OK_START_UNDERLINE", make_printer(startup_purged=1), {"RETRACT": 3, "PRIME": 25})
assert "UNDERLINE REPRIME=1.0" in u_ace and not any("_OK_START_POST_PRIME" in l for l in u_ace), u_ace
assert "SET_GCODE_VARIABLE MACRO=_PAUSE_RESUME_STATE VARIABLE=startup_purged VALUE=0" in u_ace, u_ace
u_std, _ = render_macro("_OK_START_UNDERLINE", make_printer(startup_purged=0), {"RETRACT": 3})
assert "UNDERLINE REPRIME=3.0" in u_std and not any("_OK_START_POST_PRIME" in l for l in u_std), u_std
u_prime, _ = render_macro("_OK_START_UNDERLINE", make_printer(startup_purged=0), {"RETRACT": 5, "PRIME": 25})
assert u_prime.index("_OK_START_POST_PRIME PRIME=25.0") < u_prime.index("UNDERLINE REPRIME=3.0"), u_prime
sp_prime, _ = render_macro("_OK_START_POST_PRIME", make_printer(startup_purged=0), {"PRIME": 25})
assert sp_prime.index("MOVE_HEAT_POS") < sp_prime.index("MOVE_FLUSH_POS") < sp_prime.index("M106 S0") < sp_prime.index("G1 E22.50 F300") < sp_prime.index("G1 E2.50 F375") < sp_prime.index("G1 E-3 F1800") < sp_prime.index("FLUSH_POOP") < sp_prime.index("_OK_CHUTE_SNAP"), sp_prime
sp_skip, _ = render_macro("_OK_START_POST_PRIME", make_printer(startup_purged=1), {"PRIME": 25})
assert not any("G1 E" in l or "FLUSH_POOP" in l for l in sp_skip), sp_skip

# UNDERLINE: M83 explicit, safe Z, slow chute exit if parked over chute, E3.00 + X95 E17,
# F8 end sequence (E-0.5 F2400 -> 5mm wipe F3000 -> Z2 F1200, no in-air re-prime), final G92 E0 AFTER RESTORE_GCODE_STATE
ul, _ = render_macro("UNDERLINE", make_printer(curz=0.5), {"REPRIME": 3})
assert ul.index("M83") < ul.index("G1 Z2 F1200") < ul.index("G1 X10 Y4 F9600") < ul.index("G1 Z0.28 F1200"), ul
assert "G1 E3.00 F300" in ul and "G1 X95 E17 F500" in ul, ul
i_line = ul.index("G1 X95 E17 F500")
assert i_line < ul.index("G1 E-0.5 F2400", i_line) < ul.index("G1 X100.0 F3000", i_line) < ul.index("G1 Z2 F1200", i_line), ul
assert "G1 E0.5 F300" not in ul, ul
last_g92_idx = len(ul) - 1 - ul[::-1].index("G92 E0")
assert ul.index("RESTORE_GCODE_STATE NAME=_ok_underline MOVE=0") < last_g92_idx, f"G92 E0 RESTORE_GCODE_STATE sonrasinda olmali: {ul}"
ul_chute, _ = render_macro("UNDERLINE", make_printer(curx=278.0, curz=15.0), {"REPRIME": 3})
assert ul_chute.index("G1 X250 F1200") < ul_chute.index("G1 X10 Y4 F9600"), ul_chute

# PRINT_END & CANCEL_PRINT: single cut, hot nozzle kept during cut on CANCEL_PRINT, cooldown fan active
pe_ace, _ = render_macro("PRINT_END", make_printer(ace_on=True, curz=20.0))
assert "_ACE_HANDLE_PRINT_END CUT_TIP=1" in pe_ace and "CUT_TIP" not in pe_ace, pe_ace
assert pe_ace.index("MOVE_END_POS") < pe_ace.index("_OK_COOLDOWN_FAN"), pe_ace
cp_hot, _ = render_macro("CANCEL_PRINT", make_printer(ace_on=True, cur_temp=210.0))
assert cp_hot.index("_ACE_HANDLE_PRINT_END CUT_TIP=1") < cp_hot.index("M104 S0") < cp_hot.index("_OK_COOLDOWN_FAN"), cp_hot
cp_cold, _ = render_macro("CANCEL_PRINT", make_printer(ace_on=True, cur_temp=100.0, can_extrude=False))
assert cp_cold.index("M104 S0") < cp_cold.index("_ACE_HANDLE_PRINT_END CUT_TIP=0") < cp_cold.index("_OK_COOLDOWN_FAN"), cp_cold
cf, _ = render_macro("_OK_COOLDOWN_FAN", make_printer())
assert cf == ["M106 S204", "UPDATE_DELAYED_GCODE ID=ok_cooldown_fan_off DURATION=60"], cf

# =============================================================================================
# Klipper command-name parsing: every macro name and every command a macro body calls must come out of
# Klipper's own G-code line parser unchanged. (0.3.8 shipped "_OK_G9111_DETECT_TOOL": the parser splits a
# line at ([A-Z_]+)(digits), took "_OK_G9111" as the command and answered "Unknown command".)
# klippy/gcode.py:  args_r = re.compile('([A-Z_]+|[A-Z*])');  parts = args_r.split(line.upper());
#                   cmd = ''.join(parts[:3]).strip()      (a leading "N<number>" line number is skipped)
# =============================================================================================
_ARGS_R = re.compile('([A-Z_]+|[A-Z*])')

def klipper_cmd(line):
    line = line.strip()
    cpos = line.find(';')
    if cpos >= 0:
        line = line[:cpos]
    parts = _ARGS_R.split(line.upper())
    if ''.join(parts[:2]) == 'N':
        return ''.join(parts[3:5]).strip()
    return ''.join(parts[:3]).strip()

# the parser really cuts the 0.3.8 names (guards the test itself) and keeps real G/M/T codes and our names
assert klipper_cmd("_OK_G9111_DETECT_TOOL TOOL=2") == "_OK_G9111", klipper_cmd("_OK_G9111_DETECT_TOOL TOOL=2")
assert klipper_cmd("G9111 BEDTEMP=60") == "G9111" and klipper_cmd("T2") == "T2" and klipper_cmd("M104 S200") == "M104"
assert klipper_cmd("G28.1 X") == "G28.1" and klipper_cmd("N12 G1 X5") == "G1"
assert klipper_cmd("_OK_START_SELECT_TOOL TOOL=2") == "_OK_START_SELECT_TOOL"
assert klipper_cmd("OK_CAL_PID_NOZZLE TEMP=250") == "OK_CAL_PID_NOZZLE"

def _is_traditional(cmd):  # gcode.py is_traditional_gcode
    try:
        float(cmd.upper().split()[0][1:])
        return cmd[0].isupper() and cmd[1].isdigit()
    except Exception:
        return False

def _strip_jinja(text):
    text = re.sub(r"\{%.*?%\}", "", text, flags=re.S)
    return re.sub(r"\{.*?\}", "\x00", text, flags=re.S)

_SKIP_DIRS = {".git", ".claude", "dist", "refs", "dump", "analysis", "docs", "arsiv", "yayin", "yedek",
              "node_modules", "__pycache__", "secrets", "vendor", "bundle", "tools", "preview"}
cfg_files = []
for root, dirs, files in os.walk(repo_root):
    dirs[:] = [d for d in dirs if d not in _SKIP_DIRS and not d.startswith(".")]
    cfg_files += [os.path.join(root, f) for f in files if f.endswith(".cfg")]
cfg_files.sort()
assert any(f.endswith("open_kobra_homing.cfg") for f in cfg_files) and any(f.endswith("leviq3.cfg") for f in cfg_files), cfg_files

def _klipper_parser(path, inline):
    parser = configparser.RawConfigParser(strict=False, inline_comment_prefixes=(';', '#')) if inline else configparser.RawConfigParser(strict=False)
    parser.read(path, encoding="utf-8")
    return parser

all_macros = {}      # upper name -> (file, section)
bodies = []          # (file, section, option, text)
for path in cfg_files:
    raw = _klipper_parser(path, False)
    kp = _klipper_parser(path, True)   # what Klipper really loads (an inline " #" / " ;" cuts the line)
    for sec in kp.sections():
        kind, _, name = sec.partition(" ")
        if kind in ("gcode_macro", "delayed_gcode"):
            alias = name.upper()
            if kind == "gcode_macro":
                assert alias not in all_macros, f"Makro iki kez tanımlı: {name}"
                all_macros[alias] = (path, sec)
            # name: parser round trip + Klipper's register_command() name rules
            assert klipper_cmd(name) == alias, f"Klipper '{name}' makro adını '{klipper_cmd(name)}' diye keser (harften sonra rakam!): {path}"
            if not _is_traditional(alias):
                assert alias.replace('_', 'A').isalnum() and not alias[0].isdigit() and not alias[1:2].isdigit(), f"Klipper makro adını reddeder: {name}"
            ren = kp.get(sec, "rename_existing", fallback=None)
            if ren:
                assert klipper_cmd(ren) == ren.upper(), f"rename_existing '{ren}' Klipper'da kesilir"
        for opt, val in kp.items(sec):
            if opt == "gcode" or opt.endswith("_gcode"):
                bodies.append((path, sec, opt, val))
                raw_val = raw.get(sec, opt)
                # an inline " #..." / " ;..." comment would silently cut a macro line
                for rl, kl in zip(raw_val.splitlines(), val.splitlines()):
                    if rl.strip().startswith(("#", ";")):
                        continue
                    assert rl.rstrip() == kl.rstrip(), f"Satır içi yorum Klipper'da satırı keser ({sec}): {rl!r}"

# quoted values on command lines (RESPOND MSG="..." and any other G-code line): no ';' (Klipper cuts the line there
# -> "Malformed command") and no " #". action_respond_info("...") lives inside {...} and goes to the console untouched.
for path, sec, opt, text in bodies:
    for rl in _strip_jinja(text).splitlines():
        ls = rl.strip()
        if not ls or ls.startswith("#"):
            continue
        for q in re.findall(r'"([^"]*)"', ls):
            assert ";" not in q and " #" not in q and "*" not in q, f"Tırnak içinde ';' / ' #' / '*' Klipper satırını keser ({sec}): {ls}"

macro_names = set(all_macros)
external_macros = {"_ACE_STATE"}   # defined by ace_macros_generic.cfg of the vanilla-klipper app
checked_cmds = set()
for path, sec, opt, text in bodies:
    for rl in _strip_jinja(text).splitlines():
        ls = rl.strip()
        if not ls or ls.startswith("#") or ls.startswith("\x00"):
            continue
        ls = ls.split("\x00")[0].strip()   # a {expression} is dynamic text: only the literal part is checked
        m = re.match(r"[A-Za-z0-9_.]+", ls)
        if not m:
            continue
        tok = m.group(0)
        assert klipper_cmd(tok) == tok.upper(), f"Klipper '{tok}' komutunu '{klipper_cmd(tok)}' diye keser ({sec}): {ls}"
        cmd = klipper_cmd(ls)
        assert cmd == tok.upper(), f"Klipper satırı '{cmd}' diye ayrıştırır, beklenen '{tok.upper()}' ({sec}): {ls}"
        checked_cmds.add(cmd)
        if cmd.startswith("_OK_"):
            assert cmd in macro_names, f"Çağrılan {cmd} hiçbir cfg'de tanımlı değil ({sec}): {ls}"
        if cmd == "SET_GCODE_VARIABLE":
            tm = re.search(r"MACRO=(\S+)", ls, re.I)
            if tm:
                assert tm.group(1).upper() in macro_names | external_macros, f"SET_GCODE_VARIABLE bilinmeyen makroyu hedefler ({sec}): {ls}"
assert "G9111" in checked_cmds or "G9111" in macro_names, checked_cmds
assert {"T", "M104"} & checked_cmds or "M104" in checked_cmds, sorted(checked_cmds)[:20]

# the five G9111 chain macros keep their names (and the screen's contract macros exist, see below)
for need in ("G9111", "_OK_START_DETECT_TOOL", "_OK_START_SELECT_TOOL", "_OK_START_UNDERLINE", "_OK_START_POST_PRIME", "UNDERLINE"):
    assert need in macro_names, f"{need} tanımlı değil"

# real Jinja2: every template of every cfg must compile with Klipper's environment settings
if JENV is not None:
    for path, sec, opt, text in bodies:
        try:
            JENV.from_string(text)
        except Exception as exc:
            raise AssertionError(f"Jinja2 şablonu derlenemedi ({os.path.basename(path)} [{sec}] {opt}): {exc}")
    print(f"   {len(bodies)} şablon gerçek Jinja2 ile derlendi, {len(checked_cmds)} farklı komut adı Klipper ayrıştırmasından geçti")
else:
    print(f"   {len(checked_cmds)} farklı komut adı Klipper ayrıştırmasından geçti (Jinja2 derleme atlandı)")

# =============================================================================================
# Whole G9111 start chain, executed the way Klipper does it: each macro is rendered when it is run (so it
# sees what the earlier ones changed), SET_GCODE_VARIABLE changes state, T<n> goes to a model of the ACE
# driver (toolchange.py: same tool -> no-op; different tool -> unload then load+purge; unknown filament
# in the nozzle -> identify+unload first; empty nozzle -> load+purge). Every scenario lays down exactly one
# purge line, at the end, with the right colour; the slicer's own T<n> afterwards changes nothing.
# =============================================================================================
_MACRO_ORIG = {sec.split(" ", 1)[1].upper(): sec.split(" ", 1)[1] for sec in cp.sections() if sec.startswith("gcode_macro ")}

class _FakeAce:
    """Model of ace-driver perform_tool_change() for the start chain (the real code is covered by ace-driver tests)."""
    def __init__(self, current=-1, nozzle=False):
        self.current, self.nozzle = current, nozzle
        self.detect = -1
        self.has_rdm = False      # the Kobra 3 has no path sensor (printer.ace.rdm_sensor is null)
        self.auto_map = {}        # what ACE auto_tool_map picks for a file tool when the tool map is empty

    def sync(self, sim):
        if "ace" not in sim.state:
            return
        ace = sim.state["ace"]
        ace["current_index"] = self.current
        ace["toolhead_sensor"] = self.nozzle
        if "filament_switch_sensor filament_runout_nozzle" in sim.state:
            sim.state["filament_switch_sensor filament_runout_nozzle"]["filament_detected"] = self.nozzle

    def tool(self, sim, file_tool):
        tmap = sim.state["ace"]["tool_map"]
        phys = int(tmap.get(str(file_tool), file_tool) if tmap else self.auto_map.get(file_tool, file_tool))
        sim.trace.append("ACE: T%d -> T%d" % (file_tool, phys) if phys != file_tool else "ACE: T%d" % file_tool)
        if self.current == phys and self.nozzle:
            sim.trace.append("ACE: already loaded, nothing to unload or purge")
            return
        if self.current < 0 and self.nozzle:
            sim.trace.append("ACE: unknown filament in the nozzle -> cut, retract, try the slots (feed assist first), unload")
            self.nozzle = False
            if not self.has_rdm:
                # no path sensor: the slot cannot be proven, nothing is loaded and the start stops (cmd_ACE_CHANGE_TOOL: heaters off)
                self.sync(sim)
                sim.trace.extend(["M104 S0", "M140 S0", "M106 S0"])
                raise MacroError("Unknown filament was pulled out of the nozzle, but the slot it came from could not be verified")
        elif self.current >= 0 and self.current != phys and self.nozzle:
            sim.trace.append("ACE: unload T%d (cut tip + retract)" % self.current)
            self.nozzle = False
        sim.trace.append("ACE: load T%d to the nozzle" % phys)
        self.current, self.nozzle = phys, True
        self.sync(sim)
        sim.run_macro("_ACE_POST_TOOLCHANGE", {"PURGELENGTH": "40", "PURGESPEED": "300", "PURGED_AMOUNT": "10", "PURGE_MAX_CHUNK_LENGTH": "150"})

_LEAF_MACROS = {"NOZZLE_WIPE_SEQUENCE", "G28", "BED_MESH_CALIBRATE", "PROBE"}   # not part of this check: recorded, not rendered

class _Sim:
    def __init__(self, state, ace):
        self.state, self.ace, self.trace = state, ace, []
        for name, orig in _MACRO_ORIG.items():     # every macro variable keeps its cfg default unless the test set it
            sec = "gcode_macro " + orig
            cur = self.state.setdefault(sec, _Obj({}))
            for opt, val in cp.items(sec):
                if opt.startswith("variable_") and opt[len("variable_"):] not in cur:
                    cur[opt[len("variable_"):]] = ast.literal_eval(val)
        ace.sync(self)

    def run_macro(self, name, params=None):
        lines, _ = render_macro(_MACRO_ORIG[name.upper()], self.state, params or {})
        for line in lines:
            self.exec_line(line)

    def exec_line(self, line):
        cmd = klipper_cmd(line)
        params = {}
        for tok in shlex.split(line.split(None, 1)[1]) if len(line.split(None, 1)) > 1 else []:
            if "=" in tok:
                k, v = tok.split("=", 1)
                params[k.upper()] = v
        if cmd == "SET_GCODE_VARIABLE":
            sec = "gcode_macro " + _MACRO_ORIG.get(params["MACRO"].upper(), params["MACRO"])
            try:
                val = ast.literal_eval(params["VALUE"])
            except (ValueError, SyntaxError):
                val = params["VALUE"]
            self.state.setdefault(sec, _Obj({}))[params["VARIABLE"]] = val
        elif cmd in _MACRO_ORIG and cmd not in _LEAF_MACROS:
            self.run_macro(cmd, params)
        elif re.fullmatch(r"T\d+", cmd):
            self.ace.tool(self, int(cmd[1:]))
        elif cmd == "ACE_DETECT_INITIAL_TOOL":
            self.state["gcode_macro _ACE_DETECTED_TOOL"]["tool"] = self.ace.detect
            self.trace.append("ACE_DETECT_INITIAL_TOOL -> T%d" % self.ace.detect)
        elif cmd == "RESPOND":
            self.trace.append("echo: " + params.get("MSG", ""))
        else:
            sm = re.search(r"\bS([0-9.]+)", line)
            if cmd in ("M104", "M109") and sm:
                # the model waits for every temperature: the nozzle is at its target from now on
                self.state["extruder"]["target"] = self.state["extruder"]["temperature"] = float(sm.group(1))
            self.trace.append(line)

def _start(ace_current=-1, nozzle=False, detect=-1, tool_map=None, ace_on=True, g9111_params=None, stops=False, auto_map=None, ace_has_rdm=False, **printer_kw):
    state = make_printer(ace_on=ace_on, current_index=ace_current, nozzle_filament=nozzle if ace_on else None,
                         tool_map=tool_map or {}, curz=2.0, curx=100.0, cury=100.0, **printer_kw)
    ace = _FakeAce(ace_current, nozzle)
    ace.detect = detect
    ace.auto_map = auto_map or {}
    ace.has_rdm = ace_has_rdm
    sim = _Sim(state, ace)
    params = {"BEDTEMP": "60", "EXTRUDERTEMP": "220"}
    params.update(g9111_params or {})
    sim.stopped = None
    if stops:       # the print start must stop: G9111 raises, nothing after it runs
        try:
            sim.run_macro("G9111", params)
        except MacroError as exc:
            sim.stopped = str(exc)
        assert sim.stopped, "baskı başlangıcı durmalıydı"
        assert "G1 X95 E17 F500" not in sim.trace and not any("UNDERLINE" in l for l in sim.trace), "durdurulan başlangıçta purge line olmaz"
        assert "echo: G9111 complete." not in sim.trace
        return sim
    sim.run_macro("G9111", params)
    return sim

def _chute_extrusions(trace):
    return [l for l in trace if re.match(r"G1 E[0-9.]+ F", l)]

def _check_purge_line(sim):
    tr = sim.trace
    assert tr.count("G1 X95 E17 F500") == 1, "tam bir purge line olmalı: %s" % tr
    last_chute = max((i for i, l in enumerate(tr) if l in ("G1 X271.5 F1200",)), default=-1)
    i_pl = tr.index("G1 X95 E17 F500")
    assert i_pl > last_chute, "purge line, atık oluğundaki temizlikten SONRA gelmeli"
    assert i_pl > tr.index("LEVIQ_TEMP_OFFSET TEMP=220.0"), "purge line baskı sıcaklığında/Z-offset sonrası"
    assert tr[-2:] == ["G92 E0", "echo: G9111 complete."], tr[-8:]
    assert i_pl < tr.index("G1 E-0.5 F2400", i_pl) < tr.index("G1 X100.0 F3000", i_pl) < tr.index("G1 Z2 F1200", i_pl), tr[i_pl:]
    assert "G1 E0.5 F300" not in tr[i_pl:], tr[i_pl:]

def _slicer_t0_changes_nothing(sim, file_tool=0):
    before = list(sim.trace)
    sim.ace.tool(sim, file_tool)
    assert sim.trace[len(before):] == [sim.trace[len(before)], "ACE: already loaded, nothing to unload or purge"], sim.trace[len(before):]

# 5a: file T0 (routed to slot 3 = T2); T2 is already in the nozzle -> no unload, no load, short prime + poop, purge line
sa = _start(ace_current=2, nozzle=True, detect=0, tool_map={"0": 2})
assert "ACE: T0 -> T2" in sa.trace and "ACE: already loaded, nothing to unload or purge" in sa.trace, sa.trace
assert not any(l.startswith("ACE: load") or l.startswith("ACE: unload") for l in sa.trace), sa.trace
assert "G1 E72.00 F300" in sa.trace and "G1 E-3 F1800" in sa.trace and sa.trace.index("G1 E72.00 F300") < sa.trace.index("G1 X95 E17 F500"), sa.trace
assert sa.trace.count("G1 E3.00 F300") == 1, sa.trace   # purge line re-prime after the prime's E-3
assert _chute_extrusions(sa.trace).count("G1 E72.00 F300") == 1
_check_purge_line(sa); _slicer_t0_changes_nothing(sa)

# 5b: nozzle holds T1, file wants T2 -> unload T1 (cut+retract), load T2, ACE purge + poop (NO extra prime), purge line
sb = _start(ace_current=1, nozzle=True, detect=2)
i_un, i_ld = sb.trace.index("ACE: unload T1 (cut tip + retract)"), sb.trace.index("ACE: load T2 to the nozzle")
assert i_un < i_ld < sb.trace.index("G1 X95 E17 F500"), sb.trace
assert "G1 E72.00 F300" not in sb.trace, "ACE zaten purge etti: ikinci prime olmamalı"
# the ACE purge is the only chute extrusion: 70 mm (topped up to the 80 mm of a print start, minus the 10 mm the load already pushed),
# cooled with the part fan at 100 % and thrown (FLUSH_POOP), fan on while the poop cools
i_pl_b = sb.trace.index("echo: Purge line")
_purged = sum(float(re.match(r"G1 E([0-9.]+) F", l).group(1)) for l in sb.trace[i_ld:i_pl_b] if re.match(r"G1 E[0-9.]+ F", l) and "X" not in l)
assert abs(_purged - 70.0) < 0.01, (_purged, sb.trace[i_ld:i_pl_b])
assert sb.trace.index("M106 S255", i_ld) < sb.trace.index("G1 X250 F1200.0", i_ld), sb.trace
assert sb.state["gcode_macro _PAUSE_RESUME_STATE"]["startup_purged"] == 0, "start sonunda sıfırlanmış olmalı"
_check_purge_line(sb); _slicer_t0_changes_nothing(sb, 2)

# 5c: ace_current_index == -1 but the nozzle sensor sees filament. The Kobra 3 has NO path (RDM) sensor, so the slot the
#     filament came from cannot be proven: the driver pulls it out, then the start STOPS (heaters off, no load, no purge line).
sc = _start(ace_current=-1, nozzle=True, detect=2, stops=True)
assert any("UNKNOWN filament in the nozzle" in l and "STOPS" in l for l in sc.trace), sc.trace
assert "ACE: unknown filament in the nozzle -> cut, retract, try the slots (feed assist first), unload" in sc.trace, sc.trace
assert not any(l.startswith("ACE: load") for l in sc.trace) and "G1 E72.00 F300" not in sc.trace, sc.trace
assert sc.trace[-3:] == ["M104 S0", "M140 S0", "M106 S0"] and "could not be verified" in sc.stopped, sc.trace[-5:]
assert sc.ace.current == -1 and not sc.ace.nozzle
# the same start after the user checked the tube (state -1, nozzle empty) is case 5d and goes through
# with a path sensor the driver can prove the tube is clear: unload, load, purge, purge line
sc2 = _start(ace_current=-1, nozzle=True, detect=2, ace_has_rdm=True)
assert sc2.trace.index("ACE: unknown filament in the nozzle -> cut, retract, try the slots (feed assist first), unload") < sc2.trace.index("ACE: load T2 to the nozzle") < sc2.trace.index("G1 X95 E17 F500"), sc2.trace
_check_purge_line(sc2)

# 5d: nothing recorded, nozzle empty -> load directly, ACE purge + poop, purge line
sd = _start(ace_current=-1, nozzle=False, detect=2)
assert not any("unload" in l or "unknown filament" in l for l in sd.trace if l.startswith("ACE:")), sd.trace
assert "ACE: load T2 to the nozzle" in sd.trace and "G1 E72.00 F300" not in sd.trace, sd.trace
_check_purge_line(sd)

# file without any T command: screen tool map routes T0 -> T3 (nothing loaded) / keep the loaded tool when no map
se = _start(ace_current=-1, nozzle=False, detect=-1, tool_map={"0": 3})
assert "ACE: T0 -> T3" in se.trace and "ACE: load T3 to the nozzle" in se.trace, se.trace
_check_purge_line(se)
# empty map, no T in the file, T1 loaded: T0 goes to the driver, ACE auto map (it prefers the loaded tool when the material fits) keeps T1
sf = _start(ace_current=1, nozzle=True, detect=-1, tool_map={}, auto_map={0: 1})
assert "ACE: T0 -> T1" in sf.trace and "ACE: already loaded, nothing to unload or purge" in sf.trace, sf.trace
assert not any(l.startswith("ACE: load") or l.startswith("ACE: unload") for l in sf.trace), sf.trace
assert "G1 E72.00 F300" in sf.trace
_check_purge_line(sf)
# the same file, but the auto map picks another slot for the material: that slot is loaded (wrong filament never printed)
sf2 = _start(ace_current=1, nozzle=True, detect=-1, tool_map={}, auto_map={0: 3})
assert "ACE: T0 -> T3" in sf2.trace and "ACE: unload T1 (cut tip + retract)" in sf2.trace and "ACE: load T3 to the nozzle" in sf2.trace, sf2.trace
_check_purge_line(sf2)
# map filled without T0, file names no tool, T1 loaded: no toolchange, purge line with the loaded filament
sf3 = _start(ace_current=1, nozzle=True, detect=-1, tool_map={"2": 1})
assert not any(l.startswith("ACE: T") or l.startswith("ACE: load") or l.startswith("ACE: unload") for l in sf3.trace), sf3.trace
_check_purge_line(sf3)
# first tool not in the map, nothing loaded: stop, nothing extruded
sf4 = _start(ace_current=-1, nozzle=False, detect=3, tool_map={"2": 1}, stops=True)
assert "T3 is not in the tool map" in sf4.stopped and not any(re.match(r"G1 E\d", l) for l in sf4.trace), sf4.trace
assert sf4.trace[-3:] == ["M104 S0", "M140 S0", "M106 S0"] or "M104 S0" in sf4.trace, sf4.trace[-6:]

# no ACE (external spool): prime + poop, purge line, no ACE traffic at all
sg = _start(ace_on=False, g9111_params={"PRIME": "25"})
assert not any(l.startswith("ACE") or re.fullmatch(r"T\d+", l) for l in sg.trace), sg.trace
assert "G1 E22.50 F300" in sg.trace and sg.trace.index("G1 E22.50 F300") < sg.trace.index("G1 X95 E17 F500"), sg.trace
_check_purge_line(sg)
sg0 = _start(ace_on=False, g9111_params={"PRIME": "0"})
assert "G1 E72.00 F300" not in sg0.trace
_check_purge_line(sg0)

# ACE connected in the config but unplugged (external_spool_mode): behaves like no ACE, purge line still comes
sh = _start(ace_on=True, ace_current=-1, nozzle=False, detect=1, external_spool_mode=True)
assert not any(l.startswith("ACE: T") for l in sh.trace), sh.trace
assert "G1 E72.00 F300" in sh.trace
_check_purge_line(sh)


# =============================================================================================
# Calibration macros: names + parameters are the contract with the touchscreen (kobra-screen calibration.py)
#   OK_FULL_CALIBRATION [PID_NOZZLE=0|1] [PID_BED=0|1] [ZOFFSET=0|1] [MESH=0|1] [SHAPER=0|1]
#   OK_CAL_PID_NOZZLE, OK_CAL_PID_BED, OK_CAL_ZOFFSET, OK_CAL_MESH, OK_CAL_SHAPER, OK_CAL_FLOW
# =============================================================================================
for name in ("OK_FULL_CALIBRATION", "OK_CAL_PID_NOZZLE", "OK_CAL_PID_BED", "OK_CAL_ZOFFSET", "OK_CAL_MESH", "OK_CAL_SHAPER", "OK_CAL_FLOW"):
    assert name in _MACRO_ORIG, f"{name} tanımlı değil (ekran bu makroyu çağırıyor)"
    assert not re.search(r"[A-Za-z]\d", name), name

def _cal_state(**kw):
    st = make_printer(**kw)
    for macro, orig in _MACRO_ORIG.items():
        sec = "gcode_macro " + orig
        cur = st.setdefault(sec, _Obj({}))
        for opt, val in cp.items(sec):
            if opt.startswith("variable_") and opt[len("variable_"):] not in cur:
                cur[opt[len("variable_"):]] = ast.literal_eval(val)
    return st

def _cal(name, params=None, **kw):
    return render_macro(name, _cal_state(**kw), params or {})[0]

def _refused(name, params=None, text="", **kw):
    try:
        render_macro(name, _cal_state(**kw), params or {})
    except MacroError as exc:
        assert text in str(exc), (name, str(exc))
        return
    raise AssertionError(f"{name} reddetmeliydi: {kw} {params}")

def _sim_refused(name, text, **kw):
    """Run the macro the Klipper way (the guard is its own macro): the run must stop with an error and no heater/motion line."""
    sim = _Sim(_cal_state(**kw), _FakeAce())
    try:
        sim.run_macro(name, {})
    except MacroError as exc:
        assert text in str(exc), (name, str(exc))
        assert not any(re.match(r"(M10[49]|M140|G28|G1 |PID_CALIBRATE|SHAPER_CALIBRATE|BED_MESH_CALIBRATE|LEVIQ_AUTO)", l) for l in sim.trace), (name, sim.trace)
        return
    raise AssertionError(f"{name} reddetmeliydi: {kw}")

# guard: no calibration during a print / a pause, LeviQ3 steps need [leviq3], the flow tower needs filament
_cal("_OK_CAL_GUARD")
for ps in ("printing", "paused"):
    _refused("_OK_CAL_GUARD", text="a print is running", print_state=ps)
    for name in ("OK_CAL_PID_NOZZLE", "OK_CAL_PID_BED", "OK_CAL_ZOFFSET", "OK_CAL_MESH", "OK_CAL_SHAPER", "OK_FULL_CALIBRATION"):
        pass   # the macros call _OK_CAL_GUARD first (checked below by order), a run-time refusal stops them there
_refused("_OK_CAL_GUARD", {"LEVIQ": 1}, "LeviQ3 is not installed", has_leviq3=False)
_cal("_OK_CAL_GUARD", {"LEVIQ": 1})
_refused("_OK_CAL_GUARD", {"FILAMENT": 1}, "no filament", nozzle_filament=False)
_refused("_OK_CAL_GUARD", {"FILAMENT": 1}, "no filament")
_cal("_OK_CAL_GUARD", {"FILAMENT": 1}, nozzle_filament=True)
for name, extra in (("OK_CAL_PID_NOZZLE", {}), ("OK_CAL_PID_BED", {}), ("OK_CAL_ZOFFSET", {}), ("OK_CAL_MESH", {}), ("OK_CAL_SHAPER", {}), ("OK_CAL_FLOW", {}), ("OK_FULL_CALIBRATION", {})):
    lines = _cal(name, extra, nozzle_filament=True)
    guards = [i for i, l in enumerate(lines) if l.startswith("_OK_CAL_GUARD")]
    assert guards and guards[0] < min([i for i, l in enumerate(lines) if re.match(r"(M10[49]|M140|G28|PID_CALIBRATE|MOVE_HEAT_POS|OK_CAL_)", l)] or [10**6]), (name, lines[:6])

# nozzle PID: park over the chute, fan as asked (default off), PID_CALIBRATE, one finish step
pn = _cal("OK_CAL_PID_NOZZLE")
assert [l for l in pn if l.startswith(("MOVE_HEAT_POS", "M106", "PID_CALIBRATE", "_OK_CAL_FINISH", "M104", "M140"))] == ["MOVE_HEAT_POS", "M106 S0", "PID_CALIBRATE HEATER=extruder TARGET=220", "_OK_CAL_FINISH SAVE=1 KEEP_WARM=0"], pn
pn2 = _cal("OK_CAL_PID_NOZZLE", {"TEMP": 250, "FAN": 50, "SAVE": 0, "KEEP_WARM": 1})
assert "PID_CALIBRATE HEATER=extruder TARGET=250" in pn2 and "M106 S128" in pn2 and "_OK_CAL_FINISH SAVE=0 KEEP_WARM=1" in pn2, pn2
_refused("OK_CAL_PID_NOZZLE", {"TEMP": 120}, "outside")
_refused("OK_CAL_PID_NOZZLE", {"TEMP": 400}, "outside")
# bed PID: no motion at all
pb = _cal("OK_CAL_PID_BED", {"TEMP": 70})
assert [l for l in pb if not l.startswith(("RESPOND", "_OK_CAL_GUARD"))] == ["PID_CALIBRATE HEATER=heater_bed TARGET=70", "_OK_CAL_FINISH SAVE=1 KEEP_WARM=0"], pb
_refused("OK_CAL_PID_BED", {"TEMP": 150}, "outside")
# clean nozzle helper: same order as G9111 (wipe temperature over the chute -> hot retract -> wipe -> cool to probe temp -> bed -> mesh off)
cn = _cal("_OK_CAL_CLEAN_NOZZLE", {"BED": 60})
order = ["M106 S0", "M104 S173.0", "M140 S60.0", "MOVE_HEAT_POS", "TEMPERATURE_WAIT SENSOR=extruder MINIMUM=170.0", "_OK_RETRACT_IF_HOT LENGTH=3.0",
         "NOZZLE_WIPE_SEQUENCE", "M106 S255", "M104 S140.0", "TEMPERATURE_WAIT SENSOR=extruder MAXIMUM=142.0", "M106 S0",
         "TEMPERATURE_WAIT SENSOR=heater_bed MINIMUM=58.0", "BED_MESH_CLEAR"]
assert [l for l in cn if l in order] == order, cn
# Z-offset: forced LeviQ3 measurement, saved as pending, parked over the chute afterwards
zo = _cal("OK_CAL_ZOFFSET")
assert [l for l in zo if not l.startswith("RESPOND")] == ["_OK_CAL_GUARD LEVIQ=1", "_OK_CAL_CLEAN_NOZZLE BED=60.0", "LEVIQ_AUTO_ZOFFSET FORCE=1 IS_SAVE=1", "MOVE_HEAT_POS", "_OK_CAL_ZOFFSET_REPORT BEFORE=none", "_OK_CAL_FINISH SAVE=1 KEEP_WARM=0"], zo
# the pending z_offset before the run is handed to the report (it is judged against it)
zo_b = _cal("OK_CAL_ZOFFSET", pending_items={"probe_ks1": {"z_offset": "-0.037"}})
assert "_OK_CAL_ZOFFSET_REPORT BEFORE=-0.037" in zo_b, zo_b
def _zrep(before, items):
    return [l for l in _cal("_OK_CAL_ZOFFSET_REPORT", {"BEFORE": before}, pending_items=items) if l.startswith("RESPOND")][0]
assert "no new Z-offset was offered" in _zrep("none", {}) and "pending" not in _zrep("none", {}).split("offered")[0]   # LeviQ3 kept the old value ("readings disagree")
assert "no new Z-offset was offered" in _zrep("none", {"bed_mesh default": {"x": "1"}})
assert "new Z-offset -0.081 is pending (was -0.037)" in _zrep("-0.037", {"probe_ks1": {"z_offset": "-0.081"}})
assert "new Z-offset -0.081 is pending (was none)" in _zrep("none", {"probe": {"z_offset": "-0.081"}})
assert "same value as before the run" in _zrep("-0.037", {"probe_ks1": {"z_offset": "-0.037"}})
_sim_refused("OK_CAL_ZOFFSET", "LeviQ3 is not installed", has_leviq3=False)
# mesh: FULL mesh (never ADAPTIVE), profile 'default', clean nozzle + Z home first (or reuse the cool clean nozzle of the Z-offset step)
me = _cal("OK_CAL_MESH")
assert "BED_MESH_CALIBRATE PROFILE=default" in me and not any("ADAPTIVE" in l for l in me), me
assert me.index("_OK_CAL_CLEAN_NOZZLE BED=60.0") < me.index("G28 Z") < me.index("BED_MESH_CALIBRATE PROFILE=default") < me.index("_OK_CAL_FINISH SAVE=1 KEEP_WARM=0"), me
me_reuse = _cal("OK_CAL_MESH", {"CLEAN": 0, "SAVE": 0, "KEEP_WARM": 1}, cur_temp=140.0)
assert "_OK_CAL_CLEAN_NOZZLE BED=60.0" not in me_reuse and "G28 Z" not in me_reuse and "BED_MESH_CLEAR" in me_reuse, me_reuse
assert me_reuse.index("M140 S60.0") < me_reuse.index("TEMPERATURE_WAIT SENSOR=heater_bed MINIMUM=58.0") < me_reuse.index("BED_MESH_CALIBRATE PROFILE=default"), me_reuse
me_hot = _cal("OK_CAL_MESH", {"CLEAN": 0}, cur_temp=200.0)   # a hot nozzle is never probed: it is cleaned and cooled anyway
assert "_OK_CAL_CLEAN_NOZZLE BED=60.0" in me_hot, me_hot
# shaper: accelerometer check BEFORE anything shakes; homes only if needed; refuses without resonance_tester
sh = _cal("OK_CAL_SHAPER", homed_axes="xyz")
assert "G28" not in sh and sh.index("MEASURE_AXES_NOISE") < sh.index("SHAPER_CALIBRATE") < sh.index("_OK_CAL_FINISH SAVE=1"), sh
assert _cal("OK_CAL_SHAPER", homed_axes="").index("G28") < _cal("OK_CAL_SHAPER", homed_axes="").index("MEASURE_AXES_NOISE")
_refused("OK_CAL_SHAPER", {}, "resonance_tester", has_resonance=False)
# finish: ONE SAVE_CONFIG, only when something is pending and SAVE=1, heaters off before it
fin = _cal("_OK_CAL_FINISH", {"SAVE": 1, "KEEP_WARM": 0}, save_pending=True)
assert fin.count("SAVE_CONFIG") == 1 and fin.index("M104 S0") < fin.index("M140 S0") < fin.index("SAVE_CONFIG"), fin
assert "SAVE_CONFIG" not in _cal("_OK_CAL_FINISH", {"SAVE": 1}, save_pending=False)
assert "SAVE_CONFIG" not in _cal("_OK_CAL_FINISH", {"SAVE": 0}, save_pending=True)
keep = _cal("_OK_CAL_FINISH", {"SAVE": 0, "KEEP_WARM": 1}, save_pending=True)
assert "M104 S0" not in keep and "M140 S0" not in keep and "M106 S0" in keep, keep

# full calibration: all five steps in the screen's order, never saving in between, KEEP_WARM until the end, one finish
full = _cal("OK_FULL_CALIBRATION")
steps = [l for l in full if l.startswith(("OK_CAL_", "_OK_CAL_FINISH"))]
assert steps == ["OK_CAL_PID_NOZZLE TEMP=220.0 SAVE=0 KEEP_WARM=1", "OK_CAL_PID_BED TEMP=60.0 SAVE=0 KEEP_WARM=1",
                 "OK_CAL_ZOFFSET BED=60.0 SAVE=0 KEEP_WARM=1", "OK_CAL_MESH BED=60.0 CLEAN=0 SAVE=0 KEEP_WARM=1",
                 "OK_CAL_SHAPER SAVE=0", "_OK_CAL_FINISH SAVE=1 KEEP_WARM=0"], steps
assert not any(l == "SAVE_CONFIG" for l in full)
sel = _cal("OK_FULL_CALIBRATION", {"PID_NOZZLE": 0, "PID_BED": 0, "ZOFFSET": 0, "MESH": 1, "SHAPER": 0, "BED_TEMP": 80, "SAVE": 0})
assert [l for l in sel if l.startswith(("OK_CAL_", "_OK_CAL_FINISH"))] == ["OK_CAL_MESH BED=80.0 CLEAN=1 SAVE=0 KEEP_WARM=1", "_OK_CAL_FINISH SAVE=0 KEEP_WARM=0"], sel
none = _cal("OK_FULL_CALIBRATION", {"PID_NOZZLE": 0, "PID_BED": 0, "ZOFFSET": 0, "MESH": 0, "SHAPER": 0})
assert not any(l.startswith(("OK_CAL_", "_OK_CAL_FINISH", "SAVE_CONFIG")) for l in none), none
for flag in ("PID_NOZZLE", "PID_BED", "ZOFFSET", "MESH", "SHAPER"):
    off = {f: (0 if f == flag else 1) for f in ("PID_NOZZLE", "PID_BED", "ZOFFSET", "MESH", "SHAPER")}
    steps_off = [l.split()[0] for l in _cal("OK_FULL_CALIBRATION", off) if l.startswith("OK_CAL_")]
    assert ("OK_CAL_" + flag) not in steps_off and len(steps_off) == 4, (flag, steps_off)
for _name in ("OK_FULL_CALIBRATION", "OK_CAL_PID_NOZZLE", "OK_CAL_PID_BED", "OK_CAL_ZOFFSET", "OK_CAL_MESH", "OK_CAL_SHAPER", "OK_CAL_FLOW"):
    for _ps in ("printing", "paused"):
        _sim_refused(_name, "a print is running", print_state=_ps, nozzle_filament=True)

# executed whole (Klipper way): the pending flag appears while the steps run, SAVE_CONFIG runs once, at the very end
def _full_run(params):
    st = _cal_state(save_pending=False)
    sim = _Sim(st, _FakeAce())
    orig_exec = sim.exec_line
    def exec_line(line):
        orig_exec(line)
        if klipper_cmd(line) in ("PID_CALIBRATE", "LEVIQ_AUTO_ZOFFSET", "BED_MESH_CALIBRATE", "SHAPER_CALIBRATE"):
            st["configfile"]["save_config_pending"] = True
    sim.exec_line = exec_line
    sim.run_macro("OK_FULL_CALIBRATION", params)
    return sim.trace
tr = _full_run({})
assert tr.count("SAVE_CONFIG") == 1 and tr[-1] == "SAVE_CONFIG", tr[-6:]
assert tr.index("M104 S0") < tr.index("SAVE_CONFIG") and tr.index("M140 S0") < tr.index("SAVE_CONFIG"), tr[-8:]
assert [l for l in tr if l.startswith(("PID_CALIBRATE", "LEVIQ_AUTO", "BED_MESH_CALIBRATE", "SHAPER_CALIBRATE", "MEASURE_AXES"))] == [
    "PID_CALIBRATE HEATER=extruder TARGET=220", "PID_CALIBRATE HEATER=heater_bed TARGET=60", "LEVIQ_AUTO_ZOFFSET FORCE=1 IS_SAVE=1",
    "BED_MESH_CALIBRATE PROFILE=default", "MEASURE_AXES_NOISE", "SHAPER_CALIBRATE"], tr
assert sum(1 for l in tr if l == "NOZZLE_WIPE_SEQUENCE") == 1, "tam kalibrasyonda nozul bir kez silinir (mesh adımı Z-offset'in temiz nozulunu kullanır)"
assert max(i for i, l in enumerate(tr) if l.startswith("M104 S0")) < tr.index("SAVE_CONFIG")
tr_one = _full_run({"SAVE": 0})
assert "SAVE_CONFIG" not in tr_one

# flow: a pressure advance tower, refused without filament, PA / acceleration / extruder state always put back, nothing leaks into the next print
fl = _cal("OK_CAL_FLOW", nozzle_filament=True)
_sim_refused("OK_CAL_FLOW", "no filament", nozzle_filament=False)
_refused("OK_CAL_FLOW", {"HEIGHT": 5}, "outside", nozzle_filament=True)
_refused("OK_CAL_FLOW", {"TEMP": 100}, "outside", nozzle_filament=True)
pa = [float(re.search(r"ADVANCE=([0-9.]+)", l).group(1)) for l in fl if l.startswith("SET_PRESSURE_ADVANCE") and "SMOOTH_TIME=0.04" in l]
assert pa[0] < 0.001 and abs(pa[-1] - 0.075 * 149 * 0.2 / 30) < 1e-6, (pa[:3], pa[-3:])   # tower values only: the old PA comes back via OK_CAL_FLOW_RESTORE
assert pa == sorted(pa) and len(pa) == 149, len(pa)
# K6: the old values are remembered BEFORE the first change, and put back by the restore macro (also callable after an error)
sv = [i for i, l in enumerate(fl) if l.startswith("SET_GCODE_VARIABLE MACRO=OK_CAL_FLOW VARIABLE=saved_")]
assert len(sv) == 5 and fl[sv[-1]].endswith("VARIABLE=saved_valid VALUE=1") and sv[-1] < fl.index("G1 Z0.2 F600") and sv[-1] < min(i for i, l in enumerate(fl) if l.startswith("SET_PRESSURE_ADVANCE")), sv
# a tower that stopped half way (saved_valid=1) keeps the real originals: the tower's own values are never saved as "originals"
_stuck = _cal_state(nozzle_filament=True)
_stuck["gcode_macro OK_CAL_FLOW"]["saved_valid"] = 1
_stuck_lines, _ = render_macro("OK_CAL_FLOW", _stuck, {})
assert not any(l.startswith("SET_GCODE_VARIABLE MACRO=OK_CAL_FLOW VARIABLE=saved_") for l in _stuck_lines) and any("not restored" in l for l in _stuck_lines), _stuck_lines[:12]
# LeviQ3 thermal Z offset at the tower temperature, like G9111, before the prime / first layer; skipped without LeviQ3
assert "LEVIQ_TEMP_OFFSET TEMP=220.0" in fl and fl.index("TEMPERATURE_WAIT SENSOR=extruder MINIMUM=218.0") < fl.index("LEVIQ_TEMP_OFFSET TEMP=220.0") < fl.index("_OK_START_POST_PRIME PRIME=80"), fl[:40]
assert not any(l.startswith("LEVIQ_TEMP_OFFSET") for l in _cal("OK_CAL_FLOW", nozzle_filament=True, has_leviq3=False))
assert "LEVIQ_TEMP_OFFSET TEMP=245.0" in _cal("OK_CAL_FLOW", {"TEMP": 245}, nozzle_filament=True)
assert "SET_GCODE_VARIABLE MACRO=OK_CAL_FLOW VARIABLE=saved_pa VALUE=0.0200" in fl and "SET_GCODE_VARIABLE MACRO=OK_CAL_FLOW VARIABLE=saved_accel VALUE=20000.0" in fl, fl[:60]
assert fl.count("OK_CAL_FLOW_RESTORE") == 1 and fl.index("OK_CAL_FLOW_RESTORE") > fl.index("G1 E-1 F1800")
_st = _cal_state()
_st["gcode_macro OK_CAL_FLOW"].update({"saved_valid": 1, "saved_pa": 0.051, "saved_smooth": 0.04, "saved_accel": 10000.0, "saved_scv": 9.0})
rs, _ = render_macro("OK_CAL_FLOW_RESTORE", _st, {})
assert "SET_PRESSURE_ADVANCE ADVANCE=0.0510 SMOOTH_TIME=0.0400" in rs and "SET_VELOCITY_LIMIT ACCEL=10000 SQUARE_CORNER_VELOCITY=9.00" in rs and "M106 S0" in rs, rs
assert "SET_GCODE_VARIABLE MACRO=OK_CAL_FLOW VARIABLE=saved_valid VALUE=0" in rs
rs0 = _cal("OK_CAL_FLOW_RESTORE")
assert not any(l.startswith(("SET_PRESSURE_ADVANCE", "SET_VELOCITY_LIMIT")) for l in rs0) and "M106 S0" in rs0, rs0
# executed whole: PA / accel are back at the end, and the saved flag is cleared
_fsim = _Sim(_cal_state(nozzle_filament=True), _FakeAce(2, True))
_fsim.run_macro("OK_CAL_FLOW")
_pa_last = [l for l in _fsim.trace if l.startswith("SET_PRESSURE_ADVANCE")][-1]
assert _pa_last == "SET_PRESSURE_ADVANCE ADVANCE=0.0200 SMOOTH_TIME=0.0400", _pa_last
assert [l for l in _fsim.trace if l.startswith("SET_VELOCITY_LIMIT")][-1] == "SET_VELOCITY_LIMIT ACCEL=20000 SQUARE_CORNER_VELOCITY=20.00"
assert _fsim.state["gcode_macro OK_CAL_FLOW"]["saved_valid"] == 0
zs = [float(re.match(r"G1 Z([0-9.]+) F600", l).group(1)) for l in fl if re.match(r"G1 Z[0-9.]+ F600", l)]
assert zs[0] == 0.2 and zs[-1] == 30.0 and all(abs(b - a - 0.2) < 1e-6 for a, b in zip(zs[:-1], zs[1:])), (zs[:3], zs[-3:])
assert fl.index("SET_VELOCITY_LIMIT ACCEL=500 SQUARE_CORNER_VELOCITY=1") < fl.index("G1 Z0.2 F600"), fl[-14:]
assert fl.index("_OK_START_POST_PRIME PRIME=80") < fl.index("UNDERLINE REPRIME=3 ADAPTIVE=0") < fl.index("G1 Z0.2 F600"), "prime + fixed purge line before the tower"
assert fl.index("TEMPERATURE_WAIT SENSOR=extruder MINIMUM=218.0") < fl.index("_OK_START_POST_PRIME PRIME=80"), "heat first, then prime"
ex = [l for l in fl if re.match(r"G1 X\d+ Y\d+ E", l)]
assert len(ex) == 4 * 150 and all(re.search(r"X(107|147) Y(107|147)", l) for l in ex), len(ex)   # stays inside the bed, 40 mm square
assert fl[-1].startswith("RESPOND") and "tower done" in fl[-1] and "SET_PRESSURE_ADVANCE ADVANCE=<PA>" in fl[-1] and "PA = H x 0.00250" in fl[-1], fl[-1]
assert fl.index("M104 S0") > fl.index("G1 E-1 F1800") and "M140 S0" in fl and fl.count("M106 S0") >= 1, fl[-12:]
assert "M106 S255" in fl and fl.index("M106 S255") > fl.index("G1 Z0.2 F600"), "part fan comes on after the first layers"
fl2 = _cal("OK_CAL_FLOW", {"HEIGHT": 20, "PA_MAX": 0.05, "FAN": 0}, nozzle_filament=True)
assert len([l for l in fl2 if l.startswith("SET_PRESSURE_ADVANCE") and "SMOOTH_TIME=0.04" in l]) == 99 and "M106 S0" in fl2 and "M106 S255" not in fl2


# =============================================================================================
# Manual PAUSE -> RESUME: the filament tip must be back at "primed" when the print goes on (no under-extrusion),
# whether the resume purges (relief E-1 at the end of a purge chunk) or not (PURGE=0: only the pause retract).
# A tiny tip model: tip == 0 is primed; retracts move it back, extruding refills it and the excess leaves the nozzle.
# =============================================================================================
def _tip_after(trace):
    tip = 0.0
    for l in trace:
        m = re.match(r"G1 E(-?[0-9.]+) F", l)
        if m:
            v = float(m.group(1))
            tip = min(0.0, tip + v) if v > 0 else tip + v
    return tip

def _pause_resume(resume_params=None, pause_hot=True, resume_hot=True, **kw):
    st = _cal_state(curz=30.0, curx=120.0, cury=85.0, can_extrude=pause_hot, **kw)
    sim = _Sim(st, _FakeAce())
    sim.run_macro("PAUSE", {})
    st["pause_resume"]["is_paused"] = 1
    st["extruder"]["can_extrude"] = resume_hot      # RESUME heats first
    st["gcode_macro RESUME"]["etemp"] = 220 if resume_hot else 0
    sim.run_macro("RESUME", resume_params or {})
    return sim.trace

rt = _pause_resume(ace_on=False)
assert "G1 E-2.00 F1800" in rt and _tip_after(rt) == 0.0, (_tip_after(rt), [l for l in rt if l.startswith("G1 E")])
assert rt.index("BASE_RESUME VELOCITY=50.0") < rt.index("G1 E1.00 F1800"), "re-prime at the part, after BASE_RESUME lowered the nozzle"
rt0 = _pause_resume({"PURGE": 0}, ace_on=False)
assert "G1 E2.00 F1800" in rt0 and _tip_after(rt0) == 0.0, [l for l in rt0 if l.startswith("G1 E")]
rtc = _pause_resume(ace_on=False, pause_hot=False)       # cold at pause: nothing was retracted, only the purge relief comes back
assert "G1 E-2.00 F1800" not in rtc and _tip_after(rtc) == 0.0, [l for l in rtc if l.startswith("G1 E")]
rta = _pause_resume(ace_on=True)
assert _tip_after(rta) == 0.0, [l for l in rta if l.startswith("G1 E")]
# a second pause/resume does not inherit the first one's deficit
st2 = _cal_state(curz=30.0)
sim2 = _Sim(st2, _FakeAce())
sim2.run_macro("_OK_RESUME_REPRIME")
assert not any(l.startswith("G1 E") for l in sim2.trace) and st2["gcode_macro _PAUSE_RESUME_STATE"]["resume_deficit"] == 0

# =============================================================================================
# Startup fixes F1-F10 verification
# =============================================================================================

# --- F1: wipe & print temperature wait thresholds (>= min_extrude_temp when target >= min_extrude_temp) + EXTRUDERTEMP abort ---
g9_f1_def, _ = render_macro("G9111", make_printer(ace_on=False, min_extrude_temp=170), {"BEDTEMP": "60", "EXTRUDERTEMP": "220"})
assert "TEMPERATURE_WAIT SENSOR=extruder MINIMUM=170.0" in g9_f1_def, g9_f1_def
assert "TEMPERATURE_WAIT SENSOR=extruder MINIMUM=168.0" not in g9_f1_def, g9_f1_def
assert "TEMPERATURE_WAIT SENSOR=extruder MINIMUM=218.0 MAXIMUM=225.0" in g9_f1_def, g9_f1_def

# WIPETEMP=175 -> 173; WIPETEMP=171 -> 170; WIPETEMP=150 (< min_ext) -> 148 (retract skipped cleanly by _OK_RETRACT_IF_HOT)
g9_f1_175, _ = render_macro("G9111", make_printer(ace_on=False, min_extrude_temp=170), {"BEDTEMP": "60", "EXTRUDERTEMP": "220", "WIPETEMP": "175"})
assert "TEMPERATURE_WAIT SENSOR=extruder MINIMUM=173.0" in g9_f1_175, g9_f1_175
assert "M104 S175.0" in g9_f1_175, g9_f1_175
assert "M104 S173.0" in g9_f1_def and "M104 S170.0" not in g9_f1_def, g9_f1_def
g9_f1_171, _ = render_macro("G9111", make_printer(ace_on=False, min_extrude_temp=170), {"BEDTEMP": "60", "EXTRUDERTEMP": "171", "WIPETEMP": "171"})
assert "TEMPERATURE_WAIT SENSOR=extruder MINIMUM=170.0" in g9_f1_171 and "TEMPERATURE_WAIT SENSOR=extruder MINIMUM=170.0 MAXIMUM=176.0" in g9_f1_171, g9_f1_171
assert "M104 S173.0" in g9_f1_171, g9_f1_171
g9_f1_170, _ = render_macro("G9111", make_printer(ace_on=False, min_extrude_temp=170), {"BEDTEMP": "60", "EXTRUDERTEMP": "170"})
assert "TEMPERATURE_WAIT SENSOR=extruder MINIMUM=170.0" in g9_f1_170 and "TEMPERATURE_WAIT SENSOR=extruder MINIMUM=170.0 MAXIMUM=175.0" in g9_f1_170, g9_f1_170
g9_f1_low_wipe, _ = render_macro("G9111", make_printer(ace_on=False, min_extrude_temp=170), {"BEDTEMP": "60", "EXTRUDERTEMP": "200", "WIPETEMP": "150"})
assert "TEMPERATURE_WAIT SENSOR=extruder MINIMUM=148.0" in g9_f1_low_wipe and "_OK_RETRACT_IF_HOT LENGTH=3.0" in g9_f1_low_wipe, g9_f1_low_wipe
assert "M104 S150.0" in g9_f1_low_wipe, g9_f1_low_wipe
rih_cold, _ = render_macro("_OK_RETRACT_IF_HOT", make_printer(can_extrude=False), {"LENGTH": 3})
assert any("retract skipped" in l for l in rih_cold) and not any(l.startswith("G1 E") for l in rih_cold), rih_cold
# Custom min_extrude_temp=180 respected
g9_f1_180, _ = render_macro("G9111", make_printer(ace_on=False, min_extrude_temp=180), {"BEDTEMP": "60", "EXTRUDERTEMP": "180", "WIPETEMP": "180"})
assert "TEMPERATURE_WAIT SENSOR=extruder MINIMUM=180.0" in g9_f1_180 and "TEMPERATURE_WAIT SENSOR=extruder MINIMUM=180.0 MAXIMUM=185.0" in g9_f1_180, g9_f1_180
# EXTRUDERTEMP < min_extrude_temp aborts immediately without heating or moving
g9_f1_abort, _ = render_macro("G9111", make_printer(ace_on=False, min_extrude_temp=170), {"BEDTEMP": "60", "EXTRUDERTEMP": "165"})
assert any(l.startswith("_OK_START_ABORT MSG=") and "min_extrude_temp" in l for l in g9_f1_abort), g9_f1_abort
assert not any(re.match(r"(M109|M104 S(?!0\b)|M140 S(?!0\b)|G28|MOVE_HEAT_POS|G1 |NOZZLE_WIPE)", l) for l in g9_f1_abort), g9_f1_abort
assert g9_f1_abort.index("M104 S0") < g9_f1_abort.index([l for l in g9_f1_abort if l.startswith("_OK_START_ABORT")][0]) and "M140 S0" in g9_f1_abort, g9_f1_abort
s_f1_abort = _start(ace_on=False, g9111_params={"BEDTEMP": "60", "EXTRUDERTEMP": "160"}, stops=True)
assert "min_extrude_temp" in s_f1_abort.stopped
assert not any(re.match(r"(M109|M104 S(?!0\b)|M140 S(?!0\b)|G28|G1 )", l) for l in s_f1_abort.trace), s_f1_abort.trace

# --- F2: M106 S0 right after cancelling ok_cooldown_fan_off ---
i_cd = g9_f1_def.index("UPDATE_DELAYED_GCODE ID=ok_cooldown_fan_off DURATION=0")
assert g9_f1_def[i_cd + 1] == "M106 S0", g9_f1_def[:i_cd + 5]

# --- F3 + F4: Homing sequence, pre-G28 hot nozzle cooling, clean Z when home_z=0 & unhomed, skip 140C cool when no Z/mesh ---
# Unhomed + cold nozzle (25C): M104 S140 + M140 S60 -> no pre-G28 cool -> G28 -> MOVE_HEAT_POS -> M104 S173 (3C above the 170 wait so can_extrude stays true) -> wait 170 -> retract -> wipe
g9_uh_cold, _ = render_macro("G9111", make_printer(ace_on=False, homed_axes="", cur_temp=25.0), {"BEDTEMP": "60", "EXTRUDERTEMP": "220"})
assert g9_uh_cold.index("M104 S140.0") < g9_uh_cold.index("G28") < g9_uh_cold.index("MOVE_HEAT_POS") < g9_uh_cold.index("M104 S173.0") < g9_uh_cold.index("TEMPERATURE_WAIT SENSOR=extruder MINIMUM=170.0") < g9_uh_cold.index("_OK_RETRACT_IF_HOT LENGTH=3.0") < g9_uh_cold.index("NOZZLE_WIPE_SEQUENCE"), g9_uh_cold
assert g9_uh_cold.index("M140 S60.0") < g9_uh_cold.index("G28"), g9_uh_cold
assert "TEMPERATURE_WAIT SENSOR=extruder MAXIMUM=150.0" not in g9_uh_cold, g9_uh_cold

# Unhomed + hot nozzle (220C > 140+10): fan 100% + TEMPERATURE_WAIT MAXIMUM=150 + fan off BEFORE G28
g9_uh_hot, _ = render_macro("G9111", make_printer(ace_on=False, homed_axes="", cur_temp=220.0), {"BEDTEMP": "60", "EXTRUDERTEMP": "220"})
i_m150 = g9_uh_hot.index("TEMPERATURE_WAIT SENSOR=extruder MAXIMUM=150.0")
assert g9_uh_hot.index("M104 S140.0") < g9_uh_hot.index("M106 S255") < i_m150 < g9_uh_hot.index("M106 S0", i_m150) < g9_uh_hot.index("G28"), g9_uh_hot

# Already homed xyz (even hot 220C): skip initial G28 and skip pre-G28 cool completely
g9_homed_hot, _ = render_macro("G9111", make_printer(ace_on=False, homed_axes="xyz", cur_temp=220.0), {"BEDTEMP": "60", "EXTRUDERTEMP": "220"})
assert "G28" not in g9_homed_hot and "G28 X Y" not in g9_homed_hot, g9_homed_hot
assert "TEMPERATURE_WAIT SENSOR=extruder MAXIMUM=150.0" not in g9_homed_hot, g9_homed_hot
assert g9_homed_hot.index("MOVE_HEAT_POS") < g9_homed_hot.index("M104 S173.0"), g9_homed_hot

# home_z=0 but Z NOT homed at start: after wipe + 140C cool + bed wait, do plain clean G28 Z (NOT LEVIQ_AUTO_ZOFFSET)
g9_hz0_uh, _ = render_macro("G9111", make_printer(ace_on=False, homed_axes="", cur_temp=25.0, home_z=0, bed_mesh=0, has_leviq3=True), {"BEDTEMP": "60", "EXTRUDERTEMP": "220"})
assert "LEVIQ_AUTO_ZOFFSET" not in g9_hz0_uh, g9_hz0_uh
assert g9_hz0_uh.index("NOZZLE_WIPE_SEQUENCE") < g9_hz0_uh.index("TEMPERATURE_WAIT SENSOR=extruder MAXIMUM=142.0") < g9_hz0_uh.index("TEMPERATURE_WAIT SENSOR=heater_bed MINIMUM=58.0") < g9_hz0_uh.index("G28 Z"), g9_hz0_uh

# home_z=0 + bed_mesh=0 + xyz homed: keep existing Z, SKIP 140C cooling, still wait for bed, go straight to print temp
g9_fast, _ = render_macro("G9111", make_printer(ace_on=False, homed_axes="xyz", home_z=0, bed_mesh=0), {"BEDTEMP": "60", "EXTRUDERTEMP": "220"})
assert "G28" not in g9_fast and "G28 Z" not in g9_fast and "LEVIQ_AUTO_ZOFFSET" not in g9_fast, g9_fast
assert "TEMPERATURE_WAIT SENSOR=extruder MAXIMUM=142.0" not in g9_fast, g9_fast
assert g9_fast.index("NOZZLE_WIPE_SEQUENCE") < g9_fast.index("TEMPERATURE_WAIT SENSOR=heater_bed MINIMUM=58.0") < g9_fast.index("M104 S220.0"), g9_fast

# home_z=0 + bed_mesh=1 + xyz homed: keep existing Z, STILL cool to 140C before BED_MESH_CALIBRATE
g9_mesh_only, _ = render_macro("G9111", make_printer(ace_on=False, homed_axes="xyz", home_z=0, bed_mesh=1), {"BEDTEMP": "60", "EXTRUDERTEMP": "220"})
assert "G28 Z" not in g9_mesh_only and "LEVIQ_AUTO_ZOFFSET" not in g9_mesh_only, g9_mesh_only
assert g9_mesh_only.index("TEMPERATURE_WAIT SENSOR=extruder MAXIMUM=142.0") < g9_mesh_only.index("BED_MESH_CALIBRATE PROFILE=adaptive ADAPTIVE=1"), g9_mesh_only

# --- F5: bed_mesh=0 profile selection based on mesh_params full-bed coverage ---
_full_mp = {"min_x": 15.0, "max_x": 240.0, "min_y": 15.0, "max_y": 235.0}
_tol_mp = {"min_x": 15.8, "max_x": 239.2, "min_y": 15.5, "max_y": 234.5}
_small_mp = {"min_x": 95.0, "max_x": 155.0, "min_y": 110.0, "max_y": 145.0}
# Small adaptive active + default exists -> loads default (NOT adaptive)
g9_m_small, _ = render_macro("G9111", make_printer(ace_on=False, bed_mesh=0, mesh_profile_name="adaptive", mesh_profiles={"adaptive": {"mesh_params": _small_mp}, "default": {"mesh_params": _full_mp}}), {"BEDTEMP": "60", "EXTRUDERTEMP": "220"})
assert "BED_MESH_PROFILE LOAD=default" in g9_m_small and "BED_MESH_PROFILE LOAD=adaptive" not in g9_m_small, g9_m_small
# Full custom profile active -> loads custom profile
g9_m_custom, _ = render_macro("G9111", make_printer(ace_on=False, bed_mesh=0, mesh_profile_name="pei_70", mesh_profiles={"pei_70": {"mesh_params": _full_mp}, "default": {"mesh_params": _full_mp}}), {"BEDTEMP": "60", "EXTRUDERTEMP": "220"})
assert "BED_MESH_PROFILE LOAD=pei_70" in g9_m_custom and "BED_MESH_PROFILE LOAD=default" not in g9_m_custom, g9_m_custom
# Full adaptive within +/-1mm tolerance -> loads adaptive
g9_m_full_ad, _ = render_macro("G9111", make_printer(ace_on=False, bed_mesh=0, mesh_profile_name="adaptive", mesh_profiles={"adaptive": {"mesh_params": _tol_mp}, "default": {"mesh_params": _full_mp}}), {"BEDTEMP": "60", "EXTRUDERTEMP": "220"})
assert "BED_MESH_PROFILE LOAD=adaptive" in g9_m_full_ad, g9_m_full_ad
# Small adaptive + NO default -> clears stale partial mesh and continues without mesh with message
g9_m_none, _ = render_macro("G9111", make_printer(ace_on=False, bed_mesh=0, home_z=0, homed_axes="xyz", mesh_profile_name="adaptive", mesh_profiles={"adaptive": {"mesh_params": _small_mp}}), {"BEDTEMP": "60", "EXTRUDERTEMP": "220"})
assert not any(l.startswith("BED_MESH_PROFILE LOAD=") for l in g9_m_none), g9_m_none
assert "BED_MESH_CLEAR" in g9_m_none and any("without bed mesh" in l for l in g9_m_none), g9_m_none
# Empty profile_name + NO default -> continues without mesh with message
g9_m_empty, _ = render_macro("G9111", make_printer(ace_on=False, bed_mesh=0, home_z=0, homed_axes="xyz", mesh_profile_name="", mesh_profiles={}), {"BEDTEMP": "60", "EXTRUDERTEMP": "220"})
assert not any(l.startswith("BED_MESH_PROFILE LOAD=") for l in g9_m_empty) and any("without bed mesh" in l for l in g9_m_empty), g9_m_empty

# --- F5b: the wipe puts back only a STORED mesh. An adaptive mesh of a file with objects lives in memory under a
# made-up name ("adaptive-<id>"); loading that name raises "Unknown profile" and stops the next print start ---
def _wipe_mesh(name, profiles):
    out, _ = render_macro("NOZZLE_WIPE_SEQUENCE", make_printer(mesh_profile_name=name, mesh_profiles=profiles))
    assert out.count("BED_MESH_CLEAR") == 1 and out.index("BED_MESH_CLEAR") < next(i for i, l in enumerate(out) if l.startswith("_OK_WIPE_SCRUB")), out
    assert out[-1].startswith("RESTORE_GCODE_STATE NAME=wipe_nozzle_state"), out
    return [l for l in out if l.startswith("BED_MESH_PROFILE")], [l for l in out if "not stored" in l]
assert _wipe_mesh("adaptive-7F3A10", {"default": {}, "adaptive": {}})[0] == [], "kaydedilmemiş uyarlamalı mesh yüklenmeye çalışılıyor"
assert len(_wipe_mesh("adaptive-7F3A10", {"default": {}})[1]) == 1
assert _wipe_mesh("adaptive-7F3A10", {})[0] == []
for _n in ("default", "adaptive", "pei_70"):
    assert _wipe_mesh(_n, {"default": {}, "adaptive": {}, "pei_70": {}}) == (["BED_MESH_PROFILE LOAD=" + _n], []), _n
assert _wipe_mesh("", {"default": {}}) == ([], [])

# --- F6 & F8: Adaptive UNDERLINE with exclude_object + balanced net E and horizontal wipe ---
# Centered object (X95..155, Y110..145): y_line=100, x0=95, len=60, x_end=155, E=12.00, wipe X160
ul_ad, _ = render_macro("UNDERLINE", make_printer(exclude_objects=[{"name": "BENCHY", "polygon": [[95, 110], [155, 110], [155, 145], [95, 145]]}]), {"REPRIME": 3})
assert "G1 X95.0 Y100.0 F9600" in ul_ad and "G1 X155.0 E12.00 F500" in ul_ad, ul_ad
i_ad = ul_ad.index("G1 X155.0 E12.00 F500")
assert i_ad < ul_ad.index("G1 E-0.5 F2400", i_ad) < ul_ad.index("G1 X160.0 F3000", i_ad) < ul_ad.index("G1 Z2 F1200", i_ad), ul_ad
assert "G1 E0.5 F300" not in ul_ad, ul_ad
# the line ends relieved by 0.5 mm; the slicer unretract after the travel refills it
assert _tip_after(ul_ad) == -0.5, (_tip_after(ul_ad), ul_ad)

# Small object near right edge (X220..240, Y50..70): len clamped to 40, x0 shifted to 205, x_end=245, E=8.00, wipe clamped to 250
ul_right, _ = render_macro("UNDERLINE", make_printer(exclude_objects=[{"name": "SMALL", "polygon": [[220, 50], [240, 50], [240, 70], [220, 70]]}]), {"REPRIME": 1})
assert "G1 X205.0 Y40.0 F9600" in ul_right and "G1 X245.0 E8.00 F500" in ul_right and "G1 X250.0 F3000" in ul_right, ul_right
assert _tip_after(ul_right) == -0.5, ul_right

# Large object (X5..245, Y50..200): len clamped to 85, x0=max(10,5)=10, y_line=40, x_end=95, E=17.00
ul_wide, _ = render_macro("UNDERLINE", make_printer(exclude_objects=[{"name": "WIDE", "polygon": [[5, 50], [245, 50], [245, 200], [5, 200]]}]), {"REPRIME": 3})
assert "G1 X10.0 Y40.0 F9600" in ul_wide and "G1 X95.0 E17.00 F500" in ul_wide and "G1 X100.0 F3000" in ul_wide, ul_wide

# Front object (min_y=12 -> y_line=2 < 4) or object without polygon -> fallback X10->95 Y4 E17
ul_front, _ = render_macro("UNDERLINE", make_printer(exclude_objects=[{"name": "FRONT", "polygon": [[100, 12], [150, 12], [150, 50], [100, 50]]}]), {"REPRIME": 3})
assert "G1 X10 Y4 F9600" in ul_front and "G1 X95 E17 F500" in ul_front, ul_front
ul_nopoly, _ = render_macro("UNDERLINE", make_printer(exclude_objects=[{"name": "NOPOLY", "center": [125, 125]}]), {"REPRIME": 3})
assert "G1 X10 Y4 F9600" in ul_nopoly and "G1 X95 E17 F500" in ul_nopoly, ul_nopoly

# End-to-end E tip balance after full G9111 (no-ACE, ACE same-slot, ACE switch, PRIME=0)
for label, sim in (("same-slot", sa), ("switch", sb), ("empty-load", sd), ("no-ACE", sg), ("no-ACE-P0", sg0)):
    assert _tip_after(sim.trace) == -0.5, (label, _tip_after(sim.trace), [l for l in sim.trace if "E" in l])

# --- F9: No-ACE PRINT_END / CANCEL_PRINT (no CUT_TIP, no -50, short hot retract only) + G9111 empty sensor abort ---
pe_noace_hot, _ = render_macro("PRINT_END", make_printer(ace_on=False, can_extrude=True, curz=20.0))
assert "CUT_TIP" not in pe_noace_hot and not any("FORCE_MOVE" in l for l in pe_noace_hot), pe_noace_hot
assert "_OK_RETRACT_IF_HOT LENGTH=2" in pe_noace_hot, pe_noace_hot
pe_noace_cold, _ = render_macro("PRINT_END", make_printer(ace_on=False, can_extrude=False, cur_temp=80.0, curz=20.0))
assert "CUT_TIP" not in pe_noace_cold and not any("FORCE_MOVE" in l for l in pe_noace_cold) and not any("_OK_RETRACT_IF_HOT" in l for l in pe_noace_cold), pe_noace_cold

cp_noace_hot, _ = render_macro("CANCEL_PRINT", make_printer(ace_on=False, can_extrude=True, cur_temp=210.0))
assert "CUT_TIP" not in cp_noace_hot and not any("FORCE_MOVE" in l for l in cp_noace_hot), cp_noace_hot
assert cp_noace_hot.index("_OK_RETRACT_IF_HOT LENGTH=5") < cp_noace_hot.index("M104 S0"), cp_noace_hot
cp_noace_cold, _ = render_macro("CANCEL_PRINT", make_printer(ace_on=False, can_extrude=False, cur_temp=80.0))
assert "CUT_TIP" not in cp_noace_cold and not any("FORCE_MOVE" in l for l in cp_noace_cold) and not any("_OK_RETRACT_IF_HOT" in l for l in cp_noace_cold), cp_noace_cold
assert cp_noace_cold.index("M104 S0") < cp_noace_cold.index("M140 S0"), cp_noace_cold
# RESUME with the ACE on, no ACE tool loaded (active=-1) and an empty nozzle: refuse before touching anything.
# The ACE driver keeps the Klipper runout switch disabled while the ACE runs, so only the live switch state counts.
for sensor_on in (False, True):
    try:
        render_macro("RESUME", make_printer(ace_on=True, is_paused=1, active_tool=-1, nozzle_filament=False, nozzle_sensor_enabled=sensor_on))
        raise AssertionError("RESUME must refuse with active=-1 and an empty nozzle")
    except MacroError as exc:
        assert "no ACE tool is loaded" in str(exc), str(exc)
# ... but goes on when the nozzle has filament, or the ACE is unplugged (external spool)
for kw in ({"nozzle_filament": True, "nozzle_sensor_enabled": False},
           {"nozzle_filament": False, "nozzle_sensor_enabled": True, "external_spool_mode": True}):
    rs_ok, _ = render_macro("RESUME", make_printer(ace_on=True, is_paused=1, active_tool=-1, **kw))
    assert any(l.startswith("_OK_RESUME_PURGE") for l in rs_ok), (kw, rs_ok)
# a loaded ACE tool is reactivated as before
rs_act, _ = render_macro("RESUME", make_printer(ace_on=True, is_paused=1, active_tool=2, nozzle_filament=False, nozzle_sensor_enabled=True))
assert "ACE_CHANGE_TOOL TOOL=2 RAW=1 RESUME=1" in rs_act, rs_act

# Disconnected ACE (pin on, external_spool_mode): same short retract as no ACE, the ACE handler is not called
pe_ext, _ = render_macro("PRINT_END", make_printer(ace_on=True, external_spool_mode=True, can_extrude=True, curz=20.0))
assert "_OK_RETRACT_IF_HOT LENGTH=2" in pe_ext and not any(l.startswith("_ACE_HANDLE_PRINT_END") for l in pe_ext), pe_ext
cp_ext, _ = render_macro("CANCEL_PRINT", make_printer(ace_on=True, external_spool_mode=True, can_extrude=True, cur_temp=210.0))
assert cp_ext.index("_OK_RETRACT_IF_HOT LENGTH=5") < cp_ext.index("M104 S0") and not any(l.startswith("_ACE_HANDLE_PRINT_END") for l in cp_ext), cp_ext

# Hot (245C) + homed + home_z=0 + bed_mesh=0 + PLA 200C: no probe cool-down, so cool to <=205 before the two-sided print wait
g9_hot_fast, _ = render_macro("G9111", make_printer(ace_on=False, homed_axes="xyz", home_z=0, bed_mesh=0, cur_temp=245.0), {"BEDTEMP": "60", "EXTRUDERTEMP": "200"})
i_p = g9_hot_fast.index("M104 S200.0")
assert i_p < g9_hot_fast.index("_OK_COOL_TO_PRINT_TEMP TARGET=200.0", i_p) < g9_hot_fast.index("TEMPERATURE_WAIT SENSOR=extruder MINIMUM=198.0 MAXIMUM=205.0", i_p), g9_hot_fast[i_p:]
# the helper reads the live temperature when it runs (the G9111 template is rendered once, at the start)
ct_hot, _ = render_macro("_OK_COOL_TO_PRINT_TEMP", make_printer(cur_temp=245.0), {"TARGET": "200.0"})
assert ct_hot.index("M106 S255") < ct_hot.index("TEMPERATURE_WAIT SENSOR=extruder MAXIMUM=205.0") < ct_hot.index("M106 S0"), ct_hot
ct_ok, _ = render_macro("_OK_COOL_TO_PRINT_TEMP", make_printer(cur_temp=204.0), {"TARGET": "200.0"})
assert not any(l.startswith(("M106", "TEMPERATURE_WAIT")) for l in ct_ok), ct_ok

# Partly homed (Z homed, X not) + hot: plain G28 re-homes Z, so cool first
g9_part, _ = render_macro("G9111", make_printer(ace_on=False, homed_axes="yz", cur_temp=220.0), {"BEDTEMP": "60", "EXTRUDERTEMP": "220"})
assert g9_part.index("M106 S255") < g9_part.index("TEMPERATURE_WAIT SENSOR=extruder MAXIMUM=150.0") < g9_part.index("G28"), g9_part
# Partly homed + home_z=0: the plain G28 re-homed Z with the dirty nozzle, so Z is homed again after the wipe
g9_part_hz0, _ = render_macro("G9111", make_printer(ace_on=False, homed_axes="yz", cur_temp=25.0, home_z=0, bed_mesh=0), {"BEDTEMP": "60", "EXTRUDERTEMP": "220"})
assert g9_part_hz0.index("G28") < g9_part_hz0.index("NOZZLE_WIPE_SEQUENCE") < g9_part_hz0.index("TEMPERATURE_WAIT SENSOR=extruder MAXIMUM=142.0") < g9_part_hz0.index("G28 Z"), g9_part_hz0
# Abort with an ACE driver present: the pending tool map is dropped before stopping
g9_ab_map, _ = render_macro("G9111", make_printer(ace_on=True, min_extrude_temp=170), {"BEDTEMP": "60", "EXTRUDERTEMP": "160"})
i_ab = [i for i, l in enumerate(g9_ab_map) if l.startswith("_OK_START_ABORT")][0]
assert g9_ab_map.index("ACE_SET_TOOL_MAP CLEAR=1") < i_ab, g9_ab_map

# UNDERLINE ADAPTIVE=0 ignores exclude_object (calibration prints, stale objects)
ul_fixed, _ = render_macro("UNDERLINE", make_printer(exclude_objects=[{"name": "C", "polygon": [[95, 110], [155, 110], [155, 145], [95, 145]]}]), {"REPRIME": 3, "ADAPTIVE": 0})
assert "G1 X10 Y4 F9600" in ul_fixed and "G1 X95 E17 F500" in ul_fixed, ul_fixed

# Calibration clean: unhomed + hot -> probe temp, fan cool-down, G28, then the wipe temperature
cn_hot = _cal("_OK_CAL_CLEAN_NOZZLE", {"BED": 60}, homed_axes="", cur_temp=210.0)
assert cn_hot.index("M104 S140.0") < cn_hot.index("M106 S255") < cn_hot.index("TEMPERATURE_WAIT SENSOR=extruder MAXIMUM=150.0") < cn_hot.index("G28") < cn_hot.index("M104 S173.0") < cn_hot.index("MOVE_HEAT_POS"), cn_hot
cn_homed = _cal("_OK_CAL_CLEAN_NOZZLE", {"BED": 60}, homed_axes="xyz", cur_temp=210.0)
assert "G28" not in cn_homed and cn_homed.index("M104 S173.0") < cn_homed.index("MOVE_HEAT_POS"), cn_homed

# ACE_Pro pin=0 behaves like no-ACE
cp_pin0_hot, _ = render_macro("CANCEL_PRINT", make_printer(ace_on=True, ace_pin_value=0, can_extrude=True, cur_temp=210.0))
assert "CUT_TIP" not in cp_pin0_hot and "_ACE_HANDLE_PRINT_END" not in " ".join(cp_pin0_hot) and "_OK_RETRACT_IF_HOT LENGTH=5" in cp_pin0_hot, cp_pin0_hot

# G9111 early abort when ACE not used + nozzle sensor enabled + no filament detected
for kw in (
    {"ace_on": False, "nozzle_filament": False, "nozzle_sensor_enabled": True},
    {"ace_on": True, "ace_pin_value": 0, "nozzle_filament": False, "nozzle_sensor_enabled": True},
    {"ace_on": True, "external_spool_mode": True, "nozzle_filament": False, "nozzle_sensor_enabled": True},
):
    g9_nf, _ = render_macro("G9111", make_printer(**kw), {"BEDTEMP": "60", "EXTRUDERTEMP": "220"})
    assert any(l.startswith("_OK_START_ABORT MSG=") and "filament" in l.lower() for l in g9_nf), (kw, g9_nf)
    assert not any(re.match(r"(M109|M104 S(?!0\b)|M140 S(?!0\b)|G28|MOVE_HEAT_POS|G1 |NOZZLE_WIPE)", l) for l in g9_nf), (kw, g9_nf)
    assert "M104 S0" in g9_nf and "M140 S0" in g9_nf, (kw, g9_nf)
# Does NOT abort when filament is detected, or sensor disabled, or ACE active
for kw in (
    {"ace_on": False, "nozzle_filament": True, "nozzle_sensor_enabled": True},
    {"ace_on": False, "nozzle_filament": False, "nozzle_sensor_enabled": False},
    {"ace_on": True, "external_spool_mode": False, "nozzle_filament": False, "nozzle_sensor_enabled": True},
):
    g9_ok, _ = render_macro("G9111", make_printer(**kw), {"BEDTEMP": "60", "EXTRUDERTEMP": "220"})
    assert not any(l.startswith("_OK_START_ABORT") for l in g9_ok) and "M140 S60.0" in g9_ok, (kw, g9_ok)

# --- F10: G9111 resets _ACE_STATE.startup_toolchange=0 at start; PRINT_END & CANCEL_PRINT reset G9111 one-shot vars ---
assert "SET_GCODE_VARIABLE MACRO=_ACE_STATE VARIABLE=startup_toolchange VALUE=0" in g9_ace, g9_ace
assert g9_ace.index("SET_GCODE_VARIABLE MACRO=_ACE_STATE VARIABLE=startup_toolchange VALUE=0") < g9_ace.index("M140 S60.0"), g9_ace
assert not any("startup_toolchange" in l for l in g9_noace), g9_noace
for end_lines in (pe_ace, pe_noace_hot, cp_hot, cp_noace_hot):
    assert "SET_GCODE_VARIABLE MACRO=G9111 VARIABLE=bed_mesh VALUE=1" in end_lines, end_lines
    assert "SET_GCODE_VARIABLE MACRO=G9111 VARIABLE=home_z VALUE=1" in end_lines, end_lines
    assert "SET_GCODE_VARIABLE MACRO=G9111 VARIABLE=initial_tool VALUE=-1" in end_lines, end_lines

if os.environ.get("OK_TRACE"):
    for label, sim in (("5a", sa), ("5b", sb), ("5c", sc), ("5d", sd), ("no-ACE", sg)):
        print("=== TRACE", label)
        for l in sim.trace:
            print("   ", l)
PY
pass "T3 makro doğrulama (PAUSE/RESUME/FLUSH_POOP/fan, renk değişimi purge/chunk, G9111/UNDERLINE) geçti"

echo "25c. Sanal yazıcı: gerçek Klipper + gerçek ACE sürücüsü ile baskı başlangıcı (23 senaryo)..."
SIM_RC=0
python3 "$PROJECT_ROOT/sim/test_start_sim.py" || SIM_RC=$?
case "$SIM_RC" in
    0) pass "Sanal yazıcıda baskı başlangıcı geçti" ;;
    77) echo "   ATLANDI: sanal yazıcı dosyaları bu bilgisayarda yok (yukarıdaki listeye bakın)" ;;
    *) fail "Sanal yazıcıda baskı başlangıcı hatalı" ;;
esac

echo "25c2. Sanal yazıcı: baskı ortasında başarısız takım değişimi, biten filament, sonsuz makara (17 senaryo)..."
CHANGE_SIM_RC=0
python3 "$PROJECT_ROOT/sim/test_change_sim.py" || CHANGE_SIM_RC=$?
case "$CHANGE_SIM_RC" in
    0) pass "Sanal yazıcıda takım değişimi arızaları geçti" ;;
    77) echo "   ATLANDI: sanal yazıcı dosyaları bu bilgisayarda yok (yukarıdaki listeye bakın)" ;;
    *) fail "Sanal yazıcıda takım değişimi arızaları hatalı" ;;
esac

echo "25d. Sanal yazıcı: plotter modu ve duraklatma zamanlayıcısı..."
PLOT_SIM_RC=0
python3 "$PROJECT_ROOT/sim/test_plot_sim.py" || PLOT_SIM_RC=$?
case "$PLOT_SIM_RC" in
    0) pass "Sanal yazıcıda plotter modu geçti" ;;
    77) echo "   ATLANDI: sanal yazıcı dosyaları bu bilgisayarda yok (yukarıdaki listeye bakın)" ;;
    *) fail "Sanal yazıcıda plotter modu hatalı" ;;
esac

echo "26. kobra-screen/app.sh harici girdi POSIX/BusyBox/shellcheck denetimi (kapsam dışı dosya)..."
KS_SCAN_OK=1
if ! python3 "$WORK/posix_scan.py" "$WORK/unpack_install/update_swu/apps/kobra-screen/app.sh"; then
    KS_SCAN_OK=0
fi
if command -v shellcheck >/dev/null 2>&1; then
    if ! shellcheck -S warning "$WORK/unpack_install/update_swu/apps/kobra-screen/app.sh"; then
        KS_SCAN_OK=0
    fi
fi

if [ "$KS_SCAN_OK" = "1" ]; then
    pass "kobra-screen/app.sh POSIX/BusyBox denetimi geçti"
    echo "Tüm testler (kobra-screen/app.sh dahil) başarıyla geçti."
    exit 0
else
    printf '  [FAIL] kobra-screen/app.sh POSIX/BusyBox taraması başarısız (harici girdi - open-kobra kapsamı dışı; diğer 1-14. adımların tamamı geçti)\n' >&2
    exit 1
fi
