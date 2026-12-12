"""Pruebas sin red, sin modelos y sin acceso al entorno del usuario."""

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from scripts import bootstrap


class InstallerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="whisper prueba Perú & 1 ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.venv = self.root / ".venv"
        self.python = self.venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        self.enterContext(
            patch.multiple(bootstrap, ROOT=self.root, VENV=self.venv, PYTHON=self.python)
        )
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))

    def test_repair_preserves_original_and_rejects_concurrent_install(self):
        self.venv.mkdir()
        (self.venv / "original").touch()
        with bootstrap.protect_environment(repair=True):
            self.assertFalse(self.venv.exists())
            self.venv.mkdir()
            with (
                self.assertRaisesRegex(RuntimeError, "en curso"),
                bootstrap.protect_environment(repair=False),
            ):
                self.fail("El bloqueo debe impedir otra instalación")
        self.assertTrue(next(self.root.glob(".venv.backup-*/original")).is_file())
        self.assertFalse((self.root / ".venv.install.lock").exists())

    def test_repair_restores_original_even_on_interrupt(self):
        self.venv.mkdir()
        (self.venv / "original").touch()
        with self.assertRaises(KeyboardInterrupt), bootstrap.protect_environment(repair=True):
            self.venv.mkdir()
            (self.venv / "partial").touch()
            raise KeyboardInterrupt
        self.assertTrue((self.venv / "original").is_file())
        self.assertTrue(next(self.root.glob(".venv.backup-incomplete-*/partial")).is_file())
        self.assertFalse((self.root / ".venv.install.lock").exists())

    def test_broken_environment_requires_explicit_repair(self):
        self.venv.mkdir()
        with (
            patch.object(bootstrap, "check_platform"),
            self.assertRaisesRegex(RuntimeError, "repair"),
        ):
            bootstrap.install("faster", False, False)
        self.assertTrue(self.venv.is_dir())

    def test_install_requires_only_selected_dependencies(self):
        self.venv.mkdir()
        self.enterContext(patch.object(bootstrap, "check_platform"))
        self.enterContext(patch.object(bootstrap, "ensure_ffmpeg"))
        self.enterContext(patch.object(bootstrap, "project_python", return_value=True))
        self.enterContext(
            patch.dict(
                os.environ,
                PIP_TARGET="global",
                PIP_EXTRA_INDEX_URL="other",
                HF_TOKEN="sentinel",
                FFREPORT="sentinel",
            )
        )
        for engine, diarization in (("openai", False), ("faster", False), ("faster", True)):
            with (
                self.subTest(engine=engine, diarization=diarization),
                patch("subprocess.run") as execute,
            ):
                bootstrap.install(engine, diarization, False)
                args, kwargs = execute.call_args_list[0]
                command = args[0]
                self.assertEqual(command[0], self.python)
                self.assertIn("--require-virtualenv", command)
                self.assertEqual(self.root / "requirements.txt" in command, engine == "openai")
                self.assertEqual(
                    self.root / "requirements-faster.txt" in command, engine == "faster"
                )
                self.assertEqual(self.root / "requirements-diarization.txt" in command, diarization)
                self.assertNotIn("HF_TOKEN", kwargs["env"])
                self.assertNotIn("FFREPORT", kwargs["env"])
                self.assertNotIn("PIP_TARGET", kwargs["env"])
                self.assertNotIn("PIP_EXTRA_INDEX_URL", kwargs["env"])

    @unittest.skipUnless(sys.platform in ("win32", "darwin"), "Solo instaladores de escritorio")
    def test_venv_and_pip_offline_twice(self):
        # Comprueba venv y pip reales. El archivo vacío evita descargas en CI.
        (self.root / "requirements-faster.txt").touch()
        with (
            patch.object(bootstrap, "ensure_ffmpeg"),
            patch.dict(bootstrap.MODULES, faster="json"),
            patch.dict(os.environ, PIP_NO_CACHE_DIR="1"),
        ):
            bootstrap.install("faster", False, False)
            self.assertTrue(self.python.is_file())
            marker = self.venv / "marker"
            marker.touch()
            with patch.object(bootstrap, "project_python", return_value=True):
                bootstrap.install("faster", False, False)
            self.assertTrue(marker.exists())
            self.assertTrue((self.root / "input").is_dir())
            self.assertTrue((self.root / "output").is_dir())

    def test_platform_selection(self):
        with (
            patch.object(sys, "platform", "darwin"),
            patch("platform.machine", return_value="x86_64"),
        ):
            self.assertEqual(bootstrap.default_engine(), "faster")
        with (
            patch.object(sys, "platform", "win32"),
            patch("sysconfig.get_platform", return_value="win-arm64"),
        ):
            self.assertEqual(bootstrap.default_engine(), "faster")
        with (
            patch.object(sys, "platform", "win32"),
            patch("sysconfig.get_platform", return_value="win-amd64"),
        ):
            self.assertEqual(bootstrap.default_engine(), "openai")

    def test_winget_refreshes_user_path_without_reopening_terminal(self):
        registry = MagicMock()
        registry.QueryValueEx.return_value = (str(self.root / "new"), 1)
        registry.ExpandEnvironmentStrings.side_effect = str
        manager = self.root / "winget.exe"
        installed = self.root / "new" / "ffmpeg.exe"
        for file in (manager, installed):
            file.parent.mkdir(exist_ok=True)
            file.touch(mode=0o700)
        with (
            patch.object(bootstrap, "WINDOWS", True),
            patch.dict(os.environ, PATH=str(self.root), LOCALAPPDATA=str(self.root)),
            patch.dict(sys.modules, winreg=registry),
            patch("subprocess.run") as execute,
        ):
            self.assertIsNone(bootstrap.executable("ffmpeg"))
            bootstrap.ensure_ffmpeg()
            command = execute.call_args_list[0].args[0]
            self.assertEqual(command[0], manager)
            self.assertIn("--disable-interactivity", command)
            self.assertIn("user", command)
            self.assertEqual(execute.call_args_list[1].args[0], [installed, "-version"])
            self.assertIn(str(self.root / "Microsoft/WinGet/Links"), os.get_exec_path())

    def test_first_run_allows_faster_or_cancel_without_installing_both(self):
        with (
            patch.object(bootstrap, "default_engine", return_value="openai"),
            patch.object(bootstrap, "install") as install,
            patch("subprocess.run") as run,
            patch("builtins.input", side_effect=["n", "f"]),
        ):
            bootstrap.run([], interactive=True)
            install.assert_not_called()
            run.assert_not_called()
            bootstrap.run([], interactive=True)
            install.assert_called_once_with("faster", False, False)
            self.assertEqual(run.call_args.args[0][0], self.python)

    def test_missing_ffmpeg_keeps_existing_faster_engine(self):
        with (
            patch.object(bootstrap, "project_python", return_value=True),
            patch("importlib.util.find_spec", side_effect=[None, True]),
            patch.object(bootstrap, "executable", return_value=None),
            patch.object(bootstrap, "refresh_windows_path"),
            patch.object(bootstrap, "install") as install,
            patch("builtins.input", return_value=""),
            patch("subprocess.run"),
        ):
            bootstrap.run([], interactive=True)
            install.assert_called_once_with("faster", False, False)

    def test_launcher_preserves_arguments_working_directory_and_status(self):
        source = Path(__file__).resolve().parents[1]
        launcher = "main.cmd" if os.name == "nt" else "main.command"
        for name in (launcher, "scripts/bootstrap.py"):
            target = self.root / name
            target.parent.mkdir(exist_ok=True)
            shutil.copy2(source / name, target)
        workdir = self.root / "src"
        workdir.mkdir()
        (workdir / "transcribir_whisper.py").write_text(
            "import json, os, sys\nprint(json.dumps([os.getcwd(), sys.argv[1:]]))\nsys.exit(23)\n",
            encoding="utf-8",
        )
        for args in ([], ["--no-interactivo", "Prueba á ! & 3.wav"], ["doctor"]):
            with self.subTest(args=args):
                result = subprocess.run(
                    [self.root / launcher, *args],
                    check=False,
                    cwd=workdir,
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    timeout=30,
                )
                self.assertEqual(result.returncode, 23, result.stderr)
                cwd, received = json.loads(result.stdout)
                self.assertEqual(Path(cwd).resolve(), workdir)
                self.assertEqual(received, args)
        self.assertFalse(self.venv.exists())
