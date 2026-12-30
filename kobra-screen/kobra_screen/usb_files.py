"""USB flash drive detection and safe G-code scanning for Kobra 3 / Rinkhals.

Mount point evidence (repo):
- Kobra 3 / Rinkhals mounts USB flash drives at ``/mnt/udisk`` via
  ``/lib/udev/rules.d/61-udisk-auto-mount.rules`` (docs/01-rinkhals-sozlesmesi.md:11,56;
  open-kobra/swu/install/update.sh:12; open-kobra/bundle/run.sh:10).
- Inside Rinkhals overlay chroot, ``ORIGINAL_ROOT`` is ``/userdata/rinkhals/root``
  (docs/01-rinkhals-sozlesmesi.md:219); if mount propagation does not mirror a
  post-boot USB mount into ``/mnt/udisk``, ``/userdata/rinkhals/root/mnt/udisk``
  is checked as a fallback (VARSAYIM).
- Secondary paths (``/mnt/udisk1``, ``/mnt/usb``, ``/media/usb``) are fallback
  assumptions (VARSAYIM) checked only when mounted as a removable filesystem in
  ``/proc/mounts``.
"""

import os
import re

DEFAULT_MOUNT_POINT = "/mnt/udisk"
FALLBACK_MOUNT_POINTS = ("/mnt/udisk1", "/mnt/usb", "/media/usb")
GCODE_EXTENSIONS = (".gcode", ".gco", ".g")
PLOT_EXTENSIONS = (".gcode", ".gco", ".g", ".nc", ".ngc")
SKIP_DIRS = frozenset({
    "aGVscF9zb3Nf",
    "System Volume Information",
    "$RECYCLE.BIN",
    "lost+found",
})
USB_FSTYPES = frozenset({
    "vfat", "msdos", "exfat", "ntfs", "ntfs3", "fuseblk", "ext2", "ext3", "ext4",
})
REMOVABLE_FSTYPES = frozenset({"vfat", "msdos", "exfat", "ntfs", "ntfs3", "fuseblk"})
PSEUDO_FSTYPES = frozenset({
    "rootfs", "tmpfs", "devtmpfs", "proc", "sysfs", "overlay", "autofs",
    "squashfs", "cgroup", "cgroup2", "devpts", "mqueue", "securityfs", "debugfs",
})
MAX_SCAN_DEPTH = 3
MAX_SCAN_FILES = 500

_OCTAL_ESCAPE_RE = re.compile(r"\\([0-7]{3})")


def _unescape_mount_path(raw):
    return _OCTAL_ESCAPE_RE.sub(lambda m: chr(int(m.group(1), 8)), raw)


def _parse_proc_mounts(mounts_path="/proc/mounts"):
    """Parse Linux /proc/mounts into {mount_point: (device, fstype)} keeping the top mount."""
    mounts = {}
    if not mounts_path:
        return mounts
    try:
        with open(mounts_path, "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                parts = line.split()
                if len(parts) < 3:
                    continue
                device = _unescape_mount_path(parts[0])
                mount_point = _unescape_mount_path(parts[1])
                fstype = parts[2].lower()
                mounts[mount_point] = (device, fstype)
    except OSError:
        return {}
    return mounts


def _is_usb_mount_entry(device, fstype):
    """True if a /proc/mounts entry looks like a mounted USB storage filesystem."""
    if not fstype or fstype in PSEUDO_FSTYPES:
        return False
    if fstype not in USB_FSTYPES:
        return False
    if device.startswith(("/dev/sd", "/dev/usb")):
        return True
    if fstype in REMOVABLE_FSTYPES and device.startswith("/dev/"):
        return True
    return False


def _candidate_mount_points(env=None):
    env_map = os.environ if env is None else env
    candidates = [DEFAULT_MOUNT_POINT]
    orig_root = (env_map.get("ORIGINAL_ROOT") or "").strip().rstrip("/")
    if not orig_root and os.path.isdir("/userdata/rinkhals/root"):
        orig_root = "/userdata/rinkhals/root"
    if orig_root:
        candidates.append(orig_root + DEFAULT_MOUNT_POINT)
    for path in FALLBACK_MOUNT_POINTS:
        if path not in candidates:
            candidates.append(path)
    return candidates


def detect_usb_mount(usb_root=None, mounts_path="/proc/mounts", env=None):
    """Return the active USB mount directory path, or None if no USB drive is mounted."""
    env_map = os.environ if env is None else env
    explicit = usb_root if usb_root is not None else env_map.get("KOBRA_USB_ROOT")
    if explicit is not None:
        explicit = str(explicit).strip()
        if explicit and os.path.isdir(explicit):
            return os.path.abspath(explicit)
        return None

    candidates = _candidate_mount_points(env_map)
    mounts = _parse_proc_mounts(mounts_path)
    if mounts:
        for cand in candidates:
            entry = mounts.get(cand)
            if entry is not None and _is_usb_mount_entry(*entry) and os.path.isdir(cand):
                return cand
        prefixes = ("/mnt/udisk", "/mnt/usb", "/media/usb")
        orig_root = (env_map.get("ORIGINAL_ROOT") or "").strip().rstrip("/")
        if orig_root:
            prefixes = prefixes + (orig_root + "/mnt/udisk", orig_root + "/mnt/usb")
        for mp, entry in mounts.items():
            if any(mp == p or mp.startswith(p + "/") for p in prefixes):
                if _is_usb_mount_entry(*entry) and os.path.isdir(mp):
                    return mp
        return None

    # Fallback only when /proc/mounts cannot be read: rely on os.path.ismount
    for cand in candidates:
        if os.path.isdir(cand) and os.path.ismount(cand):
            return cand
    return None


def is_gcode_filename(name, extensions=None):
    low = str(name or "").lower()
    exts = GCODE_EXTENSIONS if extensions is None else extensions
    return any(low.endswith(ext) for ext in exts)


def safe_upload_name(rel_path):
    """Sanitize a USB relative path to a safe single-segment filename for Moonraker gcodes upload."""
    base = os.path.basename(str(rel_path or "").replace("\\", "/"))
    cleaned = "".join(ch for ch in base if ch >= " " and ch not in ('"', "/", "\\", "\x7f")).strip()
    if cleaned in ("", ".", ".."):
        return "usb_print.gcode"
    stem, ext = os.path.splitext(cleaned)
    return stem + ext.lower()  # Klipper opens only .gcode/.gco/.g in lower case ("Unable to open file")


def resolve_usb_file(mount_root, rel_path, extensions=None):
    """Resolve `rel_path` safely inside `mount_root`, rejecting symlinks, traversal and non-G-code files."""
    if not mount_root or not rel_path:
        return None
    norm_rel = str(rel_path).replace("\\", "/").lstrip("/")
    if not norm_rel:
        return None
    parts = [p for p in norm_rel.split("/") if p]
    if not parts or any(p in (".", "..") for p in parts):
        return None
    if not is_gcode_filename(parts[-1], extensions=extensions):
        return None

    root_real = os.path.realpath(mount_root)
    candidate = os.path.join(root_real, *parts)
    # Reject symlinks anywhere along the relative path inside mount_root
    cur = root_real
    for part in parts:
        cur = os.path.join(cur, part)
        if os.path.islink(cur):
            return None
    file_real = os.path.realpath(candidate)
    try:
        if os.path.commonpath([root_real, file_real]) != root_real or file_real == root_real:
            return None
    except ValueError:
        return None
    if not os.path.isfile(file_real):
        return None
    return file_real


def list_usb_files(mount_root, max_depth=MAX_SCAN_DEPTH, max_files=MAX_SCAN_FILES, extensions=None):
    """Scan `mount_root` for G-code files without following symlinks, bounded for low-RAM devices."""
    if not mount_root or not os.path.isdir(mount_root):
        return []
    root_abs = os.path.abspath(mount_root)
    results = []

    def _walk(cur_dir, rel_prefix, depth):
        if len(results) >= max_files:
            return
        try:
            with os.scandir(cur_dir) as it:
                entries = list(it)
        except OSError:
            return
        for entry in entries:
            if len(results) >= max_files:
                return
            name = entry.name
            if not name or name.startswith(".") or name in SKIP_DIRS:
                continue
            try:
                if entry.is_symlink():
                    continue
                if entry.is_dir(follow_symlinks=False):
                    if depth < max_depth:
                        sub_rel = (rel_prefix + "/" + name) if rel_prefix else name
                        _walk(entry.path, sub_rel, depth + 1)
                elif entry.is_file(follow_symlinks=False) and is_gcode_filename(name, extensions=extensions):
                    st = entry.stat(follow_symlinks=False)
                    rel = (rel_prefix + "/" + name) if rel_prefix else name
                    results.append({
                        "path": rel,
                        "name": name,
                        "full_path": entry.path,
                        "size": int(st.st_size),
                        "modified": float(st.st_mtime),
                    })
            except OSError:
                continue

    _walk(root_abs, "", 0)
    results.sort(key=lambda item: item.get("modified", 0.0), reverse=True)
    return results
