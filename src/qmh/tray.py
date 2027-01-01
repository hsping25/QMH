"""Optional Cinnamon/XApp indicator in the user's graphical session."""

import subprocess
import sys
from pathlib import Path

from .config import config_dir, paused
from .daemon import available
from .safety import file_lock

ICONS = {"on": "#28a85f", "off": "#89929c", "wait": "#dc9a25"}


def python_for_tray(preferred):
    if not sys.platform.startswith("linux"):
        return None
    # Use the desktop's own bindings without making them a dependency of QMH.
    probe = ("import sys; assert sys.version_info >= (3, 11); import gi; "
             "gi.require_version('Gtk', '3.0'); gi.require_version('XApp', '1.0')")
    for python in dict.fromkeys((preferred, Path("/usr/bin/python3"))):
        if python.is_file():
            try:
                result = subprocess.run([str(python), "-I", "-c", probe], stdin=subprocess.DEVNULL,
                                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3)
                if result.returncode == 0:
                    return python
            except (OSError, subprocess.TimeoutExpired):
                pass
    return None


def icon_svg(color):
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">\n'
            f'  <g fill="none" stroke="{color}" stroke-width="3" stroke-linecap="round">\n'
            '    <circle cx="10.75" cy="10.75" r="7"/>\n'
            '    <path d="m14.5 14.5 6 6"/>\n'
            '  </g>\n</svg>\n')


def run():
    import threading

    import gi

    from .headless import _log, manage

    gi.require_version("Gtk", "3.0")
    gi.require_version("XApp", "1.0")
    from gi.repository import GLib, Gtk, XApp

    if not Gtk.init_check()[0]:
        return 0
    directory = config_dir()
    if not (directory / "headless.json").is_file():
        return 0

    with file_lock(directory / "tray.lock", timeout=0):
        icon = XApp.StatusIcon.new_with_name("qmh")
        icon.set_name("QMH")
        icon.set_visible(False)
        menu = Gtk.Menu()
        item = Gtk.MenuItem()
        menu.append(item)
        icon.set_secondary_menu(menu)

        in_progress = False
        failed = False
        action = "on"
        shown = None

        def refresh():
            nonlocal action, shown
            if not (directory / "headless.json").is_file():
                if Gtk.main_level():
                    Gtk.main_quit()
                return False
            disabled = paused()
            running = not in_progress and not disabled and available()
            action = "off" if running else "on"
            color, tooltip = ("on", "QMH: 켜짐") if running else ("off", "QMH: 꺼짐")
            if in_progress:
                color, tooltip = "wait", "QMH: 전환 중…"
            elif not running and not disabled:
                color, tooltip = "wait", "QMH: 서비스 응답 없음"
            if failed:
                tooltip += " · 전환 실패"
            current = color, tooltip, action, in_progress
            if current != shown:
                icon.set_icon_name(str(directory / f"tray-{color}.svg"))
                icon.set_tooltip_text(tooltip)
                item.set_label("QMH 끄기" if action == "off" else "QMH 켜기")
                item.set_sensitive(not in_progress)
                shown = current
            return True

        def finished(result):
            nonlocal in_progress, failed
            in_progress = False
            failed = result != 0
            refresh()
            return False

        def apply(selected):
            try:
                result = manage(selected)
            except Exception as exc:
                _log("tray-toggle", exc)
                result = 1
            GLib.idle_add(finished, result)

        def toggle(*_args):
            nonlocal in_progress, failed
            if in_progress or not refresh():
                return
            selected = action
            in_progress, failed = True, False
            refresh()
            threading.Thread(target=apply, args=(selected,), daemon=True).start()

        item.connect("activate", toggle)
        icon.connect("activate", lambda _icon, button, _time: toggle() if button == 1 else None)
        menu.show_all()
        if refresh():
            icon.set_visible(True)
            GLib.timeout_add_seconds(2, refresh)
            Gtk.main()
        icon.set_visible(False)
    return 0
