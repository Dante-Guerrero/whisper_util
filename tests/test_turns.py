"""Agrupación y privacidad de turnos sin pesos ni dependencias nativas."""

import hashlib
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from whisper_util import turns
from whisper_util.types import Options, Segment, Transcript, Word


class TurnTests(unittest.TestCase):
    def test_cached_weights_require_pinned_revision_and_valid_digest(self):
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(turns, "hub_cache", return_value=Path(folder)),
        ):
            repo = Path(folder) / ("models--" + turns._REPO.replace("/", "--"))
            model = repo / "snapshots" / turns._REVISION / turns._FILE
            self.assertFalse(turns.turns_cached())
            model.parent.mkdir(parents=True)
            model.write_bytes(b"fixture")
            self.assertFalse(turns.turns_cached())
            with patch.object(turns, "_SHA256", hashlib.sha256(model.read_bytes()).hexdigest()):
                self.assertTrue(turns.turns_cached())
                with patch.object(turns, "_REVISION", "different"):
                    self.assertFalse(turns.turns_cached())

    def test_download_is_pinned_anonymous_offline_and_verified(self):
        with tempfile.TemporaryDirectory() as folder:
            model = Path(folder) / "test.onnx"
            model.write_bytes(b"fixture")
            download = Mock(return_value=model)
            digest = hashlib.sha256(model.read_bytes()).hexdigest()
            with patch.object(turns, "_SHA256", digest):
                self.assertEqual(turns._checkpoint(download, True), b"fixture")
                download.assert_called_once_with(
                    turns._REPO,
                    turns._FILE,
                    revision=turns._REVISION,
                    token=False,
                    local_files_only=True,
                    endpoint="https://huggingface.co",
                )
                model.write_bytes(b"corrupt")
                with self.assertRaisesRegex(RuntimeError, "SHA-256"):
                    turns._checkpoint(download, False)

    def test_no_secret_in_download_error(self):
        with self.assertRaisesRegex(RuntimeError, "WeSpeaker") as error:
            turns._checkpoint(Mock(side_effect=ValueError("dato privado")), True)
        self.assertNotIn("dato privado", str(error.exception))

    def test_missing_dependency_reports_selected_engine(self):
        with (
            patch.dict(os.environ),
            patch.dict(sys.modules, kaldi_native_fbank=None),
            self.assertRaisesRegex(RuntimeError, "install faster --turnos"),
        ):
            turns.load_turns(Options(engine="faster", group_turns=True))

    def test_normalization_and_group_count(self):
        a, b = (1.0, 0.0), (0.0, 1.0)
        self.assertIsNone(turns._unit((0.0, 0.0)))
        self.assertIsNone(turns._unit((float("nan"), 1.0)))
        self.assertEqual(turns._unit((2.0, 0.0)), a)
        self.assertEqual(turns._cluster([], 1, None), [])
        self.assertEqual(turns._cluster([a, b, a], 1, None), [0, 1, 0])
        self.assertEqual(turns._cluster([a, b, a], 1, 1), [0, 0, 0])
        self.assertEqual(turns._cluster([a, a], 2, 2), [0, 0])
        self.assertEqual(turns._cluster([a, (0.8, 0.6)], 1, None), [0, 0])
        self.assertEqual(turns._cluster([a, (0.8, 0.6)], 2, 2), [0, 1])

    def test_pauses_names_and_repeated_voice_without_changing_text(self):
        words = [Word(0, 1, "Hola"), Word(1.7, 3, " Perú."), Word(4, 5, " Adiós.")]
        text = "Hola Perú. Adiós."
        transcript = Transcript(text, "es", [Segment(0, 5, text, words)])
        options = Options(group_turns=True, speaker_names={2: "Invitada"})
        embed = Mock(side_effect=[(1.0, 0.0), (0.0, 1.0), (1.0, 0.0)])
        turns._assign(transcript, options, embed)
        speakers = ["INTERLOCUTOR 1", "Invitada", "INTERLOCUTOR 1"]
        self.assertEqual([s.speaker for s in transcript.segments], speakers)
        self.assertEqual([w.speaker for w in words], speakers)
        self.assertEqual("".join(s.text for s in transcript.segments), text)
        self.assertEqual(transcript.text, text)
        self.assertTrue(any("superpuestas" in w for w in transcript.warnings))

    def test_unaligned_words_never_replace_text(self):
        words = [Word(0, 1, "Primero"), Word(2, 3, " luego")]
        original = Segment(0, 3, "Primero, luego.", words)
        self.assertEqual(turns._parts(original), [original])

    def test_uncertain_speech_and_missing_names_are_reported(self):
        transcript = Transcript("A B", "es", [Segment(0, 1, "A"), Segment(2, 2.2, " B")])
        options = Options(group_turns=True, min_speakers=2, speaker_names={2: "Invitado"})
        turns._assign(transcript, options, Mock(side_effect=[(1.0,), None]))
        self.assertIsNone(transcript.segments[1].speaker)
        for message in ("sin voz", "mínimo", "nombre"):
            self.assertTrue(any(message in warning for warning in transcript.warnings))

    def test_speaker_numbers_restart_for_each_recording(self):
        options = Options(group_turns=True)
        for vector in ((1.0, 0.0), (0.0, 1.0)):
            transcript = Transcript("Hola", "es", [Segment(0, 2, "Hola")])
            turns._assign(transcript, options, Mock(return_value=vector))
            self.assertEqual(transcript.segments[0].speaker, "INTERLOCUTOR 1")
