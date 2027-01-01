"""Native, per-user service registration; never opens an interactive shell."""

import csv
import os
import plistlib
import re
import shutil
import subprocess
import sys
from pathlib import Path
from xml.sax.saxutils import escape

UNIT = "qmh-daemon.service"
TRAY_UNIT = "qmh-tray.service"
LABEL = "com.qmh.daemon"
TASK = "QMH Daemon"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _run(name, *args, check=True):
    program = shutil.which(name)
    if not program:
        raise FileNotFoundError(name)
    return subprocess.run([program, *args], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          timeout=15, creationflags=NO_WINDOW, check=check)


def definition_path(directory):
    if sys.platform == "darwin":
        return Path.home() / "Library/LaunchAgents" / (LABEL + ".plist")
    if os.name == "nt":
        return directory / "qmh-daemon.xml"
    if sys.platform.startswith("linux"):
        return _systemd_path(UNIT)
    raise OSError("No supported user service manager")


def _systemd_word(word):
    if any(ord(char) < 32 for char in word):
        raise ValueError("Invalid systemd argument")
    return '"' + word.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%").replace("$", "$$") + '"'


def _systemd_path(unit):
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config").expanduser() / "systemd/user" / unit


def tray_path():
    return _systemd_path(TRAY_UNIT)


def tray_definition(program, runtime):
    args = (str(program), "-I", str(runtime), "tray-service")
    return ("[Unit]\nDescription=QMH tray indicator\nPartOf=graphical-session.target\n"
            "After=graphical-session-pre.target\n"
            "\n[Service]\nType=exec\nExecStart=" + " ".join(map(_systemd_word, args)) + "\n"
            "StandardInput=null\nStandardOutput=null\nStandardError=null\nUMask=0077\n"
            "\n[Install]\nWantedBy=graphical-session.target\n")


def start_tray():
    _run("systemctl", "--user", "daemon-reload")
    _run("systemctl", "--user", "enable", TRAY_UNIT)
    if _run("systemctl", "--user", "is-active", "graphical-session.target", check=False).returncode == 0:
        _run("systemctl", "--user", "restart", TRAY_UNIT)


def stop_tray():
    _run("systemctl", "--user", "disable", "--now", TRAY_UNIT)


def definition(invocation):
    args = [*invocation, "daemon-service"]
    if sys.platform == "darwin":
        return plistlib.dumps({"Label": LABEL, "ProgramArguments": args, "RunAtLoad": True, "KeepAlive": True,
                              "ThrottleInterval": 10, "StandardOutPath": os.devnull, "StandardErrorPath": os.devnull}).decode()
    if os.name == "nt":
        rows = csv.reader(_run("whoami", "/user", "/fo", "csv", "/nh").stdout.decode("ascii", "replace").splitlines())
        sid = next((row[1] for row in rows if len(row) == 2 and re.fullmatch(r"S-[0-9-]+", row[1])), None)
        if sid is None:
            raise ValueError("Cannot identify the Windows task's user")
        return f'''<?xml version="1.0" encoding="UTF-8"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>QMH worktree context daemon</Description></RegistrationInfo>
  <Triggers><LogonTrigger><Enabled>true</Enabled><UserId>{sid}</UserId></LogonTrigger></Triggers>
  <Principals><Principal id="User"><UserId>{sid}</UserId><LogonType>InteractiveToken</LogonType>
    <RunLevel>LeastPrivilege</RunLevel></Principal></Principals>
  <Settings><MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy><DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries><ExecutionTimeLimit>PT0S</ExecutionTimeLimit><Enabled>true</Enabled>
    <RestartOnFailure><Interval>PT1M</Interval><Count>3</Count></RestartOnFailure></Settings>
  <Actions Context="User"><Exec><Command>{escape(args[0])}</Command>
    <Arguments>{escape(subprocess.list2cmdline(args[1:]))}</Arguments></Exec></Actions>
</Task>
'''
    from .daemon import MEMORY_LIMIT

    return ("[Unit]\nDescription=QMH worktree context daemon\n"
            "\n[Service]\nType=exec\nExecStart=" + " ".join(map(_systemd_word, args)) + "\n"
            "StandardInput=null\nStandardOutput=null\nStandardError=null\nUMask=0077\nRestart=always\nRestartSec=10\n"
            f"MemoryMax={MEMORY_LIMIT}\n"
            "\n[Install]\nWantedBy=default.target\n")


def _launch_domain():
    return f"gui/{os.getuid()}"


def exists():
    if sys.platform == "darwin":
        return _run("launchctl", "print", f"{_launch_domain()}/{LABEL}", check=False).returncode == 0
    if os.name == "nt":
        return _run("schtasks", "/Query", "/TN", TASK, check=False).returncode == 0
    result = _run("systemctl", "--user", "show", UNIT, "--property=LoadState", "--value", check=False)
    return result.stdout.strip() not in (b"", b"not-found")


def start(path):
    if sys.platform == "darwin":
        domain = _launch_domain()
        _run("launchctl", "enable", f"{domain}/{LABEL}")
        _run("launchctl", "bootout", f"{domain}/{LABEL}", check=False)
        _run("launchctl", "bootstrap", domain, str(path))
    elif os.name == "nt":
        if exists():
            _run("schtasks", "/End", "/TN", TASK, check=False)
        _run("schtasks", "/Create", "/TN", TASK, "/XML", str(path), "/F")
        _run("schtasks", "/Run", "/TN", TASK)
    else:
        _run("systemctl", "--user", "daemon-reload")
        _run("systemctl", "--user", "enable", UNIT)
        _run("systemctl", "--user", "restart", UNIT)


def stop(*, remove=False):
    if sys.platform == "darwin":
        label = f"{_launch_domain()}/{LABEL}"
        _run("launchctl", "disable", label)
        _run("launchctl", "bootout", label, check=False)
        if exists():
            raise OSError("QMH LaunchAgent is still loaded")
    elif os.name == "nt":
        if exists():
            _run("schtasks", "/Change", "/TN", TASK, "/DISABLE")
            _run("schtasks", "/End", "/TN", TASK, check=False)
            if remove:
                _run("schtasks", "/Delete", "/TN", TASK, "/F")
    else:
        _run("systemctl", "--user", "disable", "--now", UNIT)


def reload_after_removal():
    if sys.platform == "darwin":
        _run("launchctl", "enable", f"{_launch_domain()}/{LABEL}")
    elif sys.platform.startswith("linux"):
        _run("systemctl", "--user", "daemon-reload")


def linger():
    if not sys.platform.startswith("linux") or not shutil.which("loginctl"):
        return None
    result = _run("loginctl", "--no-ask-password", "show-user", str(os.getuid()), "--property=Linger", "--value", check=False)
    return {b"yes": True, b"no": False}.get(result.stdout.strip()) if result.returncode == 0 else None


def set_linger(enabled):
    action = "enable-linger" if enabled else "disable-linger"
    return _run("loginctl", "--no-ask-password", action, str(os.getuid()), check=False).returncode == 0
