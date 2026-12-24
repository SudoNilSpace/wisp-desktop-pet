#!/usr/bin/python3
"""Starts the desktop pet: GTK with layer-shell on Linux, Qt elsewhere."""
import os
import sys

if __name__ == "__main__":
    if sys.platform == "linux" and os.environ.get("WISP_UI") != "qt":
        from wisp.linux import main
    else:
        from wisp.desktop import main
    sys.exit(main(sys.argv))
