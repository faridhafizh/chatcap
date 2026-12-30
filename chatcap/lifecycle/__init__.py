"""Install lifecycle commands for Chatcap.

This subpackage backs the user-facing maintenance commands:

* ``chatcap --version`` / ``chatcap version``
* ``chatcap update``
* ``chatcap uninstall``
* ``chatcap doctor``
* ``chatcap extension``

It is intentionally dependency-light (stdlib only at import time; Rich is
imported lazily inside the doctor renderer) so that ``--version`` and the
receipt bookkeeping keep working even if a runtime dependency is broken.
"""

from .commands import (
    doctor_main,
    extension_main,
    uninstall_main,
    update_main,
    version_main,
)

__all__ = [
    "doctor_main",
    "extension_main",
    "uninstall_main",
    "update_main",
    "version_main",
]
