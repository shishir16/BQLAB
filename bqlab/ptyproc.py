"""Interactive shell behind the terminal panel. Windows uses ConPTY; other systems use a pty."""

from __future__ import annotations

import codecs
import os
import shutil
import signal
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class ShellProfile:
    id: str
    label: str
    argv: tuple[str, ...]
    available: bool
    hint: str = ""


def shell_profiles() -> list[ShellProfile]:
    if sys.platform == "win32":
        return _windows_shells()
    return _unix_shells()


def argv_for(profile: ShellProfile, cwd: str) -> list[str]:
    if profile.id == "wsl":
        return [profile.argv[0], "--cd", cwd]
    return list(profile.argv)


class PtySession:
    """One running shell. read() is called from a background thread; write() from the UI thread."""

    def __init__(self, argv: list[str], cwd: str, rows: int = 24, cols: int = 80) -> None:
        self.argv = list(argv)
        self.cwd = cwd
        self._closed = False
        self._decoder = codecs.getincrementaldecoder("utf-8")("replace")
        env = {str(key): str(value) for key, value in os.environ.items()}
        env["TERM"] = "xterm-256color"
        env["COLORTERM"] = "truecolor"
        env["PAGER"] = "cat"
        env["GIT_PAGER"] = "cat"
        folder = str(Path(cwd))
        if sys.platform == "win32":
            self._start_windows(folder, env, rows, cols)
        else:
            self._start_unix(folder, env, rows, cols)

    def read(self) -> str | None:
        """Return decoded text, None when the wait timed out, or '' at end of output."""
        if self._closed:
            return ""
        if sys.platform == "win32":
            try:
                text = self._proc.read(4096)
            except EOFError:
                return ""
            except Exception:
                return ""
            return text or ""
        return self._read_unix()

    def write(self, text: str) -> None:
        if self._closed or not text:
            return
        try:
            if sys.platform == "win32":
                self._proc.write(text)
            else:
                os.write(self._master, text.encode("utf-8"))
        except Exception:
            return

    def resize(self, rows: int, cols: int) -> None:
        rows = max(2, rows)
        cols = max(2, cols)
        if self._closed:
            return
        try:
            if sys.platform == "win32":
                self._proc.setwinsize(rows, cols)
            else:
                import fcntl
                import struct
                import termios

                fcntl.ioctl(self._master, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
        except Exception:
            return

    def alive(self) -> bool:
        if self._closed:
            return False
        try:
            if sys.platform == "win32":
                return bool(self._proc.isalive())
            return self._proc.poll() is None
        except Exception:
            return False

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if sys.platform == "win32":
            try:
                self._proc.terminate(force=True)
            except Exception:
                return
            return
        try:
            os.killpg(self._proc.pid, signal.SIGHUP)
        except Exception:
            try:
                self._proc.terminate()
            except Exception:
                pass
        try:
            os.close(self._master)
        except OSError:
            pass
        try:
            self._proc.wait(timeout=2)
        except Exception:
            try:
                self._proc.kill()
            except Exception:
                pass

    def _start_windows(self, cwd: str, env: dict[str, str], rows: int, cols: int) -> None:
        from winpty import PtyProcess

        command = subprocess.list2cmdline(self.argv)
        self._proc = PtyProcess.spawn(command, cwd=cwd, env=env, dimensions=(rows, cols))

    def _start_unix(self, cwd: str, env: dict[str, str], rows: int, cols: int) -> None:
        import fcntl
        import pty
        import struct
        import termios

        master, slave = pty.openpty()
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
        self._proc = subprocess.Popen(
            self.argv,
            stdin=slave,
            stdout=slave,
            stderr=slave,
            cwd=cwd,
            env=env,
            start_new_session=True,
            close_fds=True,
        )
        os.close(slave)
        self._master = master

    def _read_unix(self) -> str | None:
        import select

        try:
            ready, _, _ = select.select([self._master], [], [], 0.2)
        except Exception:
            return ""
        if not ready:
            if not self.alive():
                return ""
            return None
        try:
            chunk = os.read(self._master, 4096)
        except OSError:
            return ""
        if not chunk:
            return ""
        return self._decoder.decode(chunk)


def _windows_shells() -> list[ShellProfile]:
    windir = Path(os.environ.get("SystemRoot", r"C:\Windows"))
    profiles: list[ShellProfile] = []
    cmd = windir / "System32" / "cmd.exe"
    profiles.append(ShellProfile("cmd", "Command Prompt", (str(cmd),), cmd.is_file()))
    powershell = windir / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    if powershell.is_file():
        profiles.append(ShellProfile("powershell", "PowerShell", (str(powershell), "-NoLogo"), True))
    pwsh = shutil.which("pwsh")
    if pwsh:
        profiles.append(ShellProfile("pwsh", "PowerShell 7", (pwsh, "-NoLogo"), True))
    wsl = shutil.which("wsl") or str(windir / "System32" / "wsl.exe")
    wsl_ok = Path(wsl).is_file()
    profiles.append(
        ShellProfile(
            "wsl",
            "Linux (WSL)",
            (wsl,),
            wsl_ok,
            "" if wsl_ok else "Windows Subsystem for Linux is not installed.",
        )
    )
    bash = _git_bash()
    if bash:
        profiles.append(ShellProfile("gitbash", "Git Bash", (bash, "--login", "-i"), True))
    return profiles


def _git_bash() -> str:
    names = ("ProgramFiles", "ProgramFiles(x86)", "LocalAppData")
    roots = [os.environ.get(name, "") for name in names]
    for root in roots:
        if not root:
            continue
        candidate = Path(root) / "Git" / "bin" / "bash.exe"
        if root.endswith("Local"):
            candidate = Path(root) / "Programs" / "Git" / "bin" / "bash.exe"
        if candidate.is_file():
            return str(candidate)
    found = shutil.which("bash")
    if found and "Git" in found:
        return found
    return ""


def _unix_shells() -> list[ShellProfile]:
    profiles: list[ShellProfile] = []
    seen: set[str] = set()
    default = os.environ.get("SHELL") or "/bin/bash"
    label = "Terminal" if sys.platform == "darwin" else "Linux terminal"
    candidates = [(label, default), ("bash", "/bin/bash"), ("zsh", "/bin/zsh"), ("sh", "/bin/sh")]
    for name, raw in candidates:
        resolved = raw if raw and Path(raw).is_file() else (shutil.which(raw) or "")
        if not resolved or resolved in seen:
            continue
        seen.add(resolved)
        profiles.append(ShellProfile(Path(resolved).name, name, (resolved,), True))
    return profiles
