"""Shared ArrayStore interruption fixture for the W05-W08 workflow tests.

The pre-commit fault is raised inside the inherited publication transaction;
the optional post-commit fault comes after the commit and before adoption.
SPDX-License-Identifier: AGPL-3.0-only
"""
from concurrent.futures import CancelledError

from atlas_tectonics.codecs.storage import ArrayStore


class InterruptingStore(ArrayStore):
    """Raise one CancelledError from put: before the commit (fail) or after it (after_commit)."""
    fail = False
    after_commit = False

    def put(self, *args, **kwargs):
        original = kwargs.pop('publication_check', None)

        def publication_check():
            if original is not None:
                original()
            if self.fail:
                self.fail = False
                raise CancelledError('synthetic pre-commit interruption')
        result = super().put(*args, publication_check=publication_check, **kwargs)
        if self.after_commit:
            self.after_commit = False
            raise CancelledError('synthetic post-commit interruption')
        return result
