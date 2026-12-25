#!/bin/bash
# Sets up voice support, the claude-pet command and an app-menu entry.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
[ -x "$here/.venv/bin/python" ] || uv venv --python 3.12 "$here/.venv"
uv pip install --python "$here/.venv/bin/python" faster-whisper
echo "Downloading the speech model..."
"$here/.venv/bin/python" "$here/transcribe.py" small.en </dev/null
chmod +x "$here/pet.py"
mkdir -p ~/.local/bin ~/.local/share/applications
ln -sfn "$here/pet.py" ~/.local/bin/claude-pet
cat > ~/.local/share/applications/claude-pet.desktop <<DESKTOP
[Desktop Entry]
Type=Application
Name=Wisp
Comment=A desktop pet you can talk to
Keywords=claude;pet;chat;ai;
Exec="$here/pet.py"
Icon=face-smile
Categories=Utility;
DESKTOP
echo "Done. Start it with: claude-pet"
