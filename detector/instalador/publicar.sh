#!/usr/bin/env bash
# Publica una version para la PC del hotel en la rama detector-estable, que solo tiene el paquete.
# Uso: bash detector/instalador/publicar.sh <carpeta con camaras.json, cocheras.json y barreras.json>
set -euo pipefail
datos="$1"; raiz="$(git rev-parse --show-toplevel)"; rama=detector-estable
[ -z "$(git -C "$raiz" status --porcelain detector)" ] || { echo "Hay cambios del detector sin guardar en git"; exit 1; }
paquete="$(mktemp -d)"; trap 'rm -rf "$paquete"' EXIT
mkdir "$paquete/programa" "$paquete/datos"
cd "$raiz/detector"
cp instalador/*.cmd instalador/*.ps1 instalador/LEEME.txt "$paquete/"
cp -r chezz_detector tests README.md requirements.txt camaras.example.json .env.example "$paquete/programa/"
find "$paquete" -name __pycache__ -prune -exec rm -rf {} +
cp "$datos"/{camaras,cocheras,barreras}.json "$paquete/datos/"
# El usuario y la clave del grabador van como {usuario} y {clave}: nunca escritos.
if grep -q '://' "$paquete/datos/camaras.json" && grep '://' "$paquete/datos/camaras.json" | grep -qv '{usuario}:{clave}@{host}'; then
  echo "camaras.json tiene datos del grabador escritos"; exit 1
fi
git -C "$raiz" fetch -q origin "$rama" 2>/dev/null && padre="-p $(git -C "$raiz" rev-parse FETCH_HEAD)" || padre=""
export GIT_INDEX_FILE="$paquete.index"
git --git-dir="$raiz/.git" --work-tree="$paquete" -c core.autocrlf=false add -Af .
arbol="$(git --git-dir="$raiz/.git" write-tree)"; rm -f "$GIT_INDEX_FILE"; unset GIT_INDEX_FILE
version="$(git -C "$raiz" commit-tree "$arbol" $padre -m "chore(detector): release $(date +%Y-%m-%d)")"
git -C "$raiz" push -q origin "$version:refs/heads/$rama"
echo "Publicada: $version"
