"""Perception package bootstrap."""
import os
from pathlib import Path

# Ultralytics otherwise creates its settings under %APPDATA%, which can be
# locked down on CI and edge hosts.  It is imported by several perception
# modules, so configure it once before any submodule imports YOLO.
os.environ.setdefault("YOLO_CONFIG_DIR", str(Path(__file__).resolve().parents[2]))
