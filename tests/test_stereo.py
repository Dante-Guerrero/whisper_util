import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from whisper_util import stereo
from whisper_util.types import Options, Segment, Transcript, Word


class ChannelTests(unittest.TestCase):
    def test_independent_inference_chronological_merge_and_labels(self):
        channel = MagicMock()
        channel.any.return_value = True
        audio = MagicMock()
        audio.__getitem__.return_value.copy.return_value = channel
        left = Transcript("Fin", "es", [Segment(5, 6, "Fin")], device="cpu")
        right = Transcript("Hi", "en", [Segment(0, 1, "Hi", [Word(0, 1, "Hi")])], device="cpu")
        with (
            patch.object(stereo.engines, "load_inference") as load,
            patch.object(stereo.engines, "decode_audio", return_value=audio) as decode,
        ):
            load.return_value.side_effect = [left, right]
            result = stereo.load_stereo(
                Options(split_channels=True, speaker_names={2: "Invitada"})
            )(Path("voz.wav"))
            decode.assert_called_once_with(Path("voz.wav"), channels=2)
            self.assertEqual(load.return_value.call_count, 2)
        self.assertEqual(result.text, "Hi\nFin")
        self.assertEqual(result.device, "cpu")
        self.assertIsNone(result.language)
        self.assertEqual(result.segments[0].words[0].speaker, "Invitada")
        self.assertEqual(result.segments[1].speaker, "CANAL 1")
