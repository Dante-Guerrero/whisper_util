"""Agrupación experimental de turnos separados, sin identificar personas."""

from __future__ import annotations

import hashlib
import math
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .models import hub_cache
from .types import Options, Segment, Transcript

# WeSpeaker, VoxCeleb ResNet34-LM (CC BY 4.0). Sólo se descarga la exportación ONNX.
# https://huggingface.co/api/models/wespeaker/wespeaker-voxceleb-resnet34-LM?blobs=true
_REPO = "wespeaker/wespeaker-voxceleb-resnet34-LM"
_REVISION = "f0c48c298fd835726c27956a5d617bad7115627e"
_FILE = "voxceleb_resnet34_LM.onnx"
_SHA256 = "7bb2f06e9df17cdf1ef14ee8a15ab08ed28e8d0ef5054ee135741560df2ec068"
_RATE = 16000
# Distancia euclídea entre vectores unitarios equivalente al coseno 0,28.
# Es una heurística para formar grupos, no una probabilidad de identidad.
_RADIUS = 1.2
Vector = tuple[float, ...]


def _verified_weights(path: Path) -> bytes | None:
    if not path.is_file():
        raise FileNotFoundError(path)
    with path.open("rb") as stream:
        weights = stream.read(26_530_309 + 1)
    return weights if hashlib.sha256(weights).hexdigest() == _SHA256 else None


def turns_cached() -> bool:
    """Comprueba la revisión fijada sin red ni dependencias de inferencia."""
    try:
        repo = hub_cache() / ("models--" + _REPO.replace("/", "--"))
        return _verified_weights(repo / "snapshots" / _REVISION / _FILE) is not None
    except (OSError, ValueError):
        return False


def _checkpoint(download: Callable, offline: bool) -> bytes:
    try:
        path = download(
            _REPO,
            _FILE,
            revision=_REVISION,
            token=False,
            local_files_only=offline,
            endpoint="https://huggingface.co",
        )
        weights = _verified_weights(Path(path))
    except Exception:
        raise RuntimeError(
            "Falta WeSpeaker. Descarga los pesos una vez con conexión y sin --sin-red."
        ) from None
    if weights is None:
        raise RuntimeError("SHA-256 incorrecto en WeSpeaker. Revisa la caché de Hugging Face.")
    return weights


def _parts(segment: Segment) -> list[Segment]:
    """Aprovecha pausas entre palabras sólo si se conserva todo el texto."""
    words = segment.words
    if not words or "".join(word.text for word in words) != segment.text:
        return [segment]
    cuts = [i for i in range(1, len(words)) if words[i].start - words[i - 1].end >= 0.5]
    if not cuts:
        return [segment]
    pieces = []
    start = 0
    for end in [*cuts, len(words)]:
        part = words[start:end]
        pieces.append(Segment(part[0].start, part[-1].end, "".join(w.text for w in part), part))
        start = end
    return pieces


def _unit(vector: Vector) -> Vector | None:
    norm = math.hypot(*vector)
    if not math.isfinite(norm) or norm <= 1e-8:
        return None
    return tuple(value / norm for value in vector)


def _cluster(vectors: list[Vector], minimum: int, maximum: int | None) -> list[int]:
    """Centros iniciales alejados y k-medias esféricas. Sin matriz de pares de turnos."""
    if not vectors:
        return []
    # Permitir más voces cuando se solicitan. Acotar el trabajo en modo automático.
    limit = min(len(vectors), maximum or max(32, minimum))
    centers: list[Vector] = []
    nearest = [math.inf] * len(vectors)
    seed = 0
    while len(centers) < limit:
        centers.append(vectors[seed])
        for i, vector in enumerate(vectors):
            nearest[i] = min(nearest[i], math.dist(vector, centers[-1]))
        seed = max(range(len(vectors)), key=nearest.__getitem__)
        if nearest[seed] < 1e-6 or (len(centers) >= minimum and nearest[seed] <= _RADIUS):
            break

    previous = []
    for _ in range(5):
        labels = []
        groups: list[list[Vector]] = [[] for _ in centers]
        for vector in vectors:
            label = min(range(len(centers)), key=lambda i: math.dist(vector, centers[i]))
            groups[label].append(vector)
            labels.append(label)
        if labels == previous:
            break
        previous = labels
        for index, group in enumerate(groups):
            if group:
                total = tuple(math.fsum(column) for column in zip(*group, strict=True))
                centers[index] = _unit(total) or centers[index]
    return labels


def _assign(
    transcript: Transcript,
    options: Options,
    embed: Callable[[float, float], Vector | None],
) -> None:
    pieces = [piece for segment in transcript.segments for piece in _parts(segment)]
    usable = []
    vectors = []
    for piece in pieces:
        vector = embed(piece.start, piece.end)
        if vector is not None:
            usable.append(piece)
            vectors.append(vector)
    minimum = options.min_speakers or 1
    labels = _cluster(vectors, minimum, options.max_speakers)
    speakers = {}
    for segment, label in zip(usable, labels, strict=True):
        number = speakers.setdefault(label, len(speakers) + 1)
        segment.speaker = options.speaker_names.get(number, f"INTERLOCUTOR {number}")
        for word in segment.words:
            word.speaker = segment.speaker
    transcript.segments = pieces
    transcript.warnings.append(
        "Turnos experimentales de WeSpeaker. Revisa las etiquetas, especialmente en "
        "intervenciones breves, cambios sin pausa o voces superpuestas."
    )
    if len(usable) < len(pieces) or not pieces:
        transcript.warnings.append("Hay fragmentos sin voz suficiente para asignar una etiqueta.")
    if len(speakers) < minimum:
        transcript.warnings.append("No se distinguió el mínimo de voces solicitado.")
    if any(number > len(speakers) for number in options.speaker_names):
        transcript.warnings.append("Algún nombre no corresponde a una voz detectada.")


def load_turns(options: Options) -> Callable[[Any, Transcript], None]:
    """Carga el modelo en CPU. El agrupamiento se reinicia en cada archivo."""
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
    try:
        import kaldi_native_fbank as knf
        import numpy as np
        import onnxruntime as ort
        from huggingface_hub import hf_hub_download
    except Exception:
        raise RuntimeError(
            f"Faltan dependencias de WeSpeaker. Ejecuta install {options.engine} --turnos."
        ) from None

    weights = _checkpoint(hf_hub_download, options.offline)
    try:
        ort.disable_telemetry_events()
        config = ort.SessionOptions()
        config.intra_op_num_threads = 2
        config.log_severity_level = 3
        session = ort.InferenceSession(
            weights, sess_options=config, providers=["CPUExecutionProvider"]
        )
        # Preprocesamiento de wespeaker/cli/speaker.py para inferencia a 16 kHz.
        bank = knf.FbankOptions()
        bank.mel_opts.num_bins = 80
        bank.frame_opts.samp_freq = _RATE
        bank.frame_opts.frame_length_ms = 25
        bank.frame_opts.frame_shift_ms = 10
        bank.frame_opts.window_type = "hamming"
        bank.frame_opts.dither = 0
    except Exception:
        raise RuntimeError(
            f"No se pudo iniciar WeSpeaker en CPU. Revisa install {options.engine} --turnos."
        ) from None

    def embedding(audio: Any, start: float, end: float) -> Vector | None:
        # Acotar el coste por turno. Ignorar pausas externas y fragmentos demasiado cortos.
        if not math.isfinite(start) or not math.isfinite(end):
            return None
        begin = max(0, round(start * _RATE))
        finish = min(len(audio), round(end * _RATE))
        if finish - begin < _RATE // 2:
            return None
        center = (begin + finish) // 2
        clip = audio[max(begin, center - 3 * _RATE) : min(finish, center + 3 * _RATE)]
        peaks = np.abs(clip[: len(clip) // 160 * 160].reshape(-1, 160)).max(axis=1)
        active = np.flatnonzero(peaks > max(0.0001, float(np.percentile(peaks, 90)) * 0.025))
        if len(active) < 25:
            return None
        clip = clip[active[0] * 160 : (active[-1] + 1) * 160]
        extractor = knf.OnlineFbank(bank)
        extractor.accept_waveform(_RATE, (clip * 32768.0).tolist())
        extractor.input_finished()
        features = np.stack([extractor.get_frame(i) for i in range(extractor.num_frames_ready)])
        features -= features.mean(axis=0)
        result = session.run(["embs"], {"feats": features[None, :, :]})[0]
        return _unit(tuple(result[0].tolist()))

    def diarize(audio: Any, transcript: Transcript) -> None:
        try:
            _assign(transcript, options, lambda start, end: embedding(audio, start, end))
        except Exception:
            raise RuntimeError(
                "No se pudieron agrupar los turnos. Revisa las marcas de tiempo o desactiva --turnos."
            ) from None

    return diarize
