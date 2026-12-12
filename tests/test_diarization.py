"""Alineación sintética y contrato de Community-1 sin solicitar pesos restringidos."""

import hashlib
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from whisper_util import diarization
from whisper_util.types import Options, Segment, Transcript, Word


def prediction(turns, overlap=0.0):
    output = Mock()
    output.exclusive_speaker_diarization.itertracks.return_value = [
        (SimpleNamespace(start=start, end=end), None, speaker) for start, end, speaker in turns
    ]
    output.speaker_diarization.get_overlap.return_value.duration.return_value = overlap
    return output


class AssignmentTests(unittest.TestCase):
    def test_brief_response_is_kept_and_names_follow_first_appearance(self):
        words = [Word(0, 1, "¿Bien?"), Word(1, 1.2, " Sí."), Word(1.2, 2, " Gracias.")]
        text = "¿Bien? Sí. Gracias."
        transcript = Transcript(text, "es", [Segment(0, 2, text, words)])
        output = prediction([(0, 1, "B"), (1, 1.2, "A"), (1.2, 2, "B")])
        diarization._assign(transcript, output, {1: "Anfitrión"})
        self.assertEqual(
            [s.speaker for s in transcript.segments], ["Anfitrión", "INTERLOCUTOR 2", "Anfitrión"]
        )
        self.assertEqual("".join(s.text for s in transcript.segments), text)
        self.assertEqual(transcript.text, text)
        self.assertEqual(words[1].speaker, "INTERLOCUTOR 2")

    def test_no_turns_preserves_text_without_fabricating_speaker(self):
        transcript = Transcript("Hola", "es", [Segment(0, 1, "Hola")])
        diarization._assign(transcript, prediction([]), {})
        self.assertIsNone(transcript.segments[0].speaker)
        self.assertTrue(transcript.warnings)

    def test_aggregate_overlap_and_warn_about_unassigned_speech(self):
        transcript = Transcript("Uno Dos", "es", [Segment(0, 3, "Uno"), Segment(4, 5, " Dos")])
        output = prediction([(0, 1, "x"), (1, 2, "y"), (2, 3, "x")], overlap=0.3)
        diarization._assign(transcript, output, {3: "Persona"})
        self.assertEqual(transcript.segments[0].speaker, "INTERLOCUTOR 1")
        self.assertIsNone(transcript.segments[1].speaker)
        self.assertTrue(any("simultáneas" in note for note in transcript.warnings))
        self.assertTrue(any("incierta" in note for note in transcript.warnings))

    def test_misaligned_words_do_not_replace_original_text(self):
        text = "Sí. ¡Hola!"
        transcript = Transcript(
            text, "es", [Segment(0, 2, text, [Word(0, 1, "Sí"), Word(1, 2, " Hola")])]
        )
        diarization._assign(transcript, prediction([(0, 1, "A"), (1, 2, "B")]), {})
        self.assertEqual(len(transcript.segments), 1)
        self.assertEqual(transcript.segments[0].text, text)
        self.assertTrue(transcript.warnings)


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.hub = Mock()
        self.lib = Mock()
        self.torch = Mock()
        self.enterContext(
            patch.dict(
                sys.modules,
                {
                    "torch": self.torch,
                    "huggingface_hub": self.hub,
                    "pyannote.audio": self.lib,
                },
            )
        )
        self.enterContext(patch.dict(os.environ, {"HF_TOKEN": "valor-sintético"}))
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(diarization, "_snapshot", return_value=self.root))
        self.hub.snapshot_download.return_value = str(self.root)
        (self.root / "config.yaml").write_bytes(b"test")
        (self.root / "model.bin").write_bytes(b"dummy")
        self.enterContext(
            patch.object(
                diarization,
                "_CONFIG_BLOB",
                hashlib.sha1(b"blob 4\0test", usedforsecurity=False).hexdigest(),
            )
        )
        self.enterContext(
            patch.object(
                diarization, "_WEIGHTS", {"model.bin": hashlib.sha256(b"dummy").hexdigest()}
            )
        )

    def test_offline_inference_uses_local_snapshot_no_credentials_and_mono_waveform(self):
        pipeline = self.lib.Pipeline.from_pretrained.return_value
        pipeline.return_value = prediction([(0, 2, "A")])
        options = Options(diarize=True, min_speakers=1, max_speakers=3, offline=True)
        diarize = diarization.load_diarizer(options)
        self.lib.Pipeline.from_pretrained.assert_called_once_with(str(self.root))
        self.hub.snapshot_download.assert_not_called()
        self.assertTrue(diarization.community_cached())
        self.assertEqual(os.environ["PYANNOTE_METRICS_ENABLED"], "0")
        transcript = Transcript("Hola", "es", [Segment(0, 1, "Hola")])
        diarize(object(), transcript)
        self.assertEqual(transcript.segments[0].speaker, "INTERLOCUTOR 1")
        self.assertEqual(pipeline.call_args.args[0]["sample_rate"], 16000)
        self.assertEqual(pipeline.call_args.kwargs, {"min_speakers": 1, "max_speakers": 3})

    def test_access_error_keeps_credentials_out_of_message(self):
        (self.root / "config.yaml").unlink()
        self.hub.snapshot_download.side_effect = RuntimeError("valor-sintético")
        with self.assertRaisesRegex(RuntimeError, "HF_TOKEN") as error:
            diarization.load_diarizer(Options(diarize=True))
        self.assertNotIn("valor-sintético", str(error.exception))
        self.lib.Pipeline.from_pretrained.assert_not_called()

    def test_offline_missing_model_never_calls_hub_even_with_token(self):
        (self.root / "model.bin").unlink()
        self.assertFalse(diarization.community_cached())
        with self.assertRaisesRegex(RuntimeError, "sin-red"):
            diarization.load_diarizer(Options(offline=True, diarize=True))
        self.hub.snapshot_download.assert_not_called()

    def test_damaged_files_never_reach_pipeline(self):
        for name in ("model.bin", "config.yaml"):
            with self.subTest(name=name):
                path = self.root / name
                original = path.read_bytes()
                path.write_bytes(b"otro")
                with self.assertRaises(RuntimeError):
                    diarization.load_diarizer(Options(diarize=True))
                self.lib.Pipeline.from_pretrained.assert_not_called()
                path.write_bytes(original)

    def test_missing_optional_library_has_recovery_message(self):
        with patch.dict(sys.modules, {"pyannote.audio": None}):
            with self.assertRaisesRegex(RuntimeError, "install faster --diarizacion"):
                diarization.load_diarizer(Options(engine="faster", diarize=True))
        self.hub.snapshot_download.assert_not_called()
