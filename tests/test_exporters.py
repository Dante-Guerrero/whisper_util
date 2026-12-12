import csv
import io
import json
import unittest
from dataclasses import asdict

from whisper_util.exporters import FORMATS, render
from whisper_util.types import Options, Segment, Transcript, Word


class ExportTests(unittest.TestCase):
    def setUp(self):
        self.result = Transcript(
            " ¡Hola, Perú! ¿Qué tal? ",
            "es",
            [
                Segment(3.456, 7, " ¡Hola, Perú!", [Word(3.456, 4, "¡Hola,")]),
                Segment(10, 11.25, " ¿Qué tal?"),
            ],
            ["aviso de prueba"],
            device="cpu",
        )

    def test_plain_text_preserves_whisper_text(self):
        self.result.text = " Primera línea\nSegunda línea. "
        self.assertEqual(render(self.result, "txt", Options()), "Primera línea\nSegunda línea.")

    def test_timed_speakers_and_paragraphs(self):
        self.result.segments[0].speaker = "INTERLOCUTOR 1"
        self.result.segments[1].speaker = "Perla"
        self.assertEqual(
            render(self.result, "txt", Options(timestamps=True)),
            "[00:00:03.456 - 00:00:07.000] INTERLOCUTOR 1: ¡Hola, Perú!\n\n"
            "[00:00:10.000 - 00:00:11.250] Perla: ¿Qué tal?",
        )
        self.assertIn("Perla: ¿Qué tal?", render(self.result, "txt", Options()))

    def test_markdown_escapes_html_and_links(self):
        self.result.segments[0].text = "<img src=x> ![a](https://ejemplo.invalid/)"
        self.result.segments[0].speaker = "*Nombre*"
        md = render(self.result, "md", Options(task="translate"))
        self.assertTrue(md.startswith("# Traducción al inglés"))
        self.assertIn("&lt;img src=x&gt;", md)
        self.assertNotIn("![a](", md)
        self.assertIn(r"\*Nombre\*", md)

    def test_srt_and_vtt(self):
        self.result.segments[0].speaker = "A"
        self.result.segments[1].text = "a\n\nb --> <b>c</b>"
        srt = render(self.result, "srt", Options())
        vtt = render(self.result, "vtt", Options())
        self.assertTrue(srt.startswith("1\n00:00:03,456 --> 00:00:07,000\nA: ¡Hola, Perú!"))
        self.assertIn("\n\n2\n00:00:10,000 --> 00:00:11,250", srt)
        self.assertTrue(vtt.startswith("WEBVTT\n\n00:00:03.456 --> 00:00:07.000"))
        self.assertIn("a  b --&gt; &lt;b&gt;c&lt;/b&gt;", vtt)
        self.assertEqual(vtt.count("-->"), 2)

    def test_zero_duration_rounding_and_long_recording(self):
        result = Transcript("hola", "es", [Segment(359999.9999, 360000, "hola")])
        srt = render(result, "srt", Options())
        self.assertIn("100:00:00,000 --> 100:00:00,001", srt)
        self.assertEqual(result.segments[0].end, 360000)

    def test_json_and_original_preserve_words_speakers_and_warnings(self):
        self.result.segments[0].words[0].speaker = "A"
        original = asdict(self.result)
        for fmt in FORMATS:
            render(self.result, fmt, Options(timestamps=True))
        self.assertEqual(json.loads(render(self.result, "json", Options())), original)
        self.assertEqual(asdict(self.result), original)

    def test_csv_quotes_multiline_text_and_blocks_formula_cells(self):
        self.result.segments[0].speaker = "  =celda"
        self.result.segments[0].text = '\t@valor, "citado"\nlínea'
        content = render(self.result, "csv", Options())
        rows = list(csv.reader(io.StringIO(content)))
        self.assertEqual(rows[0], ["inicio_segundos", "fin_segundos", "interlocutor", "texto"])
        self.assertEqual(rows[1], ["3.456", "7.000", "'  =celda", '\'@valor, "citado"\nlínea'])
        self.assertEqual(rows[2][-1], "¿Qué tal?")

    def test_silence_and_missing_segments(self):
        silence = Transcript("", None, [])
        self.assertEqual(render(silence, "txt", Options()), "")
        self.assertEqual(render(silence, "srt", Options()), "")
        self.assertEqual(render(silence, "vtt", Options()), "WEBVTT\n\n")
        for fmt in ("csv", "srt", "vtt"):
            with self.assertRaises(ValueError):
                render(Transcript("texto", "es", []), fmt, Options())

    def test_invalid_intervals_and_formats(self):
        for start, end in ((-1, 2), (3, 2), (0, float("nan")), (0, float("inf"))):
            with self.assertRaises(ValueError):
                render(Transcript("a", None, [Segment(start, end, "a")]), "srt", Options())
        with self.assertRaises(ValueError):
            render(self.result, "exe", Options())
