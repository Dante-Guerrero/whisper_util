"""Instalación y arranque compartidos por Finder, CMD y terminales."""

import argparse
import importlib.util
import os
import platform
import subprocess
import sys
import sysconfig
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
VENV = ROOT / ".venv"
WINDOWS = sys.platform == "win32"
PYTHON = VENV / ("Scripts/python.exe" if WINDOWS else "bin/python")
LAUNCHER = "main.cmd" if WINDOWS else "./main.command"
MODULES = {"openai": "whisper", "faster": "faster_whisper"}


def project_python() -> bool:
    return sys.prefix != sys.base_prefix and Path(sys.prefix).resolve() == VENV.resolve()


def default_engine() -> str:
    if sys.platform == "darwin" and platform.machine() == "x86_64":
        return "faster"
    if sysconfig.get_platform() == "win-arm64":
        return "faster"
    return "openai"


def installed_engine() -> str | None:
    if project_python():
        for engine, module in MODULES.items():
            if importlib.util.find_spec(module):
                return engine
    return None


def check_platform(engine: str, diarization: bool) -> None:
    if sys.version_info[:2] not in {(3, 11), (3, 12)} or sys.maxsize <= 2**32:
        raise RuntimeError("Usa Python 3.11 o 3.12 de 64 bits.")
    if sys.platform == "darwin":
        minimum = 13 if platform.machine() == "x86_64" else 14
        if int(platform.mac_ver()[0].split(".")[0]) < minimum:
            raise RuntimeError(f"Esta instalación requiere macOS {minimum} o posterior.")
    elif not WINDOWS:
        raise RuntimeError("El instalador automático admite macOS y Windows.")
    if default_engine() == "faster" and (engine == "openai" or diarization):
        raise RuntimeError(
            "No hay paquetes actuales de PyTorch para esta arquitectura. "
            f"Usa {LAUNCHER} install faster sin diarización."
        )


def executable(name: str) -> Path | None:
    # En Windows, shutil.which de Python 3.11 también buscaría en la carpeta del audio.
    for directory in os.get_exec_path():
        candidate = Path(directory) / (f"{name}.exe" if WINDOWS else name)
        if candidate.is_absolute() and candidate.is_file() and os.access(candidate, os.X_OK):
            return candidate
    return None


def refresh_windows_path() -> None:
    """WinGet puede crear un alias o añadir su directorio al PATH del usuario."""
    import winreg

    paths = os.get_exec_path()
    local = os.environ.get("LOCALAPPDATA")
    if local:
        paths.append(str(Path(local) / "Microsoft/WinGet/Links"))
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
            value, _ = winreg.QueryValueEx(key, "Path")
        paths.extend(winreg.ExpandEnvironmentStrings(value).split(os.pathsep))
    except OSError:
        pass  # El usuario puede no tener un PATH distinto del del sistema.
    os.environ["PATH"] = os.pathsep.join(dict.fromkeys(paths))


def child_environment() -> dict[str, str]:
    return {
        k: v
        for k, v in os.environ.items()
        if k.upper() not in {"HF_TOKEN", "HUGGING_FACE_HUB_TOKEN", "HF_TOKEN_PATH", "FFREPORT"}
    }


def ensure_ffmpeg() -> None:
    binary = executable("ffmpeg")
    if not binary:
        print("Falta FFmpeg. Instalando con el gestor del sistema...", flush=True)
        if WINDOWS and (winget := executable("winget")):
            command = [
                winget,
                "install",
                "--exact",
                "--id",
                "Gyan.FFmpeg",
                "--source",
                "winget",
                "--scope",
                "user",
                "--silent",
                "--disable-interactivity",
                "--accept-package-agreements",
                "--accept-source-agreements",
            ]
        elif sys.platform == "darwin" and (brew := executable("brew")):
            command = [brew, "install", "ffmpeg"]
        else:
            raise RuntimeError(
                "Instala FFmpeg desde https://ffmpeg.org/download.html "
                "y añade su carpeta bin al PATH."
            )
        subprocess.run(command, check=True, timeout=900, env=child_environment())
        if WINDOWS:
            refresh_windows_path()
        binary = executable("ffmpeg")
    if not binary:
        raise RuntimeError("Reabre la terminal para actualizar PATH y repite la instalación.")
    subprocess.run(
        [binary, "-version"],
        stdout=subprocess.DEVNULL,
        check=True,
        timeout=15,
        env=child_environment(),
    )


@contextmanager
def protect_environment(repair: bool):
    """Respaldo reversible. Los venv se crean en su ruta definitiva."""
    lock = ROOT / ".venv.install.lock"
    try:
        lock.mkdir()
    except FileExistsError:
        raise RuntimeError(
            "Instalación en curso. Si se interrumpió, confirma que terminó "
            "antes de retirar el directorio vacío .venv.install.lock."
        ) from None
    backup = None
    try:
        if VENV.is_symlink() or VENV.resolve() != VENV:
            raise RuntimeError("Por seguridad, .venv debe ser un directorio local sin enlaces.")
        if VENV.exists() and repair:
            if project_python() or not VENV.is_dir():
                raise RuntimeError("Cierra el entorno y ejecuta repair con Python del sistema.")
            backup = ROOT / f".venv.backup-{uuid4().hex[:12]}"
            VENV.rename(backup)
            print(f"Entorno anterior conservado en {backup.name}.", flush=True)
        try:
            yield
        except BaseException:
            if backup is not None:
                if VENV.exists():
                    partial = ROOT / f".venv.backup-incomplete-{uuid4().hex[:12]}"
                    VENV.rename(partial)
                    print(f"Instalación incompleta conservada en {partial.name}.")
                backup.rename(VENV)
                print("Se restauró el entorno anterior.")
            raise
    finally:
        lock.rmdir()


def install(engine: str, diarization: bool, repair: bool, turns: bool = False) -> None:
    check_platform(engine, diarization)
    print(f"Python {platform.python_version()} · {platform.machine()} · {engine}", flush=True)
    with protect_environment(repair):
        if VENV.exists() and not project_python():
            raise RuntimeError(
                f"El entorno está incompleto o es incompatible. Ejecuta {LAUNCHER} repair {engine}."
            )
        if engine == "openai" or diarization:
            ensure_ffmpeg()
        if not VENV.exists():
            subprocess.run(
                [sys.executable, "-I", "-m", "venv", VENV],
                check=True,
                timeout=120,
                env=child_environment(),
            )
        # Nunca instalar paquetes globales, ni siquiera si se dañó pyvenv.cfg.
        pip = [
            PYTHON,
            "-I",
            "-m",
            "pip",
            "--require-virtualenv",
            "--no-input",
            "--disable-pip-version-check",
            "--timeout",
            "30",
            "--retries",
            "2",
        ]
        # No heredar índices secundarios ni un destino global configurado por otra app.
        env = {
            key: value
            for key, value in child_environment().items()
            if not key.upper().startswith("PIP_")
            or key.upper()
            in {
                "PIP_CACHE_DIR",
                "PIP_NO_CACHE_DIR",
                "PIP_CERT",
                "PIP_PROXY",
            }
        }
        env["PIP_CONFIG_FILE"] = os.devnull
        filename = "requirements.txt" if engine == "openai" else "requirements-faster.txt"
        packages = ["-r", ROOT / filename]
        imports = f"import {MODULES[engine]}"
        if turns:
            packages.extend(["-r", ROOT / "requirements-turns.txt"])
            imports += "; import kaldi_native_fbank, onnxruntime, huggingface_hub"
        if diarization:
            packages.extend(["-r", ROOT / "requirements-diarization.txt"])
            imports += "; from pyannote.audio import Pipeline"
        subprocess.run(
            [
                *pip,
                "install",
                "--index-url",
                "https://pypi.org/simple",
                "--only-binary=torch,torchaudio,torchcodec,ctranslate2,av,onnxruntime,numba,kaldi-native-fbank",
                *packages,
            ],
            check=True,
            timeout=1200,
            env=env,
        )
        subprocess.run([*pip, "check"], check=True, timeout=90, env=env)
        subprocess.run(
            [PYTHON, "-I", "-c", imports], check=True, timeout=180, env=child_environment()
        )
        for directory in ("input", "output"):
            (ROOT / directory).mkdir(exist_ok=True)
    print(f"Instalación verificada. Ejecuta {LAUNCHER} para empezar.", flush=True)


def run(args: list[str], interactive: bool) -> int:
    if WINDOWS and not executable("ffmpeg"):
        refresh_windows_path()
    if args and args[0].lower() in {"install", "repair"}:
        parser = argparse.ArgumentParser(
            prog=f"{LAUNCHER} {args[0]}",
            description="Instala o repara el entorno local y comprueba las dependencias.",
        )
        parser.add_argument(
            "motor", nargs="?", choices=MODULES, default=installed_engine() or default_engine()
        )
        parser.add_argument("--diarizacion", action="store_true", help="Añade pyannote.audio")
        parser.add_argument(
            "--turnos", action="store_true", help="Agrupa intervenciones con WeSpeaker sin cuenta"
        )
        options = parser.parse_args(args[1:])
        install(options.motor, options.diarizacion, args[0].lower() == "repair", options.turnos)
        return 0

    python = sys.executable
    current = installed_engine() if interactive else None
    if interactive and (not current or (current == "openai" and not executable("ffmpeg"))):
        repair = VENV.exists() and not project_python()
        action = "Reparar con respaldo" if repair else "Instalar"
        engine = current or default_engine()
        display = "OpenAI Whisper" if engine == "openai" else "faster-whisper"
        alternative = ", F para faster-whisper" if not current and engine == "openai" else ""
        choice = input(f"{action} {display} con Enter{alternative} o N para cancelar: ")
        choice = choice.strip().lower()
        if alternative and choice in {"f", "faster"}:
            engine = "faster"
        elif choice not in {"", "s", "sí", "si"}:
            return 0
        install(engine, False, repair)
        python = PYTHON

    # Mantener el directorio de trabajo para los argumentos posicionales.
    command = [python, "-E", "-s", "-X", "utf8", ROOT / "src/transcribir_whisper.py", *args]
    return subprocess.run(command, check=False).returncode


def main() -> int:
    os.environ["PYANNOTE_METRICS_ENABLED"] = "0"
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
    os.environ["HF_HUB_DISABLE_IMPLICIT_TOKEN"] = "1"
    interactive = len(sys.argv) == 1 and sys.stdin.isatty() and sys.stdout.isatty()
    try:
        result = run(sys.argv[1:], interactive)
    except (KeyboardInterrupt, EOFError):
        return 130
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        print(f"Diagnóstico: {LAUNCHER} doctor. Reparación: {LAUNCHER} repair.", file=sys.stderr)
        result = 1
    if interactive:
        try:
            input("Pulsa Enter para cerrar...")
        except (KeyboardInterrupt, EOFError):
            pass
    return result


if __name__ == "__main__":
    raise SystemExit(main())
