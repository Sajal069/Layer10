from __future__ import annotations

import os


def to_absolute_preserve(path: str) -> str:
    """Create absolute paths without normalizing away trailing dots on Windows."""
    if os.path.isabs(path):
        return path
    cwd = os.getcwd()
    sep = "\\" if os.name == "nt" else "/"
    stripped_cwd = cwd[:-1] if cwd.endswith(("/", "\\")) else cwd
    rel = path.replace("/", "\\") if os.name == "nt" else path
    return f"{stripped_cwd}{sep}{rel}"


def to_long_path(path: str) -> str:
    if os.name != "nt":
        return path
    if path.startswith("\\\\?\\"):
        return path
    if path.startswith("\\\\"):
        # UNC path
        return "\\\\?\\UNC\\" + path.lstrip("\\")
    return "\\\\?\\" + path


def ensure_parent_dir(path: str) -> None:
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)

