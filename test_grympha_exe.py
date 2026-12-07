"""Grympha.exe starter: finds Python 3.11 like START_APP.cmd and opens launcher.py."""
import subprocess
import unittest
from pathlib import Path
from types import SimpleNamespace

import grympha_exe


class FindPython(unittest.TestCase):
    def test_skips_missing_and_wrong_pythons(self):
        tried = []

        def run(cmd, **kw):
            tried.append(cmd[0])
            if cmd[0] == 'py':
                raise FileNotFoundError('no py launcher')
            if cmd[0] == 'python':
                return SimpleNamespace(returncode=0, stdout='C:\\Py311\\python.exe\n')
            return SimpleNamespace(returncode=1, stdout='')      # LocalAppData copy: wrong version
        self.assertEqual(grympha_exe.find_python(run), Path('C:\\Py311\\python.exe'))
        self.assertEqual(len(tried), 3)

    def test_none_when_nothing_fits(self):
        def run(cmd, **kw):
            raise subprocess.TimeoutExpired(cmd, 20)
        self.assertIsNone(grympha_exe.find_python(run))


if __name__ == '__main__':
    unittest.main()
