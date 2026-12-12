#!/usr/bin/env bash
set -eu
root="$(CDPATH= cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
exec bash "$root/main.command" install "$@"
