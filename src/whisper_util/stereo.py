"""Entrevistas grabadas con una pista estéreo y una voz aislada por lado."""

from collections.abc import Callable
from pathlib import Path

from . import engines
from .types import Options, Transcript


def load_stereo(options: Options) -> Callable[[Path], Transcript]:
    infer = engines.load_inference(options)

    def transcribe(path: Path) -> Transcript:
        audio = engines.decode_audio(path, channels=2)
        warnings = [
            "Etiquetas por canal de audio. Una voz captada por ambos puede aparecer repetida."
        ]
        segments = []
        languages = set()
        devices = set()
        for index in (0, 1):
            samples = audio[:, index].copy()
            if not samples.any():
                warnings.append(f"Canal {index + 1} sin señal.")
                continue
            result = infer(samples)
            if result.device:
                devices.add(result.device)
            if result.language:
                languages.add(result.language)
            warnings.extend(result.warnings)
            label = options.speaker_names.get(index + 1, f"CANAL {index + 1}")
            for segment in result.segments:
                segment.speaker = label
                for word in segment.words:
                    word.speaker = label
                segments.append(segment)
        segments.sort(key=lambda s: s.start)
        text = "\n".join(s.text.strip() for s in segments)
        return Transcript(
            text,
            next(iter(languages)) if len(languages) == 1 else None,
            segments,
            list(dict.fromkeys(warnings)),
            ", ".join(sorted(devices)) or None,
        )

    return transcribe
