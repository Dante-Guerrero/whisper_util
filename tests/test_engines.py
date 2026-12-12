"""Sin red, modelos ni dependencias pesadas. FFmpeg se ejercita cuando está disponible."""

import hashlib
import io
import os
import subprocess
import sys
import tempfile
import unittest
import wave
from contextlib import redirect_stderr
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

from whisper_util import audio, engines, models
from whisper_util.types import Options, Segment, Transcript, Word


class CatalogTests(unittest.TestCase):
    def test_language_aliases(self):
        for name in ("Spanish", "Castellano", " español ", "ES"):
            self.assertEqual(engines.normalize_language(name), "es")
        self.assertEqual(engines.normalize_language("English"), "en")
        self.assertEqual(engines.normalize_language("haw"), "haw")
        self.assertIsNone(engines.normalize_language("auto"))
        with self.assertRaises(ValueError):
            engines.normalize_language("xx")

    def test_catalog_never_accepts_paths_or_arbitrary_hub_ids(self):
        for model in ("./tiny.pt", "otro/repo", "../base", "tiny.en"):
            with self.subTest(model=model), self.assertRaises(ValueError):
                engines.load_engine(Options(engine="faster", model=model))
        fake = SimpleNamespace(available_models=lambda: ["small", "tiny.en"])
        with patch.dict(sys.modules, {"whisper": fake}):
            self.assertEqual(engines.models("openai"), ["small"])

    def test_invalid_combinations_fail_before_download(self):
        for options in (
            Options(task="translate", model="large-v3-turbo"),
            Options(language="yue"),
            Options(vad=True),
            Options(device="mps"),
            Options(device="desconocido"),
        ):
            with self.subTest(options=options), self.assertRaises(ValueError):
                engines.load_engine(options)

    def test_runtime_installation_check_is_lazy(self):
        with patch("importlib.util.find_spec", side_effect=[None, object()]):
            self.assertEqual(engines.available_engines(), ["faster"])


class CacheTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "XDG_CACHE_HOME": str(self.root),
                    "HF_HUB_CACHE": str(self.root),
                },
            )
        )
        self.network = self.enterContext(patch("urllib.request.urlopen"))
        self.enterContext(redirect_stderr(io.StringIO()))
        self.checkpoint = self.root / "whisper" / "large-v3.pt"
        self.checkpoint.parent.mkdir()
        self.content = b"synthetic"
        self.digest = hashlib.sha256(self.content).hexdigest()
        self.whisper = SimpleNamespace(
            _MODELS={
                "large": f"https://openaipublic.azureedge.net/main/whisper/models/{self.digest}/large-v3.pt"
            }
        )
        self.hub = Mock()
        self.enterContext(patch.dict(sys.modules, {"huggingface_hub": self.hub}))
        self.enterContext(patch.dict(models._FASTER, {"tiny": ("a" * 40, self.digest)}))
        self.snapshot = (
            self.root / "models--Systran--faster-whisper-tiny" / "snapshots" / ("a" * 40)
        )
        self.snapshot.mkdir(parents=True)

    def test_missing_or_corrupt_offline_never_opens_network(self):
        with self.assertRaisesRegex(RuntimeError, "Falta"):
            models.openai_checkpoint(self.whisper, "large", offline=True)
        self.checkpoint.write_bytes(b"alterado")
        for offline in (False, True):
            with self.assertRaisesRegex(RuntimeError, "SHA-256"):
                models.openai_checkpoint(self.whisper, "large", offline)
        self.assertEqual(self.checkpoint.read_bytes(), b"alterado")
        self.network.assert_not_called()

    def test_download_publishes_only_after_integrity_check(self):
        self.network.side_effect = [io.BytesIO(b"partial"), io.BytesIO(self.content)]
        with self.assertRaises(RuntimeError):
            models.openai_checkpoint(self.whisper, "large", False)
        self.assertEqual(list(self.checkpoint.parent.iterdir()), [])
        self.assertEqual(models.openai_checkpoint(self.whisper, "large", False), self.checkpoint)
        self.assertEqual(self.checkpoint.read_bytes(), self.content)
        self.assertEqual(models.cached_models("openai"), ["large-v3", "large"])

    def test_existing_symlink_only_read_when_valid(self):
        target = self.root / "external.pt"
        try:
            self.checkpoint.symlink_to(target)
        except OSError:
            self.skipTest("Esta cuenta no puede crear enlaces simbólicos.")
        with self.assertRaises(RuntimeError):
            models.openai_checkpoint(self.whisper, "large", False)
        self.assertFalse(target.exists())
        target.write_bytes(self.content)
        self.assertEqual(models.openai_checkpoint(self.whisper, "large", True), target)
        self.network.assert_not_called()

    def test_offline_faster_requires_tokenizer_and_valid_weights(self):
        options = Options(model="tiny", engine="faster", offline=True)
        for name in ("config.json", "vocabulary.txt", "model.bin"):
            (self.snapshot / name).write_bytes(self.content)
        self.assertEqual(models.cached_models("faster"), [])
        with self.assertRaises(RuntimeError):
            models.faster_snapshot(options)
        (self.snapshot / "tokenizer.json").write_bytes(self.content)
        self.assertEqual(models.faster_snapshot(options), self.snapshot)
        self.assertEqual(models.cached_models("faster"), ["tiny"])
        (self.snapshot / "model.bin").write_bytes(b"alterado")
        with self.assertRaisesRegex(RuntimeError, "SHA-256"):
            models.faster_snapshot(options)
        self.hub.snapshot_download.assert_not_called()

    def test_faster_download_is_pinned_and_does_not_request_token(self):
        for name in models._faster_files("tiny"):
            (self.root / name).write_bytes(self.content)
        self.hub.snapshot_download.return_value = str(self.root)
        models.faster_snapshot(Options(model="tiny", engine="faster"))
        args, kwargs = self.hub.snapshot_download.call_args
        self.assertEqual(args, ("Systran/faster-whisper-tiny",))
        self.assertEqual(kwargs["revision"], "a" * 40)
        self.assertIs(kwargs["token"], False)


class InferenceTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ))
        self.enterContext(patch.object(engines, "require_ffmpeg"))
        self.enterContext(redirect_stderr(io.StringIO()))
        self.audio = Mock()
        self.audio.any.return_value = True

    def test_openai_converts_segments_and_never_echoes_text(self):
        model = Mock()
        model.transcribe.return_value = {
            "text": " Hola",
            "language": "es",
            "segments": [
                {
                    "start": 0,
                    "end": 1,
                    "text": " Hola",
                    "words": [{"start": 0, "end": 1, "word": " Hola"}],
                }
            ],
        }
        options = Options(language="Spanish", word_timestamps=True, initial_prompt="Prueba")
        output = engines._infer(model, self.audio, options, "cpu")
        self.assertEqual(output.segments[0].words, [Word(0, 1, " Hola")])
        self.assertEqual(output.text, "Hola")
        kwargs = model.transcribe.call_args.kwargs
        self.assertEqual(kwargs["language"], "es")
        self.assertEqual(kwargs["initial_prompt"], "Prueba")
        self.assertFalse(kwargs["fp16"])
        self.assertIsNone(kwargs["verbose"])

    def test_faster_iteration_and_vad(self):
        model = Mock()
        segment = SimpleNamespace(start=0.1, end=2.0, text=" Voz", words=None)
        model.transcribe.return_value = (iter([segment]), SimpleNamespace(language="es"))
        output = engines._infer(model, self.audio, Options(engine="faster", vad=True), "mps")
        self.assertTrue(model.transcribe.call_args.kwargs["vad_filter"])
        self.assertEqual(output, Transcript("Voz", "es", [Segment(0.1, 2.0, " Voz")], device="mps"))

    def test_cuda_failure_falls_back_once_per_batch(self):
        load = Mock(side_effect=[RuntimeError("sin CUDA"), Mock()])
        with patch.object(engines, "_openai", return_value=(load, lambda: True)):
            infer = engines.load_inference(Options(offline=True))
        self.assertEqual(load.call_args_list, [call("cuda"), call("cpu")])
        self.assertEqual(os.environ["PYANNOTE_METRICS_ENABLED"], "0")
        self.assertEqual(os.environ["HF_HUB_DISABLE_TELEMETRY"], "1")
        self.assertEqual(os.environ["HF_HUB_OFFLINE"], "1")
        self.audio.any.return_value = False
        result = infer(self.audio)
        self.assertEqual(result.device, "cpu")
        self.assertIn("CUDA", result.warnings[0])
        self.assertFalse(result.text)

    def test_late_gpu_failure_on_generator_retries_cpu(self):
        load = Mock()
        with patch.object(engines, "_faster", return_value=(load, lambda: False)):
            infer = engines.load_inference(Options(engine="faster", device="mps"))
        with patch.object(
            engines,
            "_infer",
            side_effect=[RuntimeError("Metal"), Transcript("Bien", "es", [], device="cpu")],
        ):
            result = infer(self.audio)
        self.assertEqual(load.call_args_list, [call("mps"), call("cpu")])
        self.assertIn("MPS", result.warnings[0])

    def test_diarization_only_if_requested(self):
        with patch.object(engines, "load_diarizer", side_effect=RuntimeError("falta")) as load:
            with patch.object(engines, "_openai", return_value=(Mock(), lambda: False)):
                engines.load_engine(Options())
            load.assert_not_called()
            with self.assertRaisesRegex(RuntimeError, "falta"):
                engines.load_engine(Options(diarize=True))

    def test_missing_ffmpeg_has_recovery_instructions(self):
        with (
            patch.object(audio, "find_ffmpeg", return_value=None),
            self.assertRaisesRegex(RuntimeError, "install"),
        ):
            audio.require_ffmpeg()


@unittest.skipUnless(audio.find_ffmpeg(), "FFmpeg no instalado")
class FFmpegTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.path = self.root / "Voz Ñ & (02)!.wav"
        self.enterContext(redirect_stderr(io.StringIO()))
        self.enterContext(patch.dict(os.environ, {"WHISPER_UTIL_MAX_MINUTES": "1"}))

    def create_audio(self, seconds=1, channels=1):
        frames = b"\x01\x00" * seconds * 16000 * channels
        with wave.open(str(self.path), "wb") as stream:
            stream.setparams((channels, 2, 16000, 0, "NONE", ""))
            stream.writeframes(frames)
        return frames

    def test_real_decoder_rejects_mono_for_channel_mode(self):
        frames = self.create_audio()
        self.assertEqual(list(audio.pcm_blocks(self.path)), [frames])
        with self.assertRaisesRegex(ValueError, "estéreo"):
            list(audio.pcm_blocks(self.path, channels=2))
        stereo = self.create_audio(channels=2)
        self.assertEqual(list(audio.pcm_blocks(self.path, channels=2)), [stereo])

    def test_real_decoder_rejects_renamed_playlist_and_corrupt_audio(self):
        self.create_audio()
        self.path.rename(self.root / "safe.wav")
        for data in ("ffconcat version 1.0\nfile 'safe.wav'\n", "inválido"):
            playlist = self.root / "otro.wav"
            playlist.write_text(data, encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "FFmpeg"):
                list(audio.pcm_blocks(playlist))

    def test_ffmpeg_child_has_no_hub_credentials_or_report_file(self):
        self.create_audio()
        private = {"HF_TOKEN", "HUGGING_FACE_HUB_TOKEN", "HF_TOKEN_PATH", "FFREPORT"}
        with (
            patch.dict(os.environ, {key: "dummy" for key in private}),
            patch("subprocess.Popen", wraps=subprocess.Popen) as start,
        ):
            list(audio.pcm_blocks(self.path))
        self.assertTrue(private.isdisjoint(start.call_args.kwargs["env"]))

    def test_video_without_audio_track_fails(self):
        video = self.root / "sólo vídeo.avi"
        subprocess.run(
            [
                audio.require_ffmpeg(),
                "-nostdin",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                "color=black:size=16x16:duration=0.1",
                "-an",
                "-c:v",
                "rawvideo",
                str(video),
            ],
            check=True,
            timeout=10,
        )
        with self.assertRaisesRegex(RuntimeError, "FFmpeg"):
            list(audio.pcm_blocks(video))

    def test_no_silent_truncation_and_timestamps_global_across_blocks(self):
        self.create_audio(seconds=61)
        with self.assertRaisesRegex(ValueError, "bloque-minutos"):
            list(audio.pcm_blocks(self.path))

        def infer(raw):
            return Transcript("Sí", "es", [Segment(0, 1, "Sí", [Word(0, 1, "Sí")])])

        with patch.object(engines, "float_audio", side_effect=lambda raw: raw):
            result = engines._by_blocks(self.path, 1, infer)
        self.assertEqual(result.text, "Sí\nSí")
        self.assertEqual(result.segments[-1].words[0].start, 60)
        self.assertEqual(result.segments[-1].end, 61)
        self.assertTrue(result.warnings)
