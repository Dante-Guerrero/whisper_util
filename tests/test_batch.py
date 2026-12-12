import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

from whisper_util import batch
from whisper_util.exporters import FORMATS
from whisper_util.types import Options, Segment, Transcript


class BatchTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.source = self.root / "entrada de prueba"
        self.source.mkdir()
        self.output = self.root / "resultados ñ & +"
        self.result = Transcript("texto privado", "es", [Segment(0, 1, "texto privado")])
        self.transcribe = Mock(return_value=self.result)
        self.load = Mock(return_value=self.transcribe)

    def audio(self, name="a.wav", data=b"demo"):
        path = self.source / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def process(self, options=None, *, inputs=None, **kwargs):
        self.out, self.err = io.StringIO(), io.StringIO()
        with redirect_stdout(self.out), redirect_stderr(self.err):
            return batch.run_batch(
                inputs or [self.source], self.output, options or Options(), self.load, **kwargs
            )

    def test_empty_directory_and_unsupported_files(self):
        other = self.audio("apuntes.txt")
        self.assertEqual(self.process(), 0)
        self.assertIn("No hay archivos nuevos", self.out.getvalue())
        self.assertEqual(self.process(inputs=[other, self.source / "ausente"]), 1)
        self.load.assert_not_called()

    def test_duplicate_paths_mixed_names_with_optional_recursion(self):
        first = self.audio("Reunión [1].mp3")
        second = self.audio("Reunión [1].WAV")
        nested = self.audio("anexos/Reunión [1].WAV")
        self.assertEqual(self.process(inputs=[first, self.source, second, self.source]), 0)
        self.assertEqual(self.transcribe.call_count, 2)
        self.load.assert_called_once()
        self.assertEqual(self.process(recursive=True), 0)
        self.assertEqual(self.transcribe.call_count, 3)
        self.transcribe.assert_called_with(nested)
        self.assertEqual(len(list(self.output.glob("*.txt"))), 3)
        self.assertEqual(self.process(inputs=[nested, first, second]), 0)
        self.assertEqual(self.load.call_count, 2)

    def test_all_formats_private_metadata_and_idempotence(self):
        self.audio()
        options = Options(
            formats=FORMATS, initial_prompt="clave interna", speaker_names={1: "Persona privada"}
        )
        self.assertEqual(self.process(options), 0)
        for fmt in FORMATS:
            self.assertTrue((self.output / f"a.{fmt}").is_file())
        metadata = (self.output / "a.whisper.json").read_text(encoding="utf-8")
        self.assertEqual(set(json.loads(metadata)["outputs"]), set(FORMATS))
        for secret in ("clave interna", "Persona privada", "texto privado", str(self.source)):
            self.assertNotIn(secret, metadata)
            self.assertNotIn(secret, self.out.getvalue() + self.err.getvalue())
        self.assertEqual(self.process(replace(options, offline=True, formats=FORMATS[::-1])), 0)
        self.load.assert_called_once()
        self.assertIn("Omitidos: 1", self.out.getvalue())

    def test_legacy_results_changes_and_missing_version_numbers(self):
        audio = self.audio()
        self.output.mkdir()
        legacy = self.output / "a.txt"
        legacy.write_text("edición antigua", encoding="utf-8")
        self.assertEqual(self.process(), 0)
        self.assertEqual(legacy.read_text(encoding="utf-8"), "edición antigua")
        self.assertTrue((self.output / "a.wav.txt").exists())
        self.assertEqual(self.process(Options(model="small")), 0)
        self.assertTrue((self.output / "a.wav.2.txt").exists())
        old = audio.stat()
        audio.write_bytes(b"otra")
        os.utime(audio, ns=(old.st_atime_ns, old.st_mtime_ns))
        self.assertEqual(self.process(Options(model="small")), 0)
        self.assertTrue((self.output / "a.wav.3.txt").exists())
        (self.output / "a.wav.2.whisper.json").unlink()
        (self.output / "a.wav.2.txt").unlink()
        self.assertEqual(self.process(Options(model="small")), 0)
        self.assertEqual(self.transcribe.call_count, 3)
        self.assertEqual(self.process(Options(model="small"), force=True), 0)
        self.assertEqual(self.transcribe.call_count, 4)

    def test_edits_missing_formats_and_corrupt_manifests(self):
        self.audio()
        options = Options(formats=("txt", "json"))
        self.assertEqual(self.process(options), 0)
        edited = self.output / "a.txt"
        edited.write_text("cambios", encoding="utf-8")
        self.assertEqual(self.process(options), 0)
        self.assertEqual(edited.read_text(encoding="utf-8"), "cambios")
        (self.output / "a.wav.json").unlink()
        self.assertEqual(self.process(options), 0)
        corrupt = self.output / "a.wav.2.whisper.json"
        corrupt.write_text("{", encoding="utf-8")
        self.assertEqual(self.process(options), 0)
        self.assertEqual(corrupt.read_text(encoding="utf-8"), "{")
        self.assertEqual(self.transcribe.call_count, 4)

    def test_dry_run_reserves_names_without_writes(self):
        self.audio("a.mp3")
        self.audio("a.wav")
        self.assertEqual(self.process(dry_run=True), 0)
        self.assertFalse(self.output.exists())
        self.assertIn("a.wav.txt", self.out.getvalue())
        self.assertIn("Previstos: 2", self.out.getvalue())
        self.load.assert_not_called()

    def test_dry_run_accounts_for_manifest_and_json_name_collisions(self):
        self.audio("a.mp3")
        self.audio("a.whisper.wav")
        self.assertEqual(self.process(Options(formats=("json",)), dry_run=True), 0)
        self.assertIn("a.whisper.wav.json", self.out.getvalue())
        self.assertFalse(self.output.exists())

    def test_case_collisions_predict_same_output_in_dry_run(self):
        self.audio("A.mp3")
        self.audio("a.wav")
        self.assertEqual(self.process(dry_run=True), 0)
        self.assertIn("a.wav.txt", self.out.getvalue())
        self.assertEqual(self.process(), 0)
        self.assertTrue((self.output / "a.wav.txt").is_file())

    def test_incompatible_volume_detected_before_engine_load(self):
        self.audio()
        with patch.object(batch, "_publish", side_effect=OSError("no soportado")):
            self.assertEqual(self.process(), 1)
        self.load.assert_not_called()
        self.assertIn("--output", self.err.getvalue())
        self.assertFalse(list(self.output.glob(".whisper-*")))

    @unittest.skipIf(os.name == "nt", "Windows no admite caracteres de control en nombres.")
    def test_control_characters_are_not_printed(self):
        self.audio("datos\x1b[2J.wav")
        self.assertEqual(self.process(), 0)
        self.assertNotIn("\x1b", self.out.getvalue() + self.err.getvalue())

    def test_corrupt_and_empty_files_do_not_stop_batch(self):
        self.audio("a.wav", b"")
        self.audio("b.wav")
        self.audio("c.wav")
        self.transcribe.side_effect = [ValueError("sin pista de audio"), self.result]
        self.assertEqual(self.process(), 1)
        self.assertIn("Errores: 2", self.out.getvalue())
        self.assertTrue((self.output / "c.txt").exists())
        self.assertEqual(self.transcribe.call_count, 2)

    def test_bounded_retries_and_failed_initialization(self):
        self.audio("a.wav")
        self.audio("b.wav")
        self.load.side_effect = OSError("motor incompleto")
        self.assertEqual(self.process(retries=2), 1)
        self.load.assert_called_once()
        self.transcribe.assert_not_called()
        self.load.side_effect = None
        error = RuntimeError("temporal")
        self.transcribe.side_effect = [error, self.result, error, error]
        self.assertEqual(self.process(retries=1), 1)
        self.assertEqual(self.transcribe.call_count, 4)
        self.assertTrue((self.output / "a.txt").is_file())
        self.assertFalse((self.output / "b.txt").exists())

    def test_mutating_input_never_marked_complete(self):
        self.audio()

        def mutate(path):
            path.write_bytes(b"otra grabacion")
            return self.result

        self.transcribe.side_effect = mutate
        self.assertEqual(self.process(), 1)
        self.assertFalse((self.output / "a.txt").exists())
        self.assertFalse((self.output / "a.whisper.json").exists())

    def test_input_replaced_during_model_load_is_not_transcribed(self):
        path = self.audio()

        def load(options):
            path.write_bytes(b"reemplazo")
            return self.transcribe

        self.load.side_effect = load
        self.assertEqual(self.process(), 1)
        self.transcribe.assert_not_called()

    def test_silence_is_complete_even_with_empty_text_file(self):
        self.audio()
        self.transcribe.return_value = Transcript("", "es", [])
        self.assertEqual(self.process(), 0)
        self.assertEqual((self.output / "a.txt").read_bytes(), b"")
        self.assertEqual(self.process(), 0)
        self.transcribe.assert_called_once()

    def test_preparation_failure_leaves_no_partial_export(self):
        self.audio()
        self.transcribe.return_value = Transcript("sin intervalos", "es", [])
        self.assertEqual(self.process(Options(formats=("txt", "srt"))), 1)
        self.assertEqual({p.name for p in self.output.iterdir()}, {".whisper.lock"})

    def test_interruption_preserves_published_files_and_allows_resumption(self):
        self.audio()
        publish = batch._publish

        def interrupt(source, target):
            if target.name == "a.whisper.json":
                raise KeyboardInterrupt
            publish(source, target)

        with patch.object(batch, "_publish", side_effect=interrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.process()
        self.assertFalse((self.output / "a.whisper.json").exists())
        self.assertEqual(self.process(), 0)
        self.assertTrue((self.output / "a.txt").exists())
        self.assertTrue((self.output / "a.wav.whisper.json").exists())
        self.assertFalse(list(self.output.glob(".whisper-*")))

    def test_no_clobber_if_destination_appears_during_transcription(self):
        self.audio()
        target = self.output / "a.txt"

        def race(path):
            target.write_bytes(b"manual")
            return self.result

        self.transcribe.side_effect = race
        self.assertEqual(self.process(), 1)
        self.assertEqual(target.read_bytes(), b"manual")
        self.assertFalse((self.output / "a.whisper.json").exists())

    def test_odd_stems_cannot_escape_output(self):
        paths = [self.audio("..mp3"), self.audio("...wav")]
        self.assertEqual(self.process(), 0)
        # Python 3.14 ya no asigna una extensión a estos nombres.
        recognized = sum(path.suffix in batch.EXTENSIONS for path in paths)
        self.assertEqual(len(list(self.output.glob("*.txt"))), recognized)
        self.assertFalse(list(self.root.glob("*.txt")))
        self.assertEqual(self.process(Options(formats=("../mal",))), 1)

    def test_long_file_names_are_shortened_consistently(self):
        try:
            self.audio("a" * 230 + ".flac")
        except OSError as exc:
            self.skipTest(f"El sistema no admite esta longitud de ruta: {exc}")
        self.assertEqual(self.process(), 0)
        self.assertEqual(self.process(), 0)
        self.transcribe.assert_called_once()
        self.assertEqual(len(list(self.output.glob("*.txt"))), 1)

    def test_symlinks_excluded_from_discovery_and_preserved_on_export(self):
        external = self.root / "fuera.wav"
        external.write_bytes(b"externo")
        self.output.mkdir()
        try:
            (self.source / "externo.wav").symlink_to(external)
            (self.source / "bucle").symlink_to(self.source, target_is_directory=True)
            (self.output / "a.txt").symlink_to(external)
        except OSError as exc:
            self.skipTest(f"El sistema restringe los enlaces simbólicos: {exc}")
        self.audio()
        self.assertEqual(self.process(recursive=True), 0)
        self.transcribe.assert_called_once()
        self.assertTrue((self.output / "a.wav.txt").is_file())
        self.assertEqual(external.read_bytes(), b"externo")

    def test_other_process_cannot_use_locked_output(self):
        self.audio()
        command = (
            "import sys; from pathlib import Path; from whisper_util.batch import _lock; "
            "lock = _lock(Path(sys.argv[1])); lock.__enter__()"
        )
        env = {**os.environ, "PYTHONPATH": str(Path(batch.__file__).resolve().parents[1])}
        with batch._lock(self.output):
            child = subprocess.run(
                [sys.executable, "-B", "-c", command, str(self.output)],
                env=env,
                capture_output=True,
                timeout=10,
            )
            self.assertNotEqual(child.returncode, 0)
            self.assertIn(b"bloquear la salida", child.stderr)
        self.assertEqual(self.process(), 0)
