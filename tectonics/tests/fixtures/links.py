"""Links for tests of the path guards.

SPDX-License-Identifier: AGPL-3.0-only
"""
from pathlib import Path


def make_link(link, target):
    """A symbolic link, or a junction where a Windows account has no privilege to create one.

    A junction can only lead to a folder, so a file's link then leads to the folder that holds it. The guards
    refuse both by the reparse flag on the link itself.
    """
    link, target = Path(link), Path(target)
    try:
        link.symlink_to(target, target_is_directory=target.is_dir())
    except OSError as error:
        if getattr(error, 'winerror', None) != 1314:
            raise
        import _winapi
        _winapi.CreateJunction(str(target if target.is_dir() else target.parent), str(link))
