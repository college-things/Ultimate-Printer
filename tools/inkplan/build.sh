#!/bin/sh
# Builds inkplan from main.swift plus Inkwell's own sources, so layout and grid detection are never rewritten here.
# The one source that needs a hook is patched in a temporary copy (hook.py); the Inkwell repository is only read.
set -e
R="${INKWELL_REPO:-$HOME/Projects/handwriter_ai}"
cd "$(dirname "$0")"
T="$(mktemp -d)"
trap 'rm -rf "$T"' EXIT
python3 hook.py "$R/Inkwell/Core/NotebookRenderer.swift" "$T/NotebookRenderer.swift"
swiftc -O -parse-as-library main.swift "$T/NotebookRenderer.swift" \
  "$R/Inkwell/Core/WordBank.swift" "$R/Inkwell/Core/InkCorpus.swift" "$R/Inkwell/Core/InkSynthesizer.swift" \
  "$R/Inkwell/Core/NotebookGallery.swift" "$R/Inkwell/Core/PageReader.swift" \
  "$R/Inkwell/Core/PageScanner.swift" "$R/Inkwell/Core/FontLibrary.swift" "$R/Inkwell/Models/Models.swift" \
  -o inkplan
