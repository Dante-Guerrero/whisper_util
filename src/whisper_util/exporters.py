"""Exportación en memoria. El JSON conserva los datos originales del motor."""

import csv
import html
import io
import json
import math
import re
from dataclasses import asdict

from .types import Options, Segment, Transcript

FORMATS = ("txt", "md", "json", "srt", "vtt", "csv")


def _clock(ms: int, decimal: str = ".") -> str:
    seconds, millis = divmod(ms, 1000)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02}:{minutes:02}:{seconds:02}{decimal}{millis:03}"


def _times(segment: Segment, decimal: str = ".") -> tuple[str, str]:
    if not 0 <= segment.start <= segment.end or not math.isfinite(segment.end):
        raise ValueError("El motor devolvió un intervalo de tiempo inválido.")
    start = round(segment.start * 1000)
    # Los subtítulos requieren un intervalo positivo incluso después del redondeo.
    end = max(start + 1, round(segment.end * 1000))
    return _clock(start, decimal), _clock(end, decimal)


def _markdown(text: str) -> str:
    # Evita interpretar el texto dictado o el nombre de una persona como HTML o enlaces.
    return re.sub(r"([\\`*_{}\[\]()#+!|~])", r"\\\1", html.escape(text, quote=False))


def _paragraph(segment: Segment, timestamps: bool, markdown: bool) -> str:
    prefix = ""
    if timestamps:
        start, end = _times(segment)
        prefix = f"[{start} - {end}] "
    text = segment.text.strip()
    if segment.speaker:
        prefix += f"{segment.speaker}: "
    if markdown:
        prefix = f"**{_markdown(prefix.rstrip())}** " if prefix else ""
        text = _markdown(text)
    return prefix + text


def _subtitles(segments: list[Segment], vtt: bool) -> str:
    lines = ["WEBVTT", ""] if vtt else []
    for index, segment in enumerate(segments, 1):
        start, end = _times(segment, "." if vtt else ",")
        if not vtt:
            lines.append(str(index))
        lines.append(f"{start} --> {end}")
        text = " ".join(_paragraph(segment, False, False).splitlines())
        lines.extend([html.escape(text, quote=False), ""])
    return "\n".join(lines) + ("\n" if lines else "")


def _cell(text: str) -> str:
    # Un CSV entrecomillado también puede activar fórmulas en una hoja de cálculo.
    if text.lstrip().startswith(("=", "+", "-", "@", "＝", "＋", "－", "＠")):
        return "'" + text
    if text.startswith(("\t", "\r", "\n")):
        return "'" + text
    return text


def _csv(segments: list[Segment]) -> str:
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, quoting=csv.QUOTE_ALL)
    writer.writerow(("inicio_segundos", "fin_segundos", "interlocutor", "texto"))
    for segment in segments:
        writer.writerow(
            (
                f"{segment.start:.3f}",
                f"{segment.end:.3f}",
                _cell(segment.speaker or ""),
                _cell(segment.text.strip()),
            )
        )
    return buffer.getvalue()


def render(transcript: Transcript, fmt: str, options: Options) -> str:
    """Genera un formato sin modificar la transcripción ni imprimir su contenido."""
    if fmt not in FORMATS:
        raise ValueError(f"Formato desconocido: {fmt}")
    if fmt == "json":
        return json.dumps(asdict(transcript), ensure_ascii=False, allow_nan=False, indent=2) + "\n"
    segments = [s for s in transcript.segments if s.text.strip()]
    if fmt in {"srt", "vtt", "csv"}:
        if not segments and transcript.text.strip():
            raise ValueError(f"No hay segmentos para generar {fmt.upper()}.")
        if fmt == "csv":
            return _csv(segments)
        return _subtitles(segments, vtt=fmt == "vtt")

    markdown = fmt == "md"
    text = transcript.text.strip()
    if segments and (
        markdown or options.timestamps or any(s.speaker for s in segments) or not text
    ):
        text = "\n\n".join(_paragraph(s, options.timestamps, markdown) for s in segments)
    elif markdown:
        text = _markdown(text)
    if markdown:
        title = "Traducción al inglés" if options.task == "translate" else "Transcripción"
        return f"# {title}\n\n{text}\n"
    return text
