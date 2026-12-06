"""ATRM paths, with existing installations kept on their original state store."""

from pathlib import Path


def config_path(base):
    """Prefer ATRM settings; use the old filename only when no new file exists."""
    base = Path(base)
    current, legacy = base / "atrm.toml", base / "anton.toml"
    return legacy if legacy.exists() and not current.exists() else current


def state_dir(base):
    """Never split receipts, taint, memory or credentials into a second state store."""
    base = Path(base)
    current, legacy = base / ".atrm", base / ".anton"
    if current.exists() and legacy.exists():
        raise ValueError("Both .atrm and .anton exist. Stop ATRM and reconcile the state "
                         "directories before continuing; do not discard action receipts or taint.")
    return legacy if legacy.exists() else current
