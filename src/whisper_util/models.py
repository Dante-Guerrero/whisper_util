"""Catálogo multilingüe y gestión local de pesos con versiones e integridad verificadas."""

import hashlib
import importlib.util
import os
import re
import sys
import tempfile
import urllib.request
from pathlib import Path
from typing import Any

from .types import Options

_PACKAGES = {"openai": "whisper", "faster": "faster_whisper"}
# Sólo modelos multilingües. Ninguna opción se interpreta como ruta o repo remoto.
_MODELS = (
    "tiny",
    "base",
    "small",
    "medium",
    "large-v1",
    "large-v2",
    "large-v3",
    "turbo",
    "large",
    "large-v3-turbo",
)
_ALIASES = {"large": "large-v3", "turbo": "large-v3-turbo"}
# Revisión y SHA-256 de model.bin del catálogo de faster-whisper 1.2.1.
# Origen de cada par: https://huggingface.co/api/models/{repo}?blobs=true
_FASTER = {
    "tiny": (
        "d90ca5fe260221311c53c58e660288d3deb8d356",
        "dcb76c6586fc06cbdac6dd21f14cfd129cc4cdd9dce19bf4ffa62e59cbe6e6d1",
    ),
    "base": (
        "ebe41f70d5b6dfa9166e2c581c45c9c0cfc57b66",
        "d01c3014881c9c6f3133c182f3d2887eb6ca1c789a7538c5c007196857a0a6a9",
    ),
    "small": (
        "536b0662742c02347bc0e980a01041f333bce120",
        "3e305921506d8872816023e4c273e75d2419fb89b24da97b4fe7bce14170d671",
    ),
    "medium": (
        "08e178d48790749d25932bbc082711ddcfdfbc4f",
        "9b45e1009dcc4ab601eff815b61d80e60ce3fd8c74c1a14f4a282258286b51ae",
    ),
    "large-v1": (
        "b07c8d4be0be90092aa01a29c975077acb8d15c9",
        "a3cce8081a5414206ab09a80aa410ebf9965feef52adafeead13f4a83398b1d1",
    ),
    "large-v2": (
        "f0fe81560cb8b68660e564f55dd99207059c092e",
        "bf2a9746382e1aa7ffff6b3a0d137ed9edbd9670c3b87e5d35f5e85e70d0333a",
    ),
    "large-v3": (
        "edaa852ec7e145841d8ffdb056a99866b5f0a478",
        "69f74147e3334731bc3a76048724833325d2ec74642fb52620eda87352e3d4f1",
    ),
    "large-v3-turbo": (
        "0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf",
        "e76620f83d5f5b69efd3d87e3dc180c1bd21df9fbebacfd4335e5e1efcc018da",
    ),
}
_LANGUAGES = frozenset(
    "af am ar as az ba be bg bn bo br bs ca cs cy da de el en es et eu fa fi fo fr gl gu "
    "ha haw he hi hr ht hu hy id is it ja jw ka kk km kn ko la lb ln lo lt lv mg mi mk "
    "ml mn mr ms mt my ne nl nn no oc pa pl ps pt ro ru sa sd si sk sl sn so sq sr su sv "
    "sw ta te tg th tk tl tr tt uk ur uz vi yi yo yue zh".split()
)
_NAMES = {
    "español": "es",
    "espanol": "es",
    "castellano": "es",
    "spanish": "es",
    "inglés": "en",
    "ingles": "en",
    "english": "en",
    "portugués": "pt",
    "portugues": "pt",
    "portuguese": "pt",
    "francés": "fr",
    "frances": "fr",
    "french": "fr",
    "alemán": "de",
    "aleman": "de",
    "german": "de",
    "italiano": "it",
    "italian": "it",
    "chino": "zh",
    "chinese": "zh",
    "japonés": "ja",
    "japones": "ja",
    "japanese": "ja",
}


def normalize_language(language: str | None) -> str | None:
    if language is None:
        return None
    key = language.strip().lower()
    if key == "auto":
        return None
    code = _NAMES.get(key, key)
    if code not in _LANGUAGES:
        raise ValueError("Idioma desconocido. Usa auto o un código de Whisper como es, en o pt.")
    return code


def available_engines() -> list[str]:
    """Detecta instalaciones sin iniciar bibliotecas nativas."""
    return [key for key, package in _PACKAGES.items() if importlib.util.find_spec(package)]


def models(engine: str) -> list[str]:
    if engine not in _PACKAGES:
        raise ValueError("Elige el motor openai o faster.")
    module = sys.modules.get(_PACKAGES[engine])
    catalog = module.available_models() if hasattr(module, "available_models") else _MODELS
    return [model for model in _MODELS if model in catalog]


def _cache_root() -> Path:
    return Path(os.getenv("XDG_CACHE_HOME", Path.home() / ".cache")).expanduser()


def _faster_id(model: str) -> str:
    owner = "dropbox-dash" if model == "large-v3-turbo" else "Systran"
    return f"{owner}/faster-whisper-{model}"


def _faster_files(model: str) -> list[str]:
    # Sin tokenizer.json, Faster podría intentar descargar un tokenizador alternativo.
    files = ["model.bin", "tokenizer.json", "config.json"]
    if model.startswith("large-v3"):
        return [*files, "vocabulary.json", "preprocessor_config.json"]
    return [*files, "vocabulary.txt"]


def _complete(snapshot: Path, model: str) -> bool:
    return all(
        (snapshot / name).is_file() and (snapshot / name).stat().st_size
        for name in _faster_files(model)
    )


def hub_cache() -> Path:
    home = Path(os.getenv("HF_HOME", _cache_root() / "huggingface"))
    legacy = os.getenv("HUGGINGFACE_HUB_CACHE", home / "hub")
    return Path(os.getenv("HF_HUB_CACHE", legacy)).expanduser()


def _faster_cached(model: str) -> Path | None:
    hub = hub_cache()
    repos = [_faster_id(model)]
    if model == "large-v3-turbo":
        repos.append("mobiuslabsgmbh/faster-whisper-large-v3-turbo")
    for name in repos:
        repo = hub / ("models--" + name.replace("/", "--"))
        snapshot = repo / "snapshots" / _FASTER[model][0]
        if _complete(snapshot, model):
            return snapshot
        # Compatibilidad con instantáneas previas que reutilizan los mismos pesos.
        try:
            with (repo / "refs" / "main").open(encoding="ascii") as handle:
                revision = handle.read(64).strip()
            if re.fullmatch("[0-9a-f]{40}", revision):
                snapshot = repo / "snapshots" / revision
                if _complete(snapshot, model):
                    return snapshot
        except (OSError, UnicodeError):
            continue
    return None


def cached_models(engine: str) -> list[str]:
    """Inventario ligero. La integridad del checkpoint se verifica durante la carga."""
    cached = []
    for name in models(engine):
        model = _ALIASES.get(name, name)
        try:
            if engine == "openai":
                file = _cache_root() / "whisper" / f"{model}.pt"
                if file.is_file() and file.stat().st_size:
                    cached.append(name)
            elif _faster_cached(model):
                cached.append(name)
        except (OSError, UnicodeError):
            continue
    return cached


def openai_checkpoint(whisper: Any, name: str, offline: bool) -> Path:
    # load_model(nombre) vuelve a descargar incluso con un archivo corrupto.
    # Cargamos una ruta verificada para no escribir sobre enlaces ni romper --offline.
    url = whisper._MODELS[name]
    _, expected, filename = url.rsplit("/", 2)
    if (
        not url.startswith("https://openaipublic.azureedge.net/main/whisper/models/")
        or not re.fullmatch(r"[0-9a-f]{64}", expected)
        or filename != f"{_ALIASES.get(name, name)}.pt"
    ):
        raise RuntimeError("Catálogo de OpenAI incompatible. Reinstala openai-whisper.")
    target = _cache_root() / "whisper" / filename
    if target.is_file():
        path = target.resolve(strict=True)
        with path.open("rb") as handle:
            if hashlib.file_digest(handle, "sha256").hexdigest() == expected:
                return path
        raise RuntimeError(f"SHA-256 incorrecto en {filename}. Revisa tu caché de Whisper.")
    if target.is_symlink() or target.exists():
        raise RuntimeError(f"Revisa el enlace o la ruta a {filename} en la caché de Whisper.")
    if offline:
        raise RuntimeError(f"Falta {filename} en la caché. Descarga el modelo con conexión.")
    target.parent.mkdir(parents=True, exist_ok=True)
    print(f"Descargando {filename} desde OpenAI…", file=sys.stderr)
    with tempfile.TemporaryDirectory(dir=target.parent) as temp:
        temp_file = Path(temp) / filename
        digest = hashlib.sha256()
        with urllib.request.urlopen(url, timeout=60) as response, temp_file.open("xb") as handle:
            while chunk := response.read(1024 * 1024):
                handle.write(chunk)
                digest.update(chunk)
        if digest.hexdigest() != expected:
            raise RuntimeError("Descarga incompleta o alterada. Verifica la red y reintenta.")
        try:
            # Publicación atómica sin reemplazar una entrada creada en paralelo.
            if os.name == "nt":
                temp_file.rename(target)  # Sin sobrescritura en Windows, incluso sobre exFAT.
            else:
                os.link(temp_file, target)
        except FileExistsError:
            return openai_checkpoint(whisper, name, offline=True)
    return target


def faster_snapshot(options: Options) -> Path:
    from huggingface_hub import snapshot_download

    if options.model not in models("faster"):
        raise ValueError("Este faster-whisper no admite el modelo. Actualiza el motor.")
    name = _ALIASES.get(options.model, options.model)
    revision, expected = _FASTER[name]
    try:
        snapshot = _faster_cached(name)
        if snapshot is None and not options.offline:
            snapshot = Path(
                snapshot_download(
                    _faster_id(name),
                    revision=revision,
                    allow_patterns=_faster_files(name),
                    token=False,
                    endpoint="https://huggingface.co",
                )
            )
        if snapshot is None or not _complete(snapshot, name):
            raise RuntimeError("Caché incompleta.")
    except Exception:
        raise RuntimeError(
            "Modelo de faster-whisper no disponible. Revisa la conexión o completa "
            "la caché de Hugging Face antes de trabajar sin red."
        ) from None
    with (snapshot / "model.bin").open("rb") as handle:
        if hashlib.file_digest(handle, "sha256").hexdigest() != expected:
            raise RuntimeError(
                "SHA-256 incorrecto en model.bin. Revisa la caché de faster-whisper."
            )

    return snapshot
