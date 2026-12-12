"""Lotes locales reanudables. El manifiesto se publica después de todos los formatos."""

import hashlib
import json
import os
import stat
import sys
import tempfile
import time
import unicodedata
from collections.abc import Callable, Iterator
from contextlib import contextmanager, nullcontext
from dataclasses import asdict
from itertools import count
from pathlib import Path

from .exporters import FORMATS, render
from .types import Options, Transcript

EXTENSIONS = frozenset(
    ".mp3 .opus .wav .m4a .aac .ogg .flac .wma .mp4 .mov .mkv .avi .webm "
    ".aiff .aif .m4v .m4b .oga .ogv .mpg .mpeg .amr .caf".split()
)
_MANIFEST = ".whisper.json"
Transcribe = Callable[[Path], Transcript]


def display(value: object) -> str:
    """No ejecutar secuencias de terminal incrustadas en nombres de archivo."""
    text = str(value)
    return text if text.isprintable() else repr(text)


def local_path(path: Path, *, strict: bool = True) -> Path:
    def reject_network(candidate: Path) -> None:
        if os.name == "nt" and candidate.drive.startswith("\\\\"):
            raise ValueError("Copia el archivo o carpeta a una unidad local antes de continuar.")

    reject_network(path)
    resolved = path.resolve(strict=strict)
    reject_network(resolved)
    return resolved


def _discover(inputs: list[Path], output: Path, recursive: bool) -> tuple[list[Path], int]:
    files: set[Path] = set()
    visited: set[Path] = set()
    errors = 0
    todo = list(reversed(inputs))
    while todo:
        path = todo.pop()
        try:
            path = local_path(path)
            if path.is_dir():
                if path in visited:
                    continue
                visited.add(path)
                for child in path.iterdir():
                    # No sigas enlaces ni puntos de unión a otros árboles al explorar.
                    try:
                        info = child.lstat()
                    except OSError as exc:
                        print(f"ERROR en {display(child.name)}: {display(exc)}", file=sys.stderr)
                        errors += 1
                        continue
                    if getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                        continue
                    if recursive and stat.S_ISDIR(info.st_mode) and child != output:
                        todo.append(child)
                    elif stat.S_ISREG(info.st_mode) and child.suffix.lower() in EXTENSIONS:
                        files.add(child)
            elif path.is_file() and path.suffix.lower() in EXTENSIONS:
                files.add(path)
            else:
                raise ValueError("Se esperaba un archivo de audio o video compatible.")
        except (OSError, RuntimeError, ValueError) as exc:
            print(f"ERROR en {display(path.name)}: {display(exc)}", file=sys.stderr)
            errors += 1
    return sorted(files), errors


@contextmanager
def _lock(output: Path) -> Iterator[None]:
    """El sistema libera el bloqueo al cerrarse el proceso, incluso tras una caída."""
    output.mkdir(parents=True, exist_ok=True)
    lock = output / ".whisper.lock"
    if lock.is_symlink() or (lock.exists() and not lock.is_file()):
        raise ValueError("Ruta de bloqueo inválida. Elige otra carpeta de salida.")
    with lock.open("a+b") as handle:
        try:
            if os.name == "nt":
                import msvcrt

                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise RuntimeError(
                "No se pudo bloquear la salida. Espera a que termine el otro lote "
                "o elige otra carpeta local."
            ) from exc
        try:
            yield
        finally:
            if os.name == "nt":
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)


def _digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _state(path: Path) -> tuple[int, ...]:
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or not info.st_size:
        raise ValueError("El archivo está vacío o no es un archivo regular.")
    changed = info.st_ctime_ns if os.name != "nt" else 0
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, changed


def _signature(path: Path, options: Options) -> dict[str, str | int]:
    settings = asdict(options)
    settings.pop("offline")  # La disponibilidad de la red no cambia la transcripción.
    settings["formats"] = sorted(options.formats)
    return {
        "schema": 1,
        "engine": options.engine,
        "model": options.model,
        "task": options.task,
        "source_id": hashlib.sha256(os.fsencode(os.path.normcase(path))).hexdigest(),
        "source_sha256": _digest(path),
        "options_sha256": hashlib.sha256(json.dumps(settings, sort_keys=True).encode()).hexdigest(),
    }


def _complete(base: Path, signature: dict[str, str | int], formats: tuple[str, ...]) -> bool:
    # Un manifiesto manipulado nunca puede indicar qué rutas abrir.
    manifest = Path(f"{base}{_MANIFEST}")
    try:
        if manifest.is_symlink() or not manifest.is_file() or manifest.stat().st_size > 65536:
            return False
        data = json.loads(manifest.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or data.get("signature") != signature:
            return False
        outputs = data.get("outputs")
        if not isinstance(outputs, dict) or set(outputs) != set(formats):
            return False
        for fmt in formats:
            path = Path(f"{base}.{fmt}")
            if path.is_symlink() or not path.is_file() or _digest(path) != outputs[fmt]:
                return False
        return True
    except (OSError, ValueError, RecursionError):
        return False


def _numbered(output: Path) -> dict[str, list[Path]]:
    """Indexa también versiones con huecos tras mover resultados antiguos."""
    versions: dict[str, list[Path]] = {}
    for manifest in output.glob(f"*{_MANIFEST}"):
        stem, _, number = manifest.name.removesuffix(_MANIFEST).rpartition(".")
        if number.isdecimal():
            versions.setdefault(stem, []).append(output / f"{stem}.{number}")
    return versions


def _bases(path: Path, output: Path) -> tuple[Path, Path]:
    stem = path.stem
    # Path normaliza el nombre "." de "..mp3" al directorio padre.
    if stem in {"", ".", ".."}:
        stem = "audio"
    if len(os.fsencode(stem)) > 200:
        # Deja espacio para la extensión, el número de versión y el manifiesto.
        prefix = stem.encode("utf-8")[:180].decode("utf-8", errors="ignore")
        stem = prefix + "-" + hashlib.sha256(os.fsencode(stem)).hexdigest()[:12]
    return output / stem, output / f"{stem}{path.suffix}"


def _key(name: str) -> str:
    # La simulación también contempla volúmenes que no distinguen mayúsculas.
    return unicodedata.normalize("NFC", name).casefold()


def _destination(first: Path, second: Path, reserved: set[str]) -> Path:
    def candidates() -> Iterator[Path]:
        yield first
        yield second
        for number in count(2):
            yield Path(f"{second}.{number}")

    suffixes = [_MANIFEST, *(f".{fmt}" for fmt in FORMATS)]

    def occupied(path: Path) -> bool:
        return _key(path.name) in reserved or os.path.lexists(path)

    return next(
        base for base in candidates() if not any(occupied(Path(f"{base}{ext}")) for ext in suffixes)
    )


def _publish(source: Path, target: Path) -> None:
    # En Windows rename falla si el destino existe. En POSIX podría sobrescribirlo.
    if os.name == "nt":
        source.rename(target)
    else:
        os.link(source, target)


def check_output(output: Path) -> None:
    """Comprueba la publicación antes de gastar tiempo en inferencia o descargas."""
    try:
        with tempfile.TemporaryDirectory(dir=output, prefix=".whisper-") as staging:
            probe = Path(staging) / "probe"
            probe.touch()
            _publish(probe, Path(staging) / "target")
    except OSError as exc:
        raise RuntimeError(
            "No es posible publicar resultados de forma segura. Revisa los permisos "
            "y elige una carpeta local con --output (en macOS, usa un volumen APFS)."
        ) from exc


def _save(
    base: Path, transcript: Transcript, options: Options, signature: dict[str, str | int]
) -> None:
    with tempfile.TemporaryDirectory(dir=base.parent, prefix=".whisper-") as staging:
        staged: list[tuple[Path, Path]] = []

        def prepare(suffix: str, text: str) -> str:
            temporary = Path(staging) / suffix
            content = text.encode("utf-8")
            with temporary.open("xb") as stream:
                temporary.chmod(0o600)
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            staged.append((temporary, Path(f"{base}.{suffix}")))
            return hashlib.sha256(content).hexdigest()

        outputs = {fmt: prepare(fmt, render(transcript, fmt, options)) for fmt in options.formats}
        manifest = {"signature": signature, "outputs": outputs, "device": transcript.device}
        prepare("whisper.json", json.dumps(manifest, indent=2) + "\n")
        for source, target in staged:
            _publish(source, target)


def _transcribe(
    transcribe: Transcribe, path: Path, state: tuple[int, ...], retries: int
) -> Transcript:
    for attempt in count():
        if _state(path) != state:
            raise ValueError("La entrada cambió antes de la transcripción. Repite el lote.")
        try:
            return transcribe(path)
        except Exception:
            if attempt >= retries:
                raise
            print(f"Reintento {attempt + 1}/{retries} para {display(path.name)}", file=sys.stderr)


def run_batch(
    inputs: list[Path],
    output: Path,
    options: Options,
    load_engine: Callable[[Options], Transcribe],
    *,
    recursive: bool = False,
    force: bool = False,
    retries: int = 0,
    dry_run: bool = False,
) -> int:
    """Procesa una vez cada ruta. Un lote vacío o ya completado no carga el motor."""
    started = time.monotonic()
    done = skipped = planned = errors = 0
    transcribe = None
    reserved: set[str] = set()
    try:
        formats = set(options.formats)
        if not formats or len(formats) != len(options.formats) or formats.difference(FORMATS):
            raise ValueError("Selecciona formatos válidos sin repetirlos.")
        output = local_path(output, strict=False)
        if output.exists() and not output.is_dir():
            raise ValueError("La salida debe ser una carpeta.")
        files, errors = _discover(inputs, output, recursive)
        if not files and not errors:
            print("No hay archivos nuevos para transcribir.")
        with nullcontext() if dry_run or not files else _lock(output):
            versions = _numbered(output) if files else {}
            for index, path in enumerate(files, 1):
                print(f"[{index}/{len(files)}] {display(path.name)}", flush=True)
                try:
                    state = _state(path)
                    signature = _signature(path, options)
                    first, second = _bases(path, output)
                    candidates = (first, second, *versions.get(second.name, []))
                    complete = not force and any(
                        _complete(p, signature, options.formats) for p in candidates
                    )
                    if state != _state(path):
                        raise ValueError("La entrada cambió durante la lectura. Repite el lote.")
                    if complete:
                        skipped += 1
                        print("Ya completado.")
                        continue
                    base = _destination(first, second, reserved)
                    if base != first:
                        print("Se conservarán las salidas existentes.")
                    suffix = ",".join(options.formats)
                    if len(options.formats) > 1:
                        suffix = "{" + suffix + "}"
                    print(f"{'Previsto' if dry_run else 'Salida'}: {display(base)}.{suffix}")
                    reserved.update(_key(f"{base.name}.{fmt}") for fmt in options.formats)
                    reserved.add(_key(f"{base.name}{_MANIFEST}"))
                    if dry_run:
                        planned += 1
                        continue
                    if transcribe is None:
                        try:
                            check_output(output)
                            transcribe = load_engine(options)
                        except Exception as exc:
                            errors += 1
                            print(f"ERROR al iniciar el lote: {display(exc)}", file=sys.stderr)
                            break
                    transcript = _transcribe(transcribe, path, state, retries)
                    if state != _state(path):
                        raise ValueError("La entrada cambió. Repite el lote cuando esté estable.")
                    _save(base, transcript, options, signature)
                    done += 1
                    for warning in transcript.warnings:
                        print(f"Aviso: {warning}", file=sys.stderr)
                except Exception as exc:
                    errors += 1
                    print(f"ERROR en {display(path.name)}: {display(exc)}", file=sys.stderr)
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"ERROR: {display(exc)}", file=sys.stderr)
        errors += 1
    summary = f"Procesados: {done} · Omitidos: {skipped} · Errores: {errors}"
    if dry_run:
        summary += f" · Previstos: {planned}"
    print(f"{summary} · {time.monotonic() - started:.1f} s")
    return int(errors > 0)
