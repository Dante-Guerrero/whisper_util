"""Entrada compatible con la CLI de WHISPER_UTIL."""

import sys

if __name__ == "__main__":
    if sys.version_info < (3, 11):
        sys.exit("Usa Python 3.11 o 3.12. Ejecuta main.cmd install o ./main.command install.")

    from whisper_util.cli import main

    raise SystemExit(main())
