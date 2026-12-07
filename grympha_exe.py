"""Grympha.exe: opens launcher.py in this folder with Python 3.11, searched the same way as START_APP.cmd.

Built by build_exe.cmd. The launcher itself stays a .py file, so Quick update / git pull keeps working
and the .exe never needs rebuilding for launcher changes. START_APP.cmd still works and shows install help.
"""
import ctypes
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(sys.executable if getattr(sys, 'frozen', False) else __file__).resolve().parent
CHECK = 'import sys,struct,tkinter; assert sys.version_info[:2]==(3,11) and struct.calcsize("P")==8; print(sys.executable)'
NO_WINDOW = 0x08000000
TITLE = 'Grympha Trading Desk'


def candidates():
    yield ['py', '-3.11']
    yield [os.path.expandvars(r'%LocalAppData%\Programs\Python\Python311\python.exe')]
    yield ['python']


def find_python(run=subprocess.run):
    """Path of the first Python 3.11 64-bit with tkinter, or None."""
    for cmd in candidates():
        try:
            r = run(cmd + ['-c', CHECK], capture_output=True, text=True, timeout=20, creationflags=NO_WINDOW)
        except (OSError, subprocess.SubprocessError):
            continue
        out = (r.stdout or '').strip().splitlines()
        if r.returncode == 0 and out:
            return Path(out[-1])
    return None


def say(text):
    ctypes.windll.user32.MessageBoxW(None, text, TITLE, 0x10)


def main(argv=()):
    launcher = HERE / 'launcher.py'
    if not launcher.is_file():
        say(f'launcher.py was not found next to Grympha.exe ({HERE}).\n\nKeep Grympha.exe in the bot folder.')
        return 1
    py = find_python()
    if py is None:
        say('Python 3.11 64-bit with Tcl/Tk was not found.\n\nDouble-click START_APP.cmd for the install steps.')
        return 1
    pyw = py.with_name('pythonw.exe')   # no console window; the launcher shows its own errors
    subprocess.Popen([str(pyw if pyw.is_file() else py), str(launcher), *argv], cwd=str(HERE),
                     creationflags=0 if pyw.is_file() else NO_WINDOW)
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
