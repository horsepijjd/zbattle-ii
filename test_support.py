"""Locate the built directory executable for the Python test drivers."""
import os
from pathlib import Path


def directory_binary():
    if os.environ.get("ZBATTLE_II_SERVER"):
        return Path(os.environ["ZBATTLE_II_SERVER"])
    name = "zbattle-ii.exe" if os.name == "nt" else "zbattle-ii"
    return Path(__file__).resolve().parent / "target" / "release" / name
