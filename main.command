#!/usr/bin/env bash
set -eu

root="$(CDPATH= cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
# Finder no siempre hereda las rutas de Homebrew ni de python.org.
export PATH="${PATH}:/opt/homebrew/bin:/usr/local/bin"
venv="$root/.venv/bin/python"
bootstrap="$root/scripts/bootstrap.py"

compatible() {
    [[ -x "$1" ]] && "$1" -I -c '
import sys
sys.exit(not ((3, 11) <= sys.version_info[:2] <= (3, 12) and sys.maxsize > 2**32))
' >/dev/null 2>&1
}

if [[ "${1:-}" != repair ]] && compatible "$venv"; then
    exec "$venv" -I -X utf8 "$bootstrap" "$@"
fi

# Para reparar, el intérprete debe vivir fuera del directorio que se respalda.
while IFS= read -r candidate <&3; do
    [[ "$candidate" == /* && "$candidate" != /usr/bin/python3 && "$candidate" != "$root/.venv/"* ]] || continue
    if compatible "$candidate"; then
        exec "$candidate" -I -X utf8 "$bootstrap" "$@" 3<&-
    fi
done 3< <(type -a -p python3.12 python3.11 python3 2>/dev/null || true)

case "${1:-}" in
    install|repair) ;;
    "")
        if [[ -t 0 && -t 1 ]]; then
            read -r -p "Falta Python. ¿Instalar Python 3.12 con Homebrew? [S/n] " answer
            [[ -z "$answer" || "$answer" == [sS]* ]] || exit 0
        else
            echo "Falta Python 3.11/3.12. Ejecuta ./main.command install." >&2
            exit 1
        fi
        ;;
    *)
        echo "Falta Python 3.11/3.12. Ejecuta ./main.command install." >&2
        exit 1
        ;;
esac
if [[ "$(uname -s)" != Darwin ]] || ! command -v brew >/dev/null; then
    echo "Instala Python 3.12 desde https://www.python.org/downloads/macos/ o Homebrew desde https://brew.sh/." >&2
    exit 1
fi
brew install python@3.12
exec "$(brew --prefix python@3.12)/bin/python3.12" -I -X utf8 "$bootstrap" "$@"
