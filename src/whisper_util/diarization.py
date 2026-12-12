"""Diarización local opcional y conciliación de las marcas de voz con Whisper."""

from __future__ import annotations

import hashlib
import os
from bisect import bisect_right
from collections.abc import Callable
from itertools import groupby
from pathlib import Path
from typing import Any

from .models import hub_cache
from .types import Options, Segment, Transcript

_MODEL = "pyannote/speaker-diarization-community-1"
_REVISION = "3533c8cf8e369892e6b79ff1bf80f7b0286a54ee"
# Identificadores públicos de la revisión fijada en la API de Hugging Face.
_CONFIG_BLOB = "4022db43960736338378fdb6b5a85cfdae198910"
_WEIGHTS = {
    "embedding/pytorch_model.bin": "6f10ff60898a1d185fa22e1d11e0bfa8a92efec811f11bca48cb8cafebefd929",
    "segmentation/pytorch_model.bin": "7ad24338d844fb95985486eb1a464e32d229f6d7a03c9abe60f978bacf3f816e",
    "plda/plda.npz": "9b77bcd840692710dd3496f62ecfeed8d8e5f002fd991b785079b244eab7d255",
    "plda/xvec_transform.npz": "325f1ce8e48f7e55e9c8aa47e05d2766b7c48c4b25b8de8dd751e7a4cc5fbe8f",
}


def _snapshot() -> Path:
    repo = hub_cache() / ("models--" + _MODEL.replace("/", "--"))
    return repo / "snapshots" / _REVISION


def community_cached() -> bool:
    """Comprueba Community-1 en disco sin contactar al proveedor ni cargar Torch."""
    try:
        return _verified(_snapshot())
    except OSError:
        return False


def _verified(snapshot: Path) -> bool:
    """Comprueba el identificador Git del YAML y los SHA-256 de los pesos LFS."""
    if not all((snapshot / name).is_file() for name in ["config.yaml", *_WEIGHTS]):
        return False
    with (snapshot / "config.yaml").open("rb") as stream:
        config = stream.read(65537)
    blob = f"blob {len(config)}\0".encode("ascii") + config
    if hashlib.sha1(blob, usedforsecurity=False).hexdigest() != _CONFIG_BLOB:
        return False
    for name, expected in _WEIGHTS.items():
        with (snapshot / name).open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
                return False
    return True


def _assign(transcript: Transcript, output: Any, names: dict[int, str]) -> None:
    """Numera voces por primera aparición. No guarda vectores ni infiere identidades."""
    speakers = {}
    turns = []
    for turn, _, label in output.exclusive_speaker_diarization.itertracks(yield_label=True):
        number = speakers.setdefault(label, len(speakers) + 1)
        turns.append((turn.start, turn.end, names.get(number, f"INTERLOCUTOR {number}")))

    if not turns:
        transcript.warnings.append(
            "No se detectaron interlocutores. Se conserva el texto original."
        )
        return
    if any(number > len(speakers) for number in names):
        transcript.warnings.append("Algún nombre no corresponde a una voz detectada.")
    if output.speaker_diarization.get_overlap().duration() > 0:
        transcript.warnings.append(
            "Hay voces simultáneas. Revisa las etiquetas, que muestran una voz a la vez."
        )

    # Los turnos exclusivos vienen ordenados y no se solapan. Evita recorrer todos
    # los turnos para cada palabra de una reunión extensa.
    ends = [end for _, end, _ in turns]
    uncertain = False

    def speaker_at(start: float, end: float) -> str | None:
        nonlocal uncertain
        covered: dict[str, float] = {}
        first = bisect_right(ends, start)
        for index in range(first, len(turns)):
            left, right, name = turns[index]
            if left >= end:
                break
            duration = min(end, right) - max(start, left)
            if duration > 0:
                covered[name] = covered.get(name, 0.0) + duration
        if not covered:
            uncertain = True
            return None
        best = max(covered, key=covered.get)
        if covered[best] <= (end - start) / 2:
            uncertain = True
        return best

    segments = []
    for segment in transcript.segments:
        for word in segment.words:
            word.speaker = speaker_at(word.start, word.end)
        # Conservar el texto original cuando la alineación omite signos o palabras.
        same_text = "".join(w.text for w in segment.words) == segment.text
        multiple = len({w.speaker for w in segment.words}) > 1
        if multiple and same_text:
            for speaker, group in groupby(segment.words, key=lambda w: w.speaker):
                words = list(group)
                segments.append(
                    Segment(
                        words[0].start,
                        words[-1].end,
                        "".join(w.text for w in words),
                        words,
                        speaker,
                    )
                )
        else:
            if multiple:
                uncertain = True
            segment.speaker = speaker_at(segment.start, segment.end)
            segments.append(segment)
    transcript.segments = segments
    if uncertain:
        transcript.warnings.append("Hay intervenciones sin voz asignada o con atribución incierta.")


def load_diarizer(options: Options) -> Callable[[Any, Transcript], None]:
    """Carga Community-1 en CPU una vez. El token sólo se usa para obtener el modelo."""
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
    os.environ["PYANNOTE_METRICS_ENABLED"] = "0"
    if options.offline:
        os.environ["HF_HUB_OFFLINE"] = "1"
    try:
        import torch
        from pyannote.audio import Pipeline
    except Exception:
        raise RuntimeError(
            f"Falta pyannote.audio 4.x o una dependencia. Ejecuta install {options.engine} "
            "--diarizacion o desactiva la diarización."
        ) from None

    snapshot = _snapshot()
    if not community_cached():
        if options.offline:
            raise RuntimeError(
                "Falta Community-1 en la caché o los pesos están dañados. "
                "Descárgalo antes de usar --sin-red."
            )
        token = os.environ.get("HF_TOKEN")
        try:
            if not token:
                raise RuntimeError("Falta HF_TOKEN.")
            from huggingface_hub import snapshot_download

            snapshot = Path(
                snapshot_download(
                    _MODEL,
                    revision=_REVISION,
                    allow_patterns=["config.yaml", *_WEIGHTS],
                    token=token,
                    endpoint="https://huggingface.co",
                )
            )
            if not _verified(snapshot):
                raise RuntimeError("Pesos incompletos.")
        except Exception:
            raise RuntimeError(
                f"No se pudo obtener Community-1. Acepta las condiciones en https://huggingface.co/{_MODEL} "
                "y define HF_TOKEN para la descarga inicial, o desactiva la diarización."
            ) from None
    try:
        pipeline = Pipeline.from_pretrained(str(snapshot))
        if pipeline is None:
            raise RuntimeError("No se pudo iniciar Community-1.")
    except Exception:
        raise RuntimeError(
            "No se pudo cargar Community-1. Revisa pyannote.audio o desactiva la diarización."
        ) from None

    def diarize(audio: Any, transcript: Transcript) -> None:
        try:
            output = pipeline(
                {"waveform": torch.from_numpy(audio).unsqueeze(0), "sample_rate": 16000},
                min_speakers=options.min_speakers,
                max_speakers=options.max_speakers,
            )
            _assign(transcript, output, options.speaker_names)
        except Exception:
            raise RuntimeError(
                "Falló la diarización. Revisa el número de interlocutores o desactívala."
            ) from None

    return diarize
