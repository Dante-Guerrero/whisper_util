"""Decodificación de archivos locales con límites de memoria y de tiempo."""

import io
import os
import subprocess
import sys
import wave
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from threading import Timer
from typing import Any, BinaryIO


def find_ffmpeg() -> str | None:
    # Evitar que Windows anteponga al PATH un ejecutable del directorio actual.
    for entry in os.get_exec_path():
        candidate = Path(entry.strip('"')) / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
        if candidate.is_absolute() and candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return None


def require_ffmpeg() -> str:
    path = find_ffmpeg()
    if not path:
        raise RuntimeError("Falta FFmpeg en el PATH. Ejecuta el lanzador con install.")
    return path


def _stereo(wav: bytes) -> bytes:
    # Conservar la disposición original. Forzar -ac 2 duplicaría una pista mono.
    try:
        with wave.open(io.BytesIO(wav)) as stream:
            if stream.getnchannels() == 2:
                data = stream.readframes(stream.getnframes())
                if data:
                    return data
    except (EOFError, wave.Error):
        pass
    raise ValueError("Para usar --canales se necesita una pista estéreo con dos voces separadas.")


def _read_block(pipe: BinaryIO, length: int) -> bytes:
    # read(length) reservaría hasta 922 MB incluso para una pista estéreo diminuta.
    buffer = io.BytesIO()
    while buffer.tell() < length:
        chunk = pipe.read(min(length - buffer.tell(), 1024 * 1024))
        if not chunk:
            break
        buffer.write(chunk)
    return buffer.getvalue()


def pcm_blocks(path: Path, channels: int = 1, block_minutes: int | None = None) -> Iterator[bytes]:
    """Lee de una única tubería, sin usar el disco ni cortar la entrada en silencio."""
    ffmpeg = find_ffmpeg()
    try:
        minutes = block_minutes or int(os.getenv("WHISPER_UTIL_MAX_MINUTES", "240"))
        if minutes <= 0:
            raise ValueError
    except ValueError:
        raise ValueError("WHISPER_UTIL_MAX_MINUTES debe ser un entero positivo.") from None
    limit = minutes * 60 * 16_000 * 2 * channels  # PCM de 16 bits
    length = limit if block_minutes else limit + 4096  # margen para la cabecera WAV
    if not path.is_absolute() or path.drive.startswith("\\\\") or not path.is_file():
        raise ValueError("Se requiere un archivo local con ruta absoluta.")
    # Se excluyen listas HLS, concat y protocolos de red, aunque cambie la extensión.
    formats = (
        "aac,aiff,amr,asf,avi,caf,flac,matroska,webm,mov,mp4,m4a,"
        "3gp,3g2,mj2,mp3,mpeg,mpegts,ogg,wav"
    )
    if not ffmpeg:
        # faster-whisper ya trae libav. Se conservan los límites y el aislamiento del decodificador.
        command = [
            sys.executable,
            "-I",
            "-B",
            "-X",
            "utf8",
            str(Path(__file__).with_name("av_decode.py")),
            str(path),
            str(channels),
            formats,
        ]
    else:
        command = [
            ffmpeg,
            "-nostdin",
            "-v",
            "error",
            "-xerror",
            "-protocol_whitelist",
            "file",
            "-format_whitelist",
            formats,
            "-threads",
            "2",
            "-i",
            str(path),
            "-map",
            "0:a:0",
            "-ar",
            "16000",
            "-c:a",
            "pcm_s16le",
            *(["-ac", "1", "-f", "s16le"] if channels == 1 else ["-f", "wav"]),
            "pipe:1",
        ]
    excluded = {"HF_TOKEN", "HUGGING_FACE_HUB_TOKEN", "HF_TOKEN_PATH", "FFREPORT"}
    env = {k: v for k, v in os.environ.items() if k.upper() not in excluded}
    with subprocess.Popen(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        stdin=subprocess.DEVNULL,
        env=env,
    ) as process:
        assert process.stdout is not None
        started = False
        try:
            while True:
                # El tiempo de inferencia entre lecturas no se descuenta de este límite.
                watchdog = Timer(1800, process.kill)
                watchdog.start()
                try:
                    raw = _read_block(process.stdout, length)
                finally:
                    watchdog.cancel()
                    watchdog.join()
                last = len(raw) < length
                code = process.wait(timeout=10) if last else 0
                if not ffmpeg and code == 2:
                    raise ValueError(
                        "Para usar --canales se necesita una pista estéreo con dos voces separadas."
                    )
                if code or (not started and not raw):
                    raise RuntimeError(
                        "FFmpeg no pudo leer el audio. Verifica el archivo y su pista de sonido."
                    )
                if not raw:
                    return
                if channels == 2 and ffmpeg:
                    raw = _stereo(raw)
                if len(raw) > limit or (not block_minutes and not last):
                    raise ValueError(
                        f"El audio supera {minutes} min. Divide el archivo, usa --bloque-minutos 15 "
                        "sin separar voces o revisa la RAM antes de aumentar WHISPER_UTIL_MAX_MINUTES."
                    )
                if not block_minutes and len(raw) >= 60 * 60 * 16_000 * 2 * channels:
                    print(
                        f"Audio extenso. La señal ocupará {len(raw) * 2 / 1e6:.0f} MB "
                        "más la memoria del motor. Puedes dividir el archivo para reducir el consumo.",
                        file=sys.stderr,
                    )
                started = True
                yield raw
                del raw
                if last:
                    return
        finally:
            if process.poll() is None:
                process.kill()


def float_audio(raw: bytes) -> Any:
    import numpy as np

    audio = np.frombuffer(raw, dtype="<i2").astype(np.float32)
    audio /= 32768.0
    return audio


def decode_audio(path: Path, channels: int = 1) -> Any:
    """Decodifica una vez a float32 de 16 kHz, con forma (n,) o (n, 2)."""
    if channels not in (1, 2):
        raise ValueError("Se admite audio mono o estéreo.")
    with closing(pcm_blocks(path, channels)) as stream:
        audio = float_audio(next(stream))
    if channels == 2:
        audio = audio.reshape(-1, 2)
        if (audio[:, 0] == audio[:, 1]).all():
            raise ValueError("Ambos canales son idénticos. Desactiva --canales.")
    return audio
