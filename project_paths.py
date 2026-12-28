"""Resolve the data directory independently of the caller's working directory."""
from pathlib import Path

PROJECT = Path(__file__).resolve().parent
DATA = PROJECT.parent / "output" / "wechat"
WEB = PROJECT / "viewer"
