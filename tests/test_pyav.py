"""Decodificación de WAV sintético con las bibliotecas de PyAV, sin FFmpeg en PATH."""

import io
import os
import struct
import tempfile
import unittest
import wave
from contextlib import redirect_stderr
from importlib.util import find_spec
from pathlib import Path
from unittest.mock import patch

from whisper_util import audio, engines
from whisper_util.types import Options, Segment, Transcript, Word


@unittest.skipUnless(find_spec("av"), "PyAV opcional no instalado")
class PyAVTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.path = root / "Entrevista ñ & (2).wav"
        self.enterContext(patch.object(audio, "find_ffmpeg", return_value=None))
        self.enterContext(patch.dict(os.environ, {"WHISPER_UTIL_MAX_MINUTES": "1"}))

    def write_wav(self, data: bytes, channels: int = 1, rate: int = 16000):
        with wave.open(str(self.path), "wb") as stream:
            stream.setparams((channels, 2, rate, 0, "NONE", ""))
            stream.writeframes(data)

    def test_pcm_preserves_samples_including_last_partial_frame(self):
        samples = struct.pack("<hh", 700, -430) * 8003
        self.write_wav(samples)
        self.assertEqual(list(audio.pcm_blocks(self.path)), [samples])

    def test_resampling_flushes_the_last_samples(self):
        self.write_wav(struct.pack("<h", 30) * 8000, rate=8000)
        raw = b"".join(audio.pcm_blocks(self.path))
        self.assertEqual(len(raw), 16000 * 2)

    def test_stereo_keeps_left_and_right_interleaved(self):
        samples = struct.pack("<hh", 121, -977) * 16003
        self.write_wav(samples, channels=2)
        self.assertEqual(list(audio.pcm_blocks(self.path, channels=2)), [samples])

    def test_mono_is_not_duplicated_into_two_channels(self):
        self.write_wav(struct.pack("<h", 431) * 16000)
        with self.assertRaises((ValueError, RuntimeError)):
            list(audio.pcm_blocks(self.path, channels=2))

    def test_blocks_preserve_pcm_boundaries_and_global_times(self):
        first = struct.pack("<h", 201) * 16000 * 60
        last = struct.pack("<h", -101) * 16000
        self.write_wav(first + last)
        with self.assertRaises(ValueError):
            list(audio.pcm_blocks(self.path))
        expected = iter((first, last))

        def infer(samples):
            self.assertEqual(samples, next(expected))
            return Transcript("Sí", "es", [Segment(0, 1, "Sí", [Word(0.5, 1, "Sí")])])

        with (
            patch.object(engines, "load_inference", return_value=infer),
            patch.object(engines, "float_audio", side_effect=lambda raw: raw),
            redirect_stderr(io.StringIO()),
        ):
            transcribe = engines.load_engine(Options(engine="faster", block_minutes=1))
            result = transcribe(self.path)
        self.assertEqual([s.start for s in result.segments], [0, 60])
        self.assertEqual(result.segments[1].words, [Word(60.5, 61, "Sí")])

    def test_rejects_local_playlist_disguised_as_wav_and_invalid_data(self):
        self.write_wav(struct.pack("<h", 320) * 16000)
        self.path.rename(self.path.with_name("sample.wav"))
        for data in (b"ffconcat version 1.0\nfile 'sample.wav'\n", b"RIFF damaged"):
            with self.subTest(data=data):
                self.path.write_bytes(data)
                with self.assertRaises((ValueError, RuntimeError)):
                    list(audio.pcm_blocks(self.path))
