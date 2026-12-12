"""Proceso aislado para leer PCM con las bibliotecas FFmpeg incluidas en PyAV."""

import sys
from itertools import chain
from pathlib import Path


def deny_secondary_file(*args):
    # Solo se entrega al demultiplexor el archivo que ya abrimos.
    raise PermissionError("No se permite abrir otro recurso desde el archivo multimedia.")


def decode(path: Path, channels: int, formats: str) -> int:
    import av

    resampler = av.AudioResampler(
        format="s16", layout="stereo" if channels == 2 else "mono", rate=16000
    )
    with (
        path.open("rb") as media,
        av.open(
            media,
            mode="r",
            container_options={"format_whitelist": formats, "protocol_whitelist": "file"},
            io_open=deny_secondary_file,
            timeout=60,
        ) as container,
    ):
        if not container.streams.audio:
            return 1
        stream = container.streams.audio[0]
        stream.thread_count = 2
        for frame in chain(container.decode(stream), [None]):
            if frame is not None and channels == 2 and len(frame.layout.channels) != 2:
                return 2
            for pcm in resampler.resample(frame):
                # Una sola pista intercalada s16, sin los bytes de relleno de FFmpeg.
                sys.stdout.buffer.write(bytes(pcm.planes[0])[: pcm.samples * 2 * channels])
    return 0


if __name__ == "__main__":
    try:
        status = decode(Path(sys.argv[1]), int(sys.argv[2]), sys.argv[3])
    except Exception:
        # El proceso padre informa del fallo sin publicar metadatos ni contenido.
        status = 1
    raise SystemExit(status)
