#!/bin/sh
# Replace the volume's data with that of the PC, mounted at /pc (README.md, "Start with Docker").
# Only while no backend runs: a copy of a database in use can be broken.
set -eu

for name in app vectors; do
    if [ ! -f "/pc/$name.db" ]; then
        echo "Nothing copied: data/$name.db does not exist on this PC." >&2
        exit 1
    fi
    if [ -s "/pc/$name.db-wal" ]; then
        echo "Nothing copied: data/$name.db has unsaved changes. Stop the backend on this PC." >&2
        exit 1
    fi
done

for name in app vectors shop; do
    if [ -f "/pc/$name.db" ]; then
        rm -f "/app/data/$name.db" "/app/data/$name.db-wal" "/app/data/$name.db-shm"
        cp "/pc/$name.db" "/app/data/$name.db"
        echo "copied $name.db"
    fi
done
if [ -d /pc/uploads ]; then
    cp -r /pc/uploads /app/data/
    echo "copied uploads"
fi

# The embedding model, to save the download.
for model in /pc/hf-cache/models--*; do
    if [ -d "$model" ] && [ ! -d "/models/${model##*/}" ]; then
        cp -r "$model" /models/
        echo "copied ${model##*/}"
    fi
done
