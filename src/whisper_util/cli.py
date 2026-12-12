"""Interfaz común para los lanzadores y el uso directo desde Python."""

import argparse
import os
import subprocess
import sys
from pathlib import Path

from . import batch, engines, menu
from .config import (
    DEVICES,
    ENGINES,
    FIELDS,
    LOCAL_CONFIG,
    PROFILES,
    ROOT,
    VOICE_MODES,
    default_engine,
    make_options,
    read_config,
    save_config,
)
from .diagnostics import doctor
from .stereo import load_stereo
from .types import Options

COMMANDS = ("doctor", "modelos", "descargar", "transcribir")


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        description="Transcribe audio y vídeo localmente. Sin argumentos abre el menú en una terminal.",
        epilog="Comandos antes de las opciones: doctor, modelos, descargar, transcribir. "
        "El lanzador también admite install y repair.",
        allow_abbrev=False,
    )
    ap.add_argument(
        "paths",
        nargs="*",
        type=Path,
        metavar="ruta",
        help="Archivos o carpetas desde la ubicación actual.",
    )
    ap.add_argument(
        "--input", type=Path, help="Carpeta o archivo desde la raíz del proyecto (input)."
    )
    ap.add_argument(
        "--output",
        type=Path,
        default=Path("output"),
        help="Destino desde la raíz del proyecto (output).",
    )
    ui = ap.add_mutually_exclusive_group()
    ui.add_argument("--menu", action="store_true", help="Abre la selección interactiva.")
    ui.add_argument("--no-interactivo", action="store_true", help="Procesa sin menú ni pausas.")
    cfg = ap.add_mutually_exclusive_group()
    cfg.add_argument(
        "--config", type=Path, help="Lee preferencias de un JSON en vez del archivo local."
    )
    cfg.add_argument("--sin-config", action="store_true", help="Ignora las preferencias locales.")
    ap.add_argument(
        "--guardar", action="store_true", help="Guarda las preferencias en .whisper-util.json."
    )
    ap.add_argument("--perfil", choices=PROFILES, help="Aplica un perfil de transcripción.")
    ap.add_argument("--motor", choices=ENGINES, help="Motor local (auto elige uno instalado).")
    ap.add_argument("--modelo", help="Nombre del modelo, por ejemplo base, small o large-v3.")
    ap.add_argument("--idioma", help="auto, es, en, Spanish u otro código compatible.")
    ap.add_argument(
        "--dispositivo", choices=DEVICES, help="MPS experimental requiere faster en Apple Silicon."
    )
    ap.add_argument(
        "--formatos", "--formato", help="Lista separada por comas: txt,md,json,srt,vtt,csv."
    )
    ap.add_argument(
        "--tarea", choices=("transcribe", "translate"), help="Transcribir o traducir al inglés."
    )
    prompt = ap.add_mutually_exclusive_group()
    prompt.add_argument(
        "--prompt", help="Contexto inicial para el modelo. No se guarda en preferencias."
    )
    prompt.add_argument(
        "--prompt-archivo",
        type=Path,
        help="Lee contexto UTF-8 sin exponerlo en la línea de comandos.",
    )
    for key, description in (
        ("tiempos", "Incluye marcas de tiempo en TXT y Markdown."),
        ("palabras", "Solicita tiempos por palabra, disponibles en JSON."),
        ("vad", "Filtra silencios con faster."),
        ("diarizacion", "Distingue interlocutores con pyannote.audio."),
        ("turnos", "Agrupa intervenciones separadas con WeSpeaker (experimental, sin cuenta)."),
        ("canales", "Transcribe por separado los dos lados de una pista estéreo."),
    ):
        ap.add_argument(f"--{key}", action=argparse.BooleanOptionalAction, help=description)
    network = ap.add_mutually_exclusive_group()
    network.add_argument(
        "--sin-red",
        dest="sin_red",
        action="store_true",
        default=None,
        help="Usa solo modelos en caché.",
    )
    network.add_argument(
        "--con-red", dest="sin_red", action="store_false", help="Permite descargar pesos ausentes."
    )
    ap.add_argument(
        "--bloque-minutos",
        type=int,
        help="Divide audio largo en bloques de 1 a 240 minutos. Sin etiquetas de voz.",
    )
    ap.add_argument("--min-voces", type=int, help="Mínimo de voces esperado para diarización.")
    ap.add_argument("--max-voces", type=int, help="Máximo de voces esperado para diarización.")
    ap.add_argument(
        "--nombre",
        action="append",
        metavar="N=ETIQUETA",
        help="Nombre manual de voz o canal. Se puede repetir.",
    )
    ap.add_argument("--recursivo", action="store_true", help="Incluye subcarpetas.")
    ap.add_argument(
        "--reprocesar",
        action="store_true",
        help="Crea nuevos resultados conservando los anteriores.",
    )
    ap.add_argument(
        "--reintentos",
        type=int,
        choices=range(4),
        default=0,
        help="Reintentos adicionales por archivo.",
    )
    ap.add_argument(
        "--simular",
        action="store_true",
        help="Planifica sin cargar modelos ni escribir resultados.",
    )
    ap.add_argument(
        "--abrir", action="store_true", help="Abre la carpeta al terminar correctamente."
    )
    return ap


def preferences(args) -> dict:
    data = {}
    if args.config is not None:
        data = read_config(args.config.expanduser())
    elif not args.sin_config and LOCAL_CONFIG.exists():
        data = read_config(LOCAL_CONFIG)
    if args.perfil:
        data.update(dict.fromkeys(VOICE_MODES, False))
        data.update(PROFILES[args.perfil])
    if any(getattr(args, mode) for mode in VOICE_MODES):
        data.update(dict.fromkeys(VOICE_MODES, False))
    data.update({key: getattr(args, key) for key in FIELDS if getattr(args, key) is not None})
    return data


def paths(args) -> tuple[list[Path], Path]:
    if args.input is not None and args.paths:
        raise ValueError("Usa archivos posicionales o --input, no ambos.")
    source = [path.expanduser().absolute() for path in args.paths]
    if not source:
        source = [ROOT / (args.input or Path("input")).expanduser()]
    return source, ROOT / args.output.expanduser()


def _prompt(args) -> str | None:
    if args.prompt_archivo is None:
        return args.prompt
    path = batch.local_path(args.prompt_archivo.expanduser())
    if not path.is_file() or path.stat().st_size > 65536:
        raise ValueError("El contexto debe ser un archivo UTF-8 de hasta 64 KiB.")
    try:
        return path.read_text(encoding="utf-8-sig").strip() or None
    except UnicodeError:
        raise ValueError("Guarda el contexto como texto UTF-8.") from None


def execute(argv: list[str]) -> int:
    interactive = not argv and sys.stdin.isatty() and sys.stdout.isatty()
    command = argv.pop(0) if argv and argv[0] in COMMANDS else "transcribir"
    args = parser().parse_intermixed_args(argv)
    if args.menu and command != "transcribir":
        raise ValueError("--menu se usa al transcribir.")
    if args.simular and (args.guardar or command != "transcribir"):
        raise ValueError(
            "Usa --simular solo para planificar una transcripción sin guardar preferencias."
        )
    try:
        try:
            data = preferences(args)
            if interactive:
                make_options(data)
        except ValueError as error:
            if not interactive:
                raise
            print(f"Preferencias inválidas. {error}")
            print("Se abrirá el menú sin preferencias y sin red. Tu archivo se conserva.")
            data = {"sin_red": True}
        if interactive or args.menu:
            source, output = paths(args)
            print(
                f"Entrada {', '.join(map(batch.display, source))} · Salida {batch.display(output)}"
            )
            command, data = menu.choose(data, args)
            if command == "salir":
                return 0
        if command == "modelos":
            selected = data.get("motor", "auto")
            if selected not in ENGINES:
                raise ValueError("Revisa el motor configurado o usa --sin-config.")
            for engine in ENGINES[1:] if selected == "auto" else [selected]:
                menu.show_models(engine)
            return 0
        options = make_options(
            data,
            prompt=_prompt(args),
            names=args.nombre,
            minimum=args.min_voces,
            maximum=args.max_voces,
            block_minutes=args.bloque_minutos,
        )
    except ValueError as error:
        if command == "doctor":
            return doctor(
                *paths(args), make_options({"motor": default_engine()}), config_error=str(error)
            )
        raise
    inputs, output = paths(args)
    if command == "doctor":
        return doctor(inputs, output, options)
    if args.guardar and not args.simular:
        save_config(options, LOCAL_CONFIG)
        print("Preferencias guardadas en .whisper-util.json.")
    if command == "descargar":
        engines.load_engine(options)
        print(f"Modelo preparado · {options.engine} / {options.model}")
        return 0
    destination = batch.local_path(output, strict=False)
    if destination.is_relative_to(ROOT) and not destination.is_relative_to(ROOT / "output"):
        print(
            "Aviso: fuera de output/ Git podría incluir resultados. Revisa el destino antes de publicar.",
            file=sys.stderr,
        )
    print(f"Transcripción local · {menu.describe(options)}")
    if options.word_timestamps and "json" not in options.formats:
        print("Aviso: añade json a --formatos para conservar los tiempos por palabra.")

    def prepare(selected: Options):
        if interactive or args.menu:
            menu.offer_turns(selected)
        return load_stereo(selected) if selected.split_channels else engines.load_engine(selected)

    result = batch.run_batch(
        inputs,
        output,
        options,
        prepare,
        recursive=args.recursivo,
        force=args.reprocesar,
        retries=args.reintentos,
        dry_run=args.simular,
    )
    if args.abrir and not result and not args.simular and output.is_dir():
        if sys.platform == "darwin":
            subprocess.run(
                ["/usr/bin/open", "-a", "Finder", str(destination)], check=True, timeout=10
            )
        elif os.name == "nt":
            os.startfile(destination, "explore")
    return result


def main(argv: list[str] | None = None) -> int:
    try:
        return execute(list(sys.argv[1:] if argv is None else argv))
    except (EOFError, KeyboardInterrupt):
        print("\nInterrumpido. Se conservaron los resultados completados.", file=sys.stderr)
        return 130
    except ValueError as error:
        print(f"Configuración inválida. {error}", file=sys.stderr)
        return 2
    except (OSError, ImportError, RuntimeError, subprocess.SubprocessError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
