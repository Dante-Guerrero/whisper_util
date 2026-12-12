"""Diagnóstico local. Las bibliotecas nativas se prueban en un proceso aislado."""

import ctypes
import os
import platform
import re
import shutil
import subprocess
import sys
from importlib import metadata
from pathlib import Path

from . import engines
from .batch import check_output, display, local_path
from .config import ROOT
from .types import Options


def available_memory() -> int | None:
    """Estimación de RAM disponible en bytes, sin instalar psutil."""
    try:
        if sys.platform == "win32":

            class Memory(ctypes.Structure):
                _fields_ = [
                    ("length", ctypes.c_uint32),
                    ("load", ctypes.c_uint32),
                    ("total", ctypes.c_uint64),
                    ("available", ctypes.c_uint64),
                    ("other", ctypes.c_uint64 * 5),
                ]

            info = Memory()
            info.length = ctypes.sizeof(info)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(info)):
                return info.available
        elif sys.platform == "darwin":
            stats = subprocess.check_output(["/usr/bin/vm_stat"], text=True, timeout=3)
            pages = dict(re.findall(r"Pages (\w+):\s+(\d+)", stats))
            return (int(pages["free"]) + int(pages["inactive"])) * os.sysconf("SC_PAGE_SIZE")
        elif sys.platform.startswith("linux"):
            for line in Path("/proc/meminfo").read_text().splitlines():
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) * 1024
    except (OSError, subprocess.SubprocessError, KeyError, ValueError):
        pass
    return None


def package_version(name: str) -> str | None:
    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        return None


def probe(command: list[str], timeout: int = 20) -> str | None:
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            env={
                k: v
                for k, v in os.environ.items()
                if k.upper()
                not in {"HF_TOKEN", "HUGGING_FACE_HUB_TOKEN", "HF_TOKEN_PATH", "FFREPORT"}
            },
            timeout=timeout,
            check=True,
            stdin=subprocess.DEVNULL,
            encoding="utf-8",
            errors="replace",
        )
        return result.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None


# Una biblioteca nativa dañada no debe impedir el resto del diagnóstico.
_PROBES = {
    "openai": """
import torch, whisper
print("cpu", "cuda" if torch.cuda.is_available() else "")
""",
    "faster": """
import ctranslate2 as ct, faster_whisper
print("cpu", "cuda" if ct.get_cuda_device_count() else "")
try:
    if ct.get_supported_compute_types("mps"):
        print("mps")
except (ValueError, RuntimeError, TypeError):
    pass
""",
}


def doctor(inputs: list[Path], output: Path, options: Options, *, config_error: str = "") -> int:
    errors = []

    def problem(message: str) -> None:
        print(f"  [!] {message}")
        errors.append(message)

    print(
        f"{platform.system()} {platform.mac_ver()[0] or platform.release()} · {platform.machine()} · Python {platform.python_version()}"
    )
    launcher = "main.cmd" if os.name == "nt" else "./main.command"
    install = f"{launcher} install {options.engine}"
    if sys.version_info[:2] not in ((3, 11), (3, 12)) or sys.maxsize < 2**32:
        problem(f"Usa Python 3.11 o 3.12 de 64 bits con {install}.")
    if sys.prefix == sys.base_prefix:
        problem(f"Fuera de un entorno virtual. Ejecuta {install}.")
    else:
        print(f"Entorno virtual activo en {sys.prefix}")
        if Path(sys.prefix).resolve() != (ROOT / ".venv").resolve():
            print("  Usas un entorno distinto del que abren los lanzadores.")
    if config_error:
        problem(config_error)
    else:
        print(f"Configuración válida · {options.engine} / {options.model} / {options.device}")
    ram = available_memory()
    if ram is None:
        print("RAM disponible desconocida. Consulta el monitor del sistema.")
    else:
        print(f"RAM disponible estimada {ram / 2**30:.1f} GiB")
        if ram < 3 * 2**30:
            print("  Memoria ajustada. Cierra otras aplicaciones y prueba el perfil rapido.")

    for folder in inputs:
        folder = local_path(folder, strict=False)
        print(f"Entrada {display(folder)}")
        if not (folder.is_file() or folder.is_dir()) or not os.access(folder, os.R_OK):
            problem("Revisa la ruta de entrada y sus permisos de lectura.")
    output = local_path(output, strict=False)
    print(f"Salida {display(output)}")
    try:
        parent = output
        while not parent.exists() and parent != parent.parent:
            parent = parent.parent
        if not parent.is_dir():
            raise NotADirectoryError()
        check_output(parent)
        free = shutil.disk_usage(parent).free
        print(f"Escritura disponible · {free / 1e9:.1f} GB libres en el destino")
        if free < 1e9:
            print("  Poco espacio. Libera espacio o cambia --output y revisa la caché de modelos.")
    except RuntimeError as error:
        problem(str(error))
    except OSError:
        problem("No se puede escribir. Selecciona una carpeta accesible con --output.")

    ffmpeg = engines.find_ffmpeg()
    version = probe([ffmpeg, "-version"], 5) if ffmpeg else None
    if version:
        print(version.splitlines()[0])
    elif options.engine == "faster" and package_version("av"):
        print("FFmpeg integrado en PyAV", package_version("av"))
    else:
        problem(f"Falta FFmpeg o no arranca. Ejecuta {install} y reinicia la terminal.")
    installed = engines.available_engines()
    print("Motores detectados", ", ".join(installed) or "ninguno")
    for package in ("openai-whisper", "torch", "faster-whisper", "ctranslate2", "pyannote.audio"):
        print(f"  {package} · {package_version(package) or 'sin instalar'}")
    if options.engine not in installed:
        problem(f"Falta el motor seleccionado. Ejecuta {install}.")
    for engine in _PROBES:
        cached = engines.cached_models(engine)
        print(f"Modelos locales ({engine}) · {', '.join(cached) or 'ninguno detectado'}")
        if engine != options.engine:
            continue
        if options.model not in cached:
            message = f"Para preparar el modelo usa {launcher} descargar --motor {engine} --modelo {options.model} --con-red."
            if options.offline:
                problem(message)
            else:
                print("  " + message)
        if engine in installed:
            devices = probe([sys.executable, "-I", "-c", _PROBES[engine]])
            if not devices:
                problem(f"No se pudo importar el motor. Prueba {launcher} repair {engine}.")
            else:
                print(f"Dispositivos declarados por {engine} · {' '.join(devices.split())}")
                if options.device != "auto" and options.device not in devices.split():
                    problem(
                        "El dispositivo solicitado no está disponible. Prueba --dispositivo cpu."
                    )
    if options.group_turns:
        from .turns import turns_cached

        if not all(
            package_version(name)
            for name in ("kaldi-native-fbank", "onnxruntime", "huggingface-hub")
        ):
            problem(f"Instala el complemento con {install} --turnos.")
        elif turns_cached():
            print("WeSpeaker verificado en caché.")
        elif options.offline:
            problem("Falta WeSpeaker en caché. Usa descargar --turnos --con-red.")
        else:
            print("WeSpeaker se descargará al transcribir con --turnos.")

    if options.diarize:
        from .diarization import community_cached

        if not package_version("pyannote.audio"):
            problem(f"Instala el complemento con {install} --diarizacion.")
        elif community_cached():
            print("Community-1 verificado en caché.")
        elif options.offline:
            problem(
                "Community-1 no está en caché. Usa descargar --diarizacion --con-red con acceso."
            )
        elif not os.getenv("HF_TOKEN"):
            problem("Para obtener Community-1 acepta sus condiciones y configura HF_TOKEN.")
        else:
            print("Diarización configurada. El acceso a los pesos se comprueba al transcribir.")
    print(f"Diagnóstico terminado · {len(errors)} problema(s)")
    return int(bool(errors))
