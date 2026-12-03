"""Reversible per-user desktop power-key configuration (no fake processes)."""
import base64
import hashlib
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import tempfile
import xml.etree.ElementTree as ET


MARK = "DIGIE35-POWER-KEY"


def find_shutdown_helper():
    return shutil.which("pishutdown") or shutil.which("lxde-pi-shutdown-helper")


def _digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _managed(original, replacement, xml):
    saved = base64.b64encode(original.encode("utf-8")).decode("ascii") or "-"
    token = f"{MARK} BEGIN {saved} {_digest(replacement)}"
    if xml:
        return f"<!-- {token} -->\n{replacement}\n<!-- {MARK} END -->"
    return f"# {token}\n{replacement}\n# {MARK} END\n"


def restore_bindings(text, xml):
    begin, end = ((r"<!-- ", r" -->") if xml else (r"# ", r""))
    pattern = (begin + MARK + r" BEGIN ([A-Za-z0-9+/=]+|-) ([0-9a-f]{64})" + end
               + r"\n(.*?)\n" + begin + MARK + r" END" + end + ("" if xml else r"\n"))
    def restore(match):
        if _digest(match[3]) != match[2]:
            raise ValueError("Managed power-key block was edited; restore it manually before uninstalling")
        return "" if match[1] == "-" else base64.b64decode(match[1], validate=True).decode("utf-8")
    restored = re.sub(pattern, restore, text, flags=re.S)
    if MARK + " BEGIN" in restored or MARK + " END" in restored:
        raise ValueError("Incomplete Digie35 power-key marker; configuration left unchanged")
    return restored


def disable_bindings(text, xml):
    if MARK + " BEGIN" in text:
        restore_bindings(text, xml)  # Validate ownership; do not overwrite saved originals.
        return text
    if xml:
        ET.fromstring(text)
        def replace(match):
            block = match[0]
            if block.startswith("<!--"):
                return block
            opening = re.match(r"<keybind\b[^>]*>", block)[0]
            key = re.search(r"\bkey\s*=\s*([\"'])(.*?)\1", opening)
            if not key or key[2].lower() != "xf86poweroff":
                return block
            # Execute exists in both Openbox and labwc; evdev still receives the key.
            replacement = opening + '<action name="Execute"><command>/usr/bin/true</command></action></keybind>'
            return _managed(block, replacement, True)
        return re.sub(r"<!--.*?-->|<keybind\b[^>]*>.*?</keybind\s*>", replace, text, flags=re.S)

    lines = text.splitlines(keepends=True)
    in_command = False
    bindings = set()
    for line in lines:
        section = re.match(r"\s*\[([^]]+)\]", line)
        if section:
            in_command = section[1] == "command"
        if in_command:
            match = re.match(r"\s*(?:repeatable_|release_|always_)?binding_(\w+)\s*=\s*(KEY_POWER|XF86PowerOff)\s*(?:[#;].*)?$", line)
            if match:
                bindings.add(match[1])
    in_command = False
    output = []
    pending = set(bindings)
    def append_missing():
        for name in sorted(pending):
            output.append(_managed("", f"command_{name} = /usr/bin/true", False))
        pending.clear()
    for line in lines:
        section = re.match(r"\s*\[([^]]+)\]", line)
        if section:
            if in_command:
                append_missing()
            in_command = section[1] == "command"
        match = re.match(r"\s*command_(\w+)\s*=", line) if in_command else None
        if match and match[1] in bindings:
            output.append(_managed(line, f"command_{match[1]} = /usr/bin/true", False))
            pending.discard(match[1])
        else:
            output.append(line)
    if in_command:
        if output and not output[-1].endswith("\n"):
            # Keep the original unterminated line inside the reversible block.
            last = output.pop()
            if pending:
                replacement = last + "\n" + "\n".join(f"command_{name} = /usr/bin/true" for name in sorted(pending))
                output.append(_managed(last, replacement, False))
                pending.clear()
            else:
                output.append(last)
        append_missing()
    return "".join(output)


def _atomic_write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".digie35-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
        if path.exists():
            shutil.copymode(path, temporary)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def reload_labwc(log=print):
    """Reload the active session, or a single same-user labwc over SSH."""
    session = " ".join(os.environ.get(key, "") for key in ("XDG_CURRENT_DESKTOP", "XDG_SESSION_DESKTOP", "DESKTOP_SESSION")).lower()
    active = os.environ.get("WAYLAND_DISPLAY") and ("labwc" in session or os.environ.get("LABWC_PID"))
    try:
        if active:
            executable = shutil.which("labwc")
            if not executable:
                raise OSError("labwc executable not found")
            result = subprocess.run([executable, "--reconfigure"], capture_output=True, text=True, timeout=5, check=False)
            if result.returncode:
                raise OSError(result.stderr.strip() or f"labwc exited with {result.returncode}")
            log("Requested labwc configuration reload.")
            return True
        if os.environ.get("WAYLAND_DISPLAY"):
            log("Another Wayland session is active; labwc reload skipped. Reload in the labwc session or log out and back in.")
            return False
        if not hasattr(os, "geteuid") or not hasattr(signal, "SIGHUP"):
            log("Remote labwc reload requires Linux; reload in the desktop session.")
            return False
        # Exact process name and effective UID: never signal another user's desktop.
        result = subprocess.run(["pgrep", "-u", str(os.geteuid()), "-x", "labwc"], capture_output=True, text=True, timeout=5, check=False)
        if result.returncode not in (0, 1):
            raise OSError(result.stderr.strip() or "Cannot enumerate labwc processes")
        pids = result.stdout.split() if result.returncode == 0 else []
        if any(not pid.isdecimal() or int(pid) <= 1 for pid in pids):
            raise OSError("Invalid labwc process list")
        pids = sorted(set(map(int, pids)))
        if len(pids) != 1:
            log(f"Found {len(pids)} labwc processes for the current user; automatic reload skipped. Run labwc --reconfigure in the intended desktop session or log out and back in.")
            return False
        os.kill(pids[0], signal.SIGHUP)
        log(f"Requested labwc configuration reload via SIGHUP (PID {pids[0]}).")
        return True
    except (OSError, subprocess.TimeoutExpired) as error:
        log(f"Cannot reload labwc: {error}. Settings are saved; reload manually or log out and back in.")
        return False


def configure_power_button(install, config_home=None, system_root="/etc", log=print):
    """Edit user configs only; uninstall restores just our marked fragments.

    If no user config exists, seed it from the desktop's system template.
    Remove that copy on uninstall only if there were no other user edits.
    """
    home = Path(config_home or os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"))
    system = Path(system_root)
    specs = [
        ("labwc/rc.xml", ["xdg/labwc/rc.xml"], True),
        ("openbox/lxde-pi-rc.xml", ["xdg/openbox/lxde-pi-rc.xml"], True),
        ("openbox/rc.xml", [], True),
        ("wayfire.ini", ["wayfire/template.ini"], False),
        ("wayfire/wayfire.ini", [], False),
    ]
    plans = []
    for relative, templates, xml in specs:
        path = home / relative
        # Do not create the alternate Wayfire location when a user config exists.
        if relative == "wayfire.ini" and not path.exists() and (home / "wayfire/wayfire.ini").exists():
            continue
        created = not path.exists()
        if created:
            if not install:
                continue
            source = next((system / name for name in templates if (system / name).is_file()), None)
            if source is None:
                continue
        else:
            source = path
        original = source.read_text(encoding="utf-8")
        changed = disable_bindings(original, xml) if install else restore_bindings(original, xml)
        if changed == original:
            continue
        if created:
            marker = f"{MARK} CREATED {_digest(original)}"
            changed += (f"\n<!-- {marker} -->\n" if xml else f"\n# {marker}\n")
        delete = False
        if not install:
            pattern = (r"\n<!-- " + MARK + r" CREATED ([0-9a-f]{64}) -->\n$" if xml else r"\n# " + MARK + r" CREATED ([0-9a-f]{64})\n$")
            match = re.search(pattern, changed)
            if match:
                restored = changed[:match.start()]
                delete = _digest(restored) == match[1]
                changed = restored
        if xml:
            ET.fromstring(changed)
        plans.append((path, changed, delete))
    # Validate all configs before writing any of them.
    for path, changed, delete in plans:
        if delete:
            path.unlink()
        else:
            _atomic_write(path, changed)
        log(f"{'Disabled' if install else 'Restored'} desktop power-key action: {path}")
    labwc_path = home / "labwc/rc.xml"
    labwc_changed = any(path == labwc_path for path, _, _ in plans)
    # Also retry a previously deferred reload on an idempotent install.
    labwc_managed = install and labwc_path.is_file() and MARK + " BEGIN" in labwc_path.read_text(encoding="utf-8")
    if labwc_changed or labwc_managed:
        reload_labwc(log)
    if any(path != labwc_path for path, _, _ in plans):
        log("For other desktop environments, log out and back in to apply power-key settings.")
    return len(plans)
