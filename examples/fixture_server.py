#!/usr/bin/env python3
"""Run Turncheck's disposable loopback teaching fixture."""

from pathlib import Path
import sys

# Preserve the standalone checkout example even before package installation.
source = Path(__file__).resolve().parents[1] / "src"
if (source / "turncheck" / "_demo_fixture.py").is_file():
    sys.path.insert(0, str(source))

from turncheck._demo_fixture import main

if __name__ == "__main__":
    main()
