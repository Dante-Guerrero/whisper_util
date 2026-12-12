"""Pruebas de CLI con directorios efímeros, sin acceso al material del usuario."""

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from whisper_util import cli, config, diagnostics, menu
from whisper_util.types import Options, Segment, Transcript


class CommandTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.prefs = self.root / ".whisper-util.json"
        self.source = self.root / "input"
        self.source.mkdir()
        self.output = self.root / "output"
        self.enterContext(patch.multiple(cli, ROOT=self.root, LOCAL_CONFIG=self.prefs))
        self.enterContext(
            patch.object(config.engines, "available_engines", return_value=["openai"])
        )
        self.load = self.enterContext(patch.object(cli.engines, "load_engine"))
        self.load.return_value.return_value = Transcript(
            "Prueba.", "es", [Segment(0, 1, "Prueba.")]
        )
        self.stdout = self.enterContext(redirect_stdout(io.StringIO()))
        self.stderr = self.enterContext(redirect_stderr(io.StringIO()))

    def test_empty_no_tty_no_model(self):
        with (
            patch("sys.stdin", io.StringIO("")),
            patch("builtins.input", side_effect=AssertionError),
        ):
            self.assertEqual(cli.main([]), 0)
        self.load.assert_not_called()
        self.assertIn("No hay archivos", self.stdout.getvalue())

    def test_legacy_args_formats_and_resume(self):
        source = self.source / "Prueba á ! &.mp3"
        source.write_bytes(b"test")
        flags = [
            "--input",
            "input",
            "--output",
            "destino",
            "--idioma",
            "Spanish",
            "--modelo",
            "large",
            "--formatos",
            "txt, md, srt,vtt,CSV,json",
            "--tiempos",
        ]
        self.assertEqual(cli.main(flags), 0)
        selected = self.load.call_args.args[0]
        self.assertEqual(selected.model, "large")
        self.assertEqual(selected.language, "es")
        for fmt in selected.formats:
            self.assertTrue((self.root / "destino" / f"{source.stem}.{fmt}").is_file())
        self.assertEqual(cli.main(flags + ["--sin-red"]), 0)
        self.load.assert_called_once()
        self.assertEqual(cli.main(flags + ["--reprocesar"]), 0)
        self.assertEqual(self.load.call_count, 2)

    def test_doctor_without_packages_or_valid_config(self):
        self.prefs.write_text('{"privado": "secreto"}', encoding="utf-8")
        with (
            patch.object(cli.engines, "available_engines", return_value=[]),
            patch.object(diagnostics, "probe", return_value=None),
            patch.object(diagnostics, "package_version", return_value=None),
            patch.object(cli.engines, "cached_models", return_value=[]),
        ):
            self.assertEqual(cli.main(["doctor"]), 1)
        output = self.stdout.getvalue()
        self.assertIn("FFmpeg", output)
        self.assertIn("install", output)
        self.assertIn("--sin-config", output)
        self.assertNotIn("secreto", output)
        self.assertFalse(self.output.exists())
        self.load.assert_not_called()

    def test_download_does_not_transcribe(self):
        self.assertEqual(cli.main(["descargar", "--motor", "faster", "--modelo", "turbo"]), 0)
        self.load.assert_called_once_with(Options(engine="faster", model="turbo"))
        self.load.return_value.assert_not_called()
        self.assertFalse(self.output.exists())

    def test_dry_run_and_explicit_paths(self):
        paths = [self.root / f"{name}.wav" for name in ("A", "B")]
        for path in paths:
            path.write_bytes(b"abc")
        self.assertEqual(cli.main([str(paths[0]), "--simular", str(paths[1])]), 0)
        self.assertIn("Previstos: 2", self.stdout.getvalue())
        self.assertFalse(self.output.exists())
        self.assertFalse(self.prefs.exists())
        self.load.assert_not_called()
        self.assertEqual(cli.main(["--simular", "--guardar"]), 2)
        self.assertEqual(cli.main(["--input", "input", str(paths[0])]), 2)

    def test_profiles_and_cli_override_local_preferences(self):
        self.prefs.write_text('{"modelo":"medium","idioma":"es","tiempos":true}', encoding="utf-8")
        (self.source / "a.wav").write_bytes(b"a")
        self.assertEqual(cli.main(["--perfil", "rapido", "--modelo", "small", "--no-tiempos"]), 0)
        self.load.assert_called_with(Options(model="small", language="es"))
        self.assertEqual(cli.main(["--perfil", "reunion", "--sin-config"]), 0)
        opts = self.load.call_args.args[0]
        self.assertTrue(opts.group_turns)
        self.assertTrue(opts.timestamps)
        self.assertEqual(opts.formats, ("txt", "json"))
        self.assertIsNone(opts.language)
        self.assertEqual(cli.main(["--no-interactivo", "--perfil", "rapido"]), 0)
        self.assertEqual(self.load.call_args.args[0].model, "tiny")

    def test_exported_preferences_omit_private_data(self):
        flags = [
            "--guardar",
            "--modelo",
            "small",
            "--canales",
            "--nombre",
            "1=CONFIDENCIAL",
            "--prompt",
            "privado",
            "--reprocesar",
            "--sin-red",
            "--formatos",
            "txt,md",
        ]
        self.assertEqual(cli.main(flags), 0)
        raw = self.prefs.read_text(encoding="utf-8")
        for private in ("CONFIDENCIAL", "privado", "reprocesar", str(self.root)):
            self.assertNotIn(private, raw)
        opts = config.make_options(config.read_config(self.prefs))
        self.assertTrue(opts.offline)
        self.assertEqual(opts.model, "small")
        self.assertTrue(opts.split_channels)
        self.assertEqual(opts.formats, ("txt", "md"))
        self.assertEqual(cli.main(["--config", str(self.prefs), "--con-red"]), 0)
        self.assertFalse(list(self.root.glob("tmp*")))

    def test_invalid_json_and_combinations(self):
        for raw in (
            "[1]",
            "{",
            '{"tiempos":"no"}',
            '{"prompt":"x"}',
            '{"modelo":null}',
            '{"formatos":[false]}',
            '{"motor":"otro"}',
            "x" * 65537,
        ):
            with self.subTest(raw=raw[:40]):
                self.prefs.write_text(raw, encoding="utf-8")
                self.assertEqual(cli.main(["--no-interactivo"]), 2)
        self.assertEqual(cli.main(["--sin-config"]), 0)
        for arguments in (
            ["--motor", "openai", "--vad"],
            ["--motor", "openai", "--dispositivo", "mps"],
            ["--modelo", "../evil.pt"],
            ["--idioma", "invalid"],
            ["--tarea", "translate", "--modelo", "turbo"],
            ["--formatos", "txt,html"],
            ["--max-voces", "0"],
            ["--nombre", "1=Ana"],
            ["--diarizacion", "--min-voces", "2", "--max-voces", "1"],
            ["--diarizacion", "--canales"],
            ["--canales", "--nombre", "3=nombre"],
            ["--diarizacion", "--nombre", "0=nombre"],
            ["--canales", "--nombre", "1=Ana", "--nombre", "1=Luis"],
            ["--bloque-minutos", "0"],
            ["--bloque-minutos", "1", "--diarizacion"],
        ):
            with self.subTest(argv=arguments):
                self.assertEqual(cli.main(["--sin-config", *arguments]), 2)
        self.load.assert_not_called()

    def test_menu_default_custom_and_exit(self):
        (self.source / "a.wav").write_bytes(b"a")
        with (
            patch("builtins.input", side_effect=["m", ""]),
            patch.object(menu, "recommend", return_value="base"),
        ):
            self.assertEqual(cli.main(["--menu"]), 0)
        self.assertIn("VRAM", self.stdout.getvalue())
        self.load.assert_called_once_with(Options())
        answers = ["5", "small", "español", "txt,json", "s", "no", "", "n", "s"]
        with patch("builtins.input", side_effect=answers):
            self.assertEqual(cli.main(["--menu"]), 0)
        self.assertEqual(json.loads(self.prefs.read_text(encoding="utf-8"))["idioma"], "es")
        self.assertEqual(self.load.call_args.args[0].formats, ("txt", "json"))
        with patch("builtins.input", return_value="q"):
            self.assertEqual(cli.main(["--menu"]), 0)
        self.assertEqual(self.load.call_count, 2)
        with patch("builtins.input", side_effect=KeyboardInterrupt):
            self.assertEqual(cli.main(["--menu"]), 130)

    def test_menu_tty_and_automatic_choice(self):
        with (
            patch("sys.stdin.isatty", return_value=True),
            patch("sys.stdout.isatty", return_value=True),
            patch("builtins.input", return_value="q") as ask,
        ):
            self.assertEqual(cli.main([]), 0)
            self.assertEqual(cli.main(["--no-interactivo"]), 0)
            ask.assert_called_once()
        with patch.object(menu, "available_memory", return_value=2**30):
            self.assertEqual(menu.recommend("openai"), "tiny")
        with (
            patch.object(menu, "available_memory", return_value=8 * 2**30),
            patch.object(cli.engines, "cached_models", return_value=["small"]),
        ):
            self.assertEqual(menu.recommend("openai"), "small")
        with patch.object(cli.engines, "available_engines", return_value=["faster"]):
            self.assertEqual(config.default_engine(), "faster")

    def test_cli_process_and_error_codes_without_site_packages(self):
        source = Path(__file__).resolve().parents[1] / "src" / "transcribir_whisper.py"
        recording = self.source / "A.mp3"
        recording.write_bytes(b"test")
        for flags, status in (
            (["--help"], 0),
            (["modelos"], 0),
            (["--simular"], 0),
            (["--modelo", "bad"], 2),
            (["--no-interactivo"], 1),
        ):
            with self.subTest(flags=flags):
                command = [
                    sys.executable,
                    "-E",
                    "-S",
                    "-X",
                    "utf8",
                    str(source),
                    *flags,
                    "--sin-config",
                    "--input",
                    str(recording),
                    "--output",
                    str(self.output),
                ]
                result = subprocess.run(
                    command,
                    stdin=subprocess.DEVNULL,
                    cwd=self.root,
                    env={**os.environ, "PATH": ""},
                    capture_output=True,
                    timeout=15,
                )
                self.assertEqual(result.returncode, status, result.stderr)
                self.assertNotIn(b"Traceback", result.stderr)

    def test_profile_explicit_voice_mode_and_prompt_file(self):
        prompt = self.root / "contexto.txt"
        prompt.write_text("  Vocabulario confidencial. ", encoding="utf-8-sig")
        (self.source / "a.wav").write_bytes(b"a")
        self.assertEqual(
            cli.main(
                [
                    "--perfil",
                    "reunion",
                    "--diarizacion",
                    "--nombre",
                    "1=Uno",
                    "--prompt-archivo",
                    str(prompt),
                ]
            ),
            0,
        )
        selected = self.load.call_args.args[0]
        self.assertTrue(selected.diarize)
        self.assertFalse(selected.group_turns)
        self.assertEqual(selected.initial_prompt, "Vocabulario confidencial.")
        self.assertNotIn("confidencial", self.stdout.getvalue() + self.stderr.getvalue())
        self.assertNotIn(
            "confidencial", (self.output / "a.whisper.json").read_text(encoding="utf-8")
        )

    def test_offer_turns_requires_interactive_work_and_network(self):
        with patch.object(menu, "offer_turns") as offer:
            self.assertEqual(cli.main(["--perfil", "reunion"]), 0)
            with patch("builtins.input", return_value="4"):
                self.assertEqual(cli.main(["--menu"]), 0)
            offer.assert_not_called()
            (self.source / "a.wav").write_bytes(b"a")
            self.assertEqual(cli.main(["--perfil", "reunion"]), 0)
            offer.assert_not_called()
            with patch("builtins.input", return_value="4"):
                self.assertEqual(cli.main(["--menu", "--reprocesar"]), 0)
            self.assertTrue(offer.call_args.args[0].group_turns)
        with patch("builtins.input", side_effect=AssertionError):
            menu.offer_turns(Options(group_turns=True, offline=True))

    def test_tty_recovers_invalid_preferences_without_rewriting(self):
        with (
            patch("sys.stdin.isatty", return_value=True),
            patch("sys.stdout.isatty", return_value=True),
        ):
            raw = '{"modelo":"invalido"}'
            self.prefs.write_text(raw, encoding="utf-8")
            with patch("builtins.input", return_value="q"):
                self.assertEqual(cli.main([]), 0)
            self.assertEqual(self.prefs.read_text(encoding="utf-8"), raw)
            self.prefs.write_text(
                '{"motor":"faster","vad":true,"dispositivo":"mps"}', encoding="utf-8"
            )
            (self.source / "a.wav").write_bytes(b"a")
            with patch("builtins.input", side_effect=["s", "1"]):
                self.assertEqual(cli.main([]), 0)
            self.load.assert_called_once_with(Options(model="tiny"))

    def test_offline_diagnostic_caches(self):
        with (
            patch.object(diagnostics, "probe", return_value="cpu"),
            patch.object(diagnostics.engines, "find_ffmpeg", return_value="ffmpeg"),
            patch.object(diagnostics, "package_version", return_value="1"),
            patch.object(diagnostics.engines, "cached_models", return_value=["base"]),
            patch.object(sys, "prefix", str(self.root)),
            patch("whisper_util.diarization.community_cached", return_value=False),
            patch("whisper_util.turns.turns_cached", return_value=True),
        ):
            self.assertEqual(cli.main(["doctor", "--diarizacion", "--sin-red"]), 1)
            self.assertEqual(cli.main(["doctor", "--turnos", "--sin-red"]), 0)
            self.assertIn("WeSpeaker verificado", self.stdout.getvalue())
        self.assertFalse(self.output.exists())

    def test_interactive_preview_suppresses_model_and_preferences(self):
        (self.source / "a.wav").write_bytes(b"a")
        with patch("builtins.input", return_value="p"):
            self.assertEqual(cli.main(["--menu"]), 0)
        self.assertIn("Previstos: 1", self.stdout.getvalue())
        self.assertFalse(self.output.exists())
        self.load.assert_not_called()

    def test_pasted_paths_preserve_spaces_and_unicode(self):
        a = self.source / "audio árabe.wav"
        b = self.source / "segunda voz.wav"
        for path in (a, b):
            path.write_bytes(b"audio")
        self.assertEqual(menu._dropped_paths(str(a)), [a])
        self.assertEqual(menu._dropped_paths(f'"{a}" "{b}"'), [a, b])
        if os.name != "nt":
            self.assertEqual(menu._dropped_paths(str(a).replace(" ", "\\ ")), [a])

    def test_recommend_local_tiny_when_base_missing(self):
        with (
            patch.object(menu, "available_memory", return_value=6 * 2**30),
            patch.object(cli.engines, "cached_models", return_value=["tiny"]),
        ):
            self.assertEqual(menu.recommend("faster"), "tiny")
