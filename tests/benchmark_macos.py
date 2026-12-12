"""Medición manual y sin red, exclusivamente con voz sintética de macOS."""

import argparse
import json
import platform
import statistics
import subprocess
import tempfile
import time
import wave
from pathlib import Path

from whisper_util.config import make_options
from whisper_util.engines import find_ffmpeg, load_engine

PHRASE = (
    "Buenos días. Esta es una prueba de transcripción local. "
    "La reunión comienza a las nueve de la mañana y termina a las diez."
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--motor", choices=("openai", "faster"), required=True)
    parser.add_argument("--modelo", required=True)
    parser.add_argument("--dispositivo", choices=("cpu", "mps"), default="cpu")
    args = parser.parse_args()
    options = make_options({**vars(args), "idioma": "es", "sin_red": True, "palabras": True})
    ffmpeg = find_ffmpeg()
    if platform.system() != "Darwin" or not ffmpeg:
        parser.error("Esta prueba requiere macOS, la voz Mónica y FFmpeg.")
    with tempfile.TemporaryDirectory() as directory:
        source = Path(directory).resolve() / "voz.aiff"
        path = source.with_suffix(".wav")
        subprocess.run(
            ["/usr/bin/say", "-v", "Mónica", "-r", "155", "-o", source, PHRASE],
            check=True,
            timeout=20,
        )
        subprocess.run(
            [ffmpeg, "-v", "error", "-i", source, "-ar", "16000", "-ac", "1", path],
            check=True,
            timeout=15,
        )
        with wave.open(str(path)) as audio:
            seconds = audio.getnframes() / audio.getframerate()
        start = time.perf_counter()
        transcribe = load_engine(options)
        loading = time.perf_counter() - start
        times = []
        for _ in range(4):
            start = time.perf_counter()
            result = transcribe(path)
            times.append(time.perf_counter() - start)
            if not result.text.strip() or result.device != args.dispositivo:
                raise RuntimeError("Faltó texto o hubo recuperación en otro dispositivo.")
        print(
            json.dumps(
                {
                    **vars(args),
                    "audio_s": seconds,
                    "carga_s": round(loading, 3),
                    "primera_s": round(times[0], 3),
                    "siguientes_s": [round(t, 3) for t in times[1:]],
                    "mediana_s": round(statistics.median(times[1:]), 3),
                    "texto_sintetico": result.text,
                },
                ensure_ascii=False,
            )
        )


if __name__ == "__main__":
    main()
