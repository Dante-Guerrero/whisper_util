"""Preferencias locales sin rutas, nombres de interlocutores, prompts ni credenciales."""

import json
import os
import platform
import tempfile
from dataclasses import asdict
from pathlib import Path

from . import engines
from .batch import local_path
from .exporters import FORMATS
from .types import Options

ROOT = Path(__file__).resolve().parents[2]
LOCAL_CONFIG = ROOT / ".whisper-util.json"
ENGINES = ("auto", "openai", "faster")
DEVICES = ("auto", "cpu", "cuda", "mps")
PROFILES = {
    "rapido": {"modelo": "tiny"},
    "equilibrado": {"modelo": "base"},
    "calidad": {"modelo": "large-v3"},
    "reunion": {
        "modelo": "small",
        "turnos": True,
        "tiempos": True,
        "formatos": ["txt", "json"],
    },
}
# La configuración persistente es una lista permitida, también al importar.
FIELDS = {
    "motor": "engine",
    "modelo": "model",
    "idioma": "language",
    "dispositivo": "device",
    "formatos": "formats",
    "tarea": "task",
    "tiempos": "timestamps",
    "palabras": "word_timestamps",
    "vad": "vad",
    "sin_red": "offline",
    "diarizacion": "diarize",
    "canales": "split_channels",
    "turnos": "group_turns",
}


VOICE_MODES = ("diarizacion", "canales", "turnos")


def read_config(path: Path) -> dict:
    try:
        path = local_path(path)
        if not path.is_file():
            raise ValueError("La configuración debe ser un archivo JSON regular.")
        with path.open("rb") as file:
            raw = file.read(65537)
        if len(raw) > 65536:
            raise ValueError("El archivo de preferencias supera 64 KiB.")
        values = json.loads(raw.decode("utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError, RecursionError) as exc:
        raise ValueError(
            f"No se pudo leer {path}. Revisa el JSON UTF-8 o usa --sin-config."
        ) from exc
    if not isinstance(values, dict) or values.keys() - FIELDS.keys():
        raise ValueError(
            "Preferencias desconocidas. Revisa la guía de configuración o usa --sin-config."
        )
    for key, value in values.items():
        default = getattr(Options(), FIELDS[key])
        if key == "formatos":
            if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
                raise ValueError("formatos requiere una lista de textos.")
        elif isinstance(default, bool):
            if not isinstance(value, bool):
                raise ValueError(f"{key} requiere true o false.")
        elif not isinstance(value, str):
            raise ValueError(f"{key} requiere texto.")
    return values


def save_config(options: Options, path: Path = LOCAL_CONFIG) -> None:
    data = asdict(options)
    safe = {key: data[field] for key, field in FIELDS.items()}
    safe["idioma"] = options.language or "auto"
    if path.is_symlink():
        raise ValueError("No se guardan preferencias sobre enlaces simbólicos.")
    with tempfile.TemporaryDirectory(dir=path.parent, prefix=".whisper-") as staging:
        tmp = Path(staging) / path.name
        tmp.write_text(json.dumps(safe, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.chmod(0o600)
        os.replace(tmp, path)


def default_engine() -> str:
    available = engines.available_engines()
    intel_mac = platform.system() == "Darwin" and platform.machine() == "x86_64"
    arm_windows = platform.system() == "Windows" and platform.machine().lower() in (
        "arm64",
        "aarch64",
    )
    preferred = "faster" if intel_mac or arm_windows else "openai"
    return preferred if not available or preferred in available else available[0]


def parse_names(items: list[str]) -> dict[int, str]:
    names = {}
    for item in items:
        number, sep, name = item.partition("=")
        name = name.strip()
        if (
            not sep
            or not number.isdecimal()
            or not 1 <= int(number) <= 999
            or not name.isprintable()
            or not name
        ):
            raise ValueError("Usa --nombre 1=Nombre con un número positivo y un nombre legible.")
        if int(number) in names:
            raise ValueError("Se repite el número de interlocutor en --nombre.")
        names[int(number)] = name
    return names


def make_options(
    values: dict,
    *,
    prompt: str | None = None,
    names: list[str] | None = None,
    minimum: int | None = None,
    maximum: int | None = None,
    block_minutes: int | None = None,
) -> Options:
    """Recibe solo campos de preferencias, ya combinados con el perfil y la CLI."""
    defaults = Options()
    engine = values.get("motor", "auto")
    if engine not in ENGINES:
        raise ValueError("Motor inválido. Usa openai, faster o auto.")
    if engine == "auto":
        engine = default_engine()
    model = values.get("modelo", defaults.model)
    if model not in engines.models(engine):
        raise ValueError(f"Modelo no compatible con {engine}. Consulta «modelos».")
    device = values.get("dispositivo", defaults.device)
    if device not in DEVICES or (device == "mps" and engine != "faster"):
        raise ValueError("Usa auto, cpu, cuda o mps (experimental, solo con faster).")
    task = values.get("tarea", defaults.task)
    if task not in ("transcribe", "translate"):
        raise ValueError("La tarea debe ser transcribe o translate.")
    if task == "translate" and "turbo" in model:
        raise ValueError("Para traducir al inglés selecciona un modelo distinto de turbo.")
    if values.get("vad") and engine != "faster":
        raise ValueError("La detección de voz --vad requiere --motor faster.")
    formats = values.get("formatos", defaults.formats)
    if isinstance(formats, str):
        formats = formats.split(",")
    formats = tuple(dict.fromkeys(item.strip().lower() for item in formats))
    if not formats or set(formats) - set(FORMATS):
        raise ValueError(f"Elige formatos separados por comas entre {', '.join(FORMATS)}.")
    language = engines.normalize_language(values.get("idioma"))
    if language == "yue" and model not in ("large", "large-v3", "turbo", "large-v3-turbo"):
        raise ValueError("Para el código yue selecciona large-v3 o turbo.")
    if block_minutes is not None:
        if not 1 <= block_minutes <= 240:
            raise ValueError("Elige bloques entre 1 y 240 minutos.")
        if any(values.get(mode) for mode in VOICE_MODES):
            raise ValueError(
                "Los bloques no conservan etiquetas de voz. Desactiva --canales, --turnos y --diarizacion."
            )
    if sum(bool(values.get(mode)) for mode in VOICE_MODES) > 1:
        raise ValueError("Selecciona solo una opción entre --turnos, --canales y --diarizacion.")
    labels = parse_names(names or [])
    if values.get("canales") and set(labels) - {1, 2}:
        raise ValueError("En estéreo solo existen los canales 1 y 2.")
    if (
        minimum is not None or maximum is not None or (names and not values.get("canales"))
    ) and not (values.get("diarizacion") or values.get("turnos")):
        raise ValueError("Las opciones de interlocutores requieren --diarizacion o --turnos.")
    if any(n is not None and n < 1 for n in (minimum, maximum)) or (
        minimum and maximum and minimum > maximum
    ):
        raise ValueError(
            "El mínimo y el máximo de interlocutores deben ser positivos y estar en orden."
        )
    kwargs = {FIELDS[key]: value for key, value in values.items() if isinstance(value, bool)}
    return Options(
        engine=engine,
        model=model,
        device=device,
        task=task,
        formats=formats,
        language=language,
        initial_prompt=prompt,
        min_speakers=minimum,
        max_speakers=maximum,
        block_minutes=block_minutes,
        speaker_names=labels,
        **kwargs,
    )
