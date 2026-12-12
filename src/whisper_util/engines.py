"""Interfaz común de Whisper y faster-whisper con carga diferida de bibliotecas nativas."""

from __future__ import annotations

import os
import sys
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Any

from .audio import decode_audio, find_ffmpeg, float_audio, pcm_blocks, require_ffmpeg
from .diarization import load_diarizer
from .models import (
    available_engines,
    cached_models,
    faster_snapshot,
    models,
    normalize_language,
    openai_checkpoint,
)
from .types import Options, Segment, Transcript, Word

__all__ = (
    "available_engines",
    "cached_models",
    "decode_audio",
    "find_ffmpeg",
    "load_engine",
    "load_inference",
    "models",
    "normalize_language",
)


def _openai(options: Options) -> tuple[Callable, Callable]:
    import torch
    import whisper

    if options.model not in models("openai"):
        raise ValueError("Este OpenAI Whisper no admite el modelo. Actualiza el motor.")
    checkpoint = openai_checkpoint(whisper, options.model, options.offline)

    def load(device: str):
        model = whisper.load_model(str(checkpoint), device=device)
        # Whisper sólo restaura los cabezales de alineación si recibe el nombre.
        model.set_alignment_heads(whisper._ALIGNMENT_HEADS[options.model])
        return model

    return load, torch.cuda.is_available


def _faster(options: Options) -> tuple[Callable, Callable]:
    import ctranslate2
    import faster_whisper

    snapshot = faster_snapshot(options)

    def load(device: str):
        return faster_whisper.WhisperModel(
            str(snapshot),
            device=device,
            compute_type="int8" if device == "cpu" else "auto",
            local_files_only=True,
        )

    return load, lambda: ctranslate2.get_cuda_device_count() > 0


def _infer(model: Any, audio: Any, options: Options, device: str) -> Transcript:
    kwargs = dict(
        language=normalize_language(options.language),
        task=options.task,
        initial_prompt=options.initial_prompt,
        word_timestamps=options.word_timestamps or options.diarize or options.group_turns,
        condition_on_previous_text=False,
    )
    if options.engine == "openai":
        result = model.transcribe(
            audio,
            **kwargs,
            verbose=None,
            fp16=device == "cuda",
            carry_initial_prompt=bool(options.initial_prompt),
        )
        segments = [
            Segment(
                float(s["start"]),
                float(s["end"]),
                s["text"],
                [Word(float(w["start"]), float(w["end"]), w["word"]) for w in s.get("words", [])],
            )
            for s in result["segments"]
        ]
        return Transcript(result["text"].strip(), result["language"], segments, device=device)
    sequence, info = model.transcribe(audio, **kwargs, vad_filter=options.vad)
    segments = [
        Segment(
            float(s.start),
            float(s.end),
            s.text,
            [Word(float(w.start), float(w.end), w.word) for w in s.words or []],
        )
        for s in sequence
    ]
    return Transcript(
        "".join(s.text for s in segments).strip(), info.language, segments, device=device
    )


def load_inference(options: Options) -> Callable[[Any], Transcript]:
    """Prepara una sola vez los pesos y mantiene la recuperación por CPU durante el lote."""
    if options.model not in models(options.engine):
        raise ValueError("Modelo multilingüe no admitido por el motor.")
    if options.task == "translate" and options.model.endswith("turbo"):
        raise ValueError("Turbo no traduce. Usa un modelo como small o medium.")
    if options.engine == "openai" and (options.vad or options.device == "mps"):
        raise ValueError("VAD y MPS sólo se ofrecen con el motor faster.")
    if options.device not in ("auto", "cpu", "cuda", "mps"):
        raise ValueError("Dispositivo no admitido.")
    if normalize_language(options.language) == "yue" and options.model not in (
        "large",
        "large-v3",
        "turbo",
        "large-v3-turbo",
    ):
        raise ValueError("Para cantonés usa large-v3 o turbo.")

    # La biblioteca HF lee su configuración al importarse.
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
    os.environ["PYANNOTE_METRICS_ENABLED"] = "0"
    if options.offline:
        os.environ["HF_HUB_OFFLINE"] = "1"
    if options.engine == "openai":
        require_ffmpeg()
    os.environ["HF_HUB_DISABLE_IMPLICIT_TOKEN"] = "1"
    if options.group_turns:
        from .turns import load_turns

        diarize = load_turns(options)
    else:
        diarize = load_diarizer(options) if options.diarize else None
    try:
        load, has_cuda = (_openai if options.engine == "openai" else _faster)(options)
    except (ImportError, OSError) as exc:
        raise RuntimeError(
            f"No se pudo preparar {options.engine} ({type(exc).__name__}). "
            f"Revisa la red y la caché o ejecuta install {options.engine}."
        ) from None

    warnings = []
    device = options.device
    if device == "auto":
        try:
            device = "cuda" if has_cuda() else "cpu"
        except (RuntimeError, OSError):
            device = "cpu"

    def fallback() -> None:
        nonlocal device
        warning = f"Falló {device.upper()}. Se usará CPU para el resto del lote."
        print(warning, file=sys.stderr)
        warnings.append(warning)
        device = "cpu"

    try:
        model = load(device)
    except (RuntimeError, ValueError, OSError, AssertionError):
        if device == "cpu":
            raise
        fallback()
        model = load(device)
    print(f"Motor {options.engine} en {device.upper()}.", file=sys.stderr)

    def transcribe(audio: Any) -> Transcript:
        nonlocal model
        if not audio.any():
            return Transcript("", None, [], [*warnings, "La pista sólo contiene silencio."], device)
        try:
            result = _infer(model, audio, options, device)
        except (RuntimeError, OSError):
            # CTranslate2 puede inicializar CUDA al consumir el generador de segmentos.
            if device == "cpu":
                raise
            fallback()
            model = load(device)
            result = _infer(model, audio, options, device)
        result.warnings.extend(warnings)
        if not result.text:
            result.warnings.append("No se reconoció voz en este archivo.")
        elif diarize:
            diarize(audio, result)
        return result

    return transcribe


def _by_blocks(path: Path, minutes: int, infer: Callable[[Any], Transcript]) -> Transcript:
    pieces, segments, languages, devices, warnings = [], [], set(), set(), []
    offset = 0.0
    with closing(pcm_blocks(path, block_minutes=minutes)) as stream:
        for index, raw in enumerate(stream, 1):
            print(f"Bloque {index} · minuto {offset / 60:.0f}", file=sys.stderr)
            block = infer(float_audio(raw))
            for segment in block.segments:
                segment.start += offset
                segment.end += offset
                for word in segment.words:
                    word.start += offset
                    word.end += offset
            offset += len(raw) / (2 * 16_000)
            del raw
            pieces.append(block.text)
            segments.extend(block.segments)
            warnings.extend(block.warnings)
            if block.language:
                languages.add(block.language)
            if block.device:
                devices.add(block.device)
    if len(pieces) > 1:
        warnings.append("Revisa las palabras que coincidan con un cambio de bloque.")
    language = next(iter(languages)) if len(languages) == 1 else None
    return Transcript(
        "\n".join(pieces).strip(),
        language,
        segments,
        list(dict.fromkeys(warnings)),
        ", ".join(sorted(devices)) or None,
    )


def load_engine(options: Options) -> Callable[[Path], Transcript]:
    infer = load_inference(options)
    if options.block_minutes:
        return lambda path: _by_blocks(path, options.block_minutes, infer)
    return lambda path: infer(decode_audio(path))
