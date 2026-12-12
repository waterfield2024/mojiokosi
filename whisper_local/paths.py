"""One installation root for app modules, worker processes and setup."""
from pathlib import Path

# The package moves as a unit. UserData and downloaded models live beside it.
ROOT = Path(__file__).resolve().parents[1]
