"""The configuration folder of the user, where the package keeps its files.

The folder is the one that spec/README.md#configuration-folder gives for
the platform, which the MATLAB toolbox computes the same way, so that the
two tools read one registry of virtual buckets.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping
from pathlib import Path, PurePosixPath, PureWindowsPath

APP_FOLDER = "ebrains-bucket-sync"
"""Name of the configuration folder on every platform."""

CONFIG_DIR_VARIABLE = "EBRAINS_BUCKET_SYNC_CONFIG_DIR"
"""Environment variable that names the configuration folder instead."""


def config_dir(
    *,
    platform: str = sys.platform,
    environ: Mapping[str, str] | None = None,
    home: Path | None = None,
) -> Path:
    """The configuration folder, which need not exist yet.

    Raises ValueError when the environment variable holds a relative path,
    which on Windows includes a path without a drive, such as "\\config".

    Args:
        platform: sys.platform of the machine, for tests.
        environ: The environment, os.environ by default.
        home: The home folder of the user, Path.home() by default.
    """
    if environ is None:
        environ = os.environ
    override = environ.get(CONFIG_DIR_VARIABLE, "")
    if override:
        # A relative folder would be a different one in each process. On
        # Windows that includes a path without a drive, which each process
        # reads against its current drive.
        if platform == "win32":
            is_absolute = PureWindowsPath(override).is_absolute()
            advice = (
                " On Windows an absolute path starts with a drive or a network share, "
                "as in C:\\Users\\me\\config."
            )
        else:
            is_absolute = PurePosixPath(override).is_absolute()
            advice = ""
        if not is_absolute:
            raise ValueError(
                f"{CONFIG_DIR_VARIABLE} must be an absolute path, not {override!r}.{advice}"
            )
        return Path(override)
    if home is None:
        home = Path.home()
    if platform == "darwin":
        return home / "Library" / "Application Support" / APP_FOLDER
    if platform == "win32":
        local = environ.get("LOCALAPPDATA", "")
        base = Path(local) if local else home / "AppData" / "Local"
        return base / APP_FOLDER
    xdg = environ.get("XDG_CONFIG_HOME", "")
    base = Path(xdg) if xdg else home / ".config"
    return base / APP_FOLDER
