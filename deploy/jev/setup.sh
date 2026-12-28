#!/bin/sh
set -eu
cd "$(dirname "$0")"
dest=../../.qtrade/tiny-jev
mkdir -p "$dest"
url=https://huggingface.co/lostargon/Tiny-Jev/resolve/62449fb3272d68fb8c8fe8a33082566643a76d0b
while read -r sha file; do
    target="$dest/$file"
    if [ -f "$target" ] && echo "$sha  $target" | shasum -a 256 -c -; then
        continue
    fi
    curl --fail --location --retry 4 --continue-at - "$url/$file" -o "$target.part"
    echo "$sha  $target.part" | shasum -a 256 -c -
    mv "$target.part" "$target"
done < checksums.txt
case "$(docker info --format '{{.Architecture}}')" in
    aarch64|arm64) arch=aarch64 ;;
    *) echo "This setup targets Docker on Apple Silicon (arm64)." >&2; exit 1 ;;
esac
uv pip install --only-binary :all: --python-version 3.11 \
    --python-platform "$arch-manylinux_2_28" --target "$dest-packages" \
    torch==2.9.1 transformers==5.17.0 fastapi==0.136.1 uvicorn==0.44.0
docker compose up -d --build --wait
