#!/bin/bash
# Reuse the existing job library in place, even on a nearly full SD card.
set -euo pipefail
base=$(realpath -e "${1:?missing data directory}")
data="$base/spinprinter"
old="$base/spinpi"

if [[ ! -d "$old" || "$old" -ef "$data" ]]; then
  mkdir -p "$data"
  exit 0
fi

if [[ -L "$data" ]]; then
  echo "Каталог данных принтера уже ссылается на другую папку. Проверь ссылку перед обновлением." >&2
  exit 1
fi

if [[ -d "$data" ]]; then
  # Older SD images put only the first-boot marker in the new directory.
  shopt -s dotglob nullglob
  entries=("$data"/*)
  if (( ${#entries[@]} == 1 )) && [[ -f "$data/installed" && ! -L "$data/installed" && ! -e "$old/installed" ]]; then
    mv -T "$data/installed" "$old/installed"
  elif (( ${#entries[@]} )); then
    echo "Нашлись два каталога с данными принтера. Проверь их перед обновлением." >&2
    exit 1
  fi
  rmdir "$data"
fi
ln -sT "$old" "$data"
