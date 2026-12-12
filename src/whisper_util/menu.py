"""Guía de modelos y menú de terminal. No se importa ningún motor nativo aquí."""

import importlib
import shlex
import subprocess
import sys
from pathlib import Path

from . import engines
from .batch import local_path
from .config import PROFILES, ROOT, VOICE_MODES, default_engine, make_options
from .diagnostics import available_memory, package_version
from .types import Options

# Pesos FP16 aproximados y referencia de VRAM publicada por OpenAI, no RAM del proceso.
_GUIDE = {
    "tiny": ("75 MB", "1 GB", "muy rápido, borradores"),
    "base": ("145 MB", "1 GB", "rápido, uso cotidiano"),
    "small": ("480 MB", "2 GB", "más detalle, velocidad intermedia"),
    "medium": ("1,5 GB", "5 GB", "más exigente, lento en CPU"),
    "large-v3": ("3,1 GB", "10 GB", "máxima calidad, muy lento en CPU"),
    "turbo": ("1,6 GB", "6 GB", "rápido para su tamaño, sin traducción"),
}
_ALIASES = {"large": "large-v3", "large-v3-turbo": "turbo"}


def recommend(engine: str) -> str:
    memory = available_memory()
    if memory is not None and memory < 3 * 2**30:
        return "tiny"
    local = engines.cached_models(engine)
    if memory and memory >= 5 * 2**30 and "small" in local:
        return "small"
    if "base" not in local and "tiny" in local:
        return "tiny"
    return "base"


def show_models(engine: str) -> None:
    local = set(engines.cached_models(engine))
    supported = engines.models(engine)
    state = "instalado" if engine in engines.available_engines() else "requiere instalación"
    print(f"\nMotor {engine} ({state}) · Modelos multilingües")
    print("Modelo            Caché    Descarga   VRAM     Orientación")
    for model in supported:
        key = _ALIASES.get(model, model)
        size, gpu, hint = _GUIDE.get(key, ("3,1 GB", "10 GB", "versión anterior de large"))
        cached = "local" if model in local or key in local else "—"
        hint = f"alias de {key}" if model in _ALIASES else hint
        print(f"{model:<17} {cached:<8} {size:<10} {gpu:<8} {hint}")
    print("Estimaciones de pesos y VRAM de OpenAI. El uso en CPU y en faster varía.")
    print(f"Sugerencia inicial según memoria y caché · {recommend(engine)}")


def _ask(label: str, default: str) -> str:
    return input(f"{label} [{default}] ").strip() or default


def _yes(label: str, default: bool = False) -> bool:
    while True:
        answer = _ask(label + " (s/n)", "s" if default else "n").lower()
        if answer in ("s", "si", "sí", "n", "no"):
            return answer.startswith("s")
        print("Escribe s o n.")


def _select_engine(values: dict, engine: str) -> None:
    if engine == "openai" and (values.get("vad") or values.get("dispositivo") == "mps"):
        print("Al usar OpenAI se desactiva VAD y se vuelve al dispositivo automático.")
        values.update(vad=False, dispositivo="auto")
    values["motor"] = engine


def _dropped_paths(value: str) -> list[Path]:
    """Acepta una ruta literal o varias rutas pegadas por el gestor de archivos."""
    path = Path(value).expanduser()
    if local_path(path, strict=False).exists():
        return [path]
    parts = shlex.split(value, posix=sys.platform != "win32")
    paths = [Path(part.strip('"')).expanduser() for part in parts if part.strip('"')]
    if paths and all(local_path(item, strict=False).exists() for item in paths):
        return paths
    raise ValueError("No se encontró la ruta. Comprueba el nombre del archivo o carpeta.")


def _custom(values: dict, args) -> dict:
    current = make_options(values)
    engines_here = engines.available_engines()
    if len(engines_here) > 1:
        engine = _ask(f"Motor ({', '.join(engines_here)})", current.engine)
        if engine not in engines_here:
            raise ValueError("Elige un motor instalado.")
        _select_engine(values, engine)
    engine = make_options(values).engine
    show_models(engine)
    values["modelo"] = _ask("Nombre del modelo", current.model)
    values["idioma"] = _ask("Idioma (auto, es, en, fr…)", current.language or "auto")
    values["formatos"] = _ask("Formatos (txt,md,json,srt,vtt,csv)", ",".join(current.formats))
    values["tiempos"] = _yes("¿Añadir tiempos a TXT y Markdown?", current.timestamps)
    print("Voces · turnos para intervenciones separadas, diarizacion con pyannote,")
    print("        canales para una voz por lado estéreo o no para texto simple.")
    speakers = _ask("Modo de voces", next((k for k in VOICE_MODES if values.get(k)), "no")).lower()
    if speakers not in (*VOICE_MODES, "no"):
        raise ValueError("Opción de voces desconocida.")
    for mode in VOICE_MODES:
        values[mode] = mode == speakers
    make_options(values)
    path = input("Rutas de archivos o carpetas (Enter para conservar la entrada) ").strip()
    if path:
        args.paths = _dropped_paths(path)
        args.input = None
    args.reprocesar = _yes(
        "¿Generar otra copia aunque ya exista un resultado válido?", args.reprocesar
    )
    args.guardar = _yes("¿Recordar estas preferencias en este equipo?", args.guardar)
    return values


def choose(values: dict, args) -> tuple[str, dict]:
    installed = engines.available_engines()
    if installed and values.get("motor", "auto") not in ["auto", *installed]:
        print(f"El motor elegido no está instalado. Disponible en esta sesión · {installed[0]}")
        if not _yes("¿Continuar con el motor disponible?", True):
            return "salir", values
        _select_engine(values, installed[0])
    if "modelo" not in values:
        engine = values.get("motor", "auto")
        values["modelo"] = recommend(default_engine() if engine == "auto" else engine)
    while True:
        current = make_options(values)
        print("\nWHISPER_UTIL · Transcripción local")
        print(f"  Enter  Continuar con {describe(current)}")
        print("  1      Rápido · tiny")
        print("  2      Equilibrado · base")
        print("  3      Máxima calidad · large-v3 (unos 3,1 GB)")
        print("  4      Reunión · small + turnos separados (experimental, sin cuenta)")
        print("  5      Personalizar modelo, idioma, formatos, voces y origen")
        print("  M      Modelos    P  Vista previa    D  Diagnóstico    Q  Salir")
        selection = input("Elige una opción o pulsa Enter ").strip().lower()
        if not selection:
            return "transcribir", values
        if selection in {"1", "2", "3", "4"}:
            preset = list(PROFILES.values())[int(selection) - 1]
            selected = {**values, **dict.fromkeys(VOICE_MODES, False), **preset}
            return "transcribir", selected
        if selection == "5":
            try:
                return "transcribir", _custom(values.copy(), args)
            except ValueError as error:
                print(f"Revisa la selección. {error}")
        elif selection == "p":
            args.simular = True
            return "transcribir", values
        elif selection == "d":
            return "doctor", values
        elif selection == "m":
            show_models(current.engine)
        elif selection == "q":
            return "salir", values
        else:
            print("Elige una opción de la lista.")


def describe(options: Options) -> str:
    voice = " · voces" if options.diarize else " · por canal" if options.split_channels else ""
    if options.group_turns:
        voice = " · turnos experimentales"
    if options.offline:
        voice += " · sin red"
    task = " · traducción al inglés" if options.task == "translate" else ""
    return (
        f"{options.engine} / {options.model} · {options.language or 'idioma automático'}"
        f" · {', '.join(options.formats)}{task}{voice}"
    )


def offer_turns(options: Options) -> None:
    """Solo durante la carga interactiva, con trabajo pendiente y acceso a red."""
    if not options.group_turns or options.offline or package_version("kaldi-native-fbank"):
        return
    if Path(sys.prefix).resolve() != (ROOT / ".venv").resolve() or sys.prefix == sys.base_prefix:
        return
    print("WeSpeaker agrupa intervenciones separadas. No reconoce identidades.")
    if not _yes("¿Instalar el complemento local y descargar sus pesos (unos 27 MB)?", True):
        raise RuntimeError("Instalación cancelada. Elige otro perfil para omitir los turnos.")
    subprocess.run(
        [
            sys.executable,
            "-I",
            "-X",
            "utf8",
            ROOT / "scripts/bootstrap.py",
            "install",
            options.engine,
            "--turnos",
        ],
        check=True,
        timeout=1500,
    )
    importlib.invalidate_caches()
