"""Package-relative source identity (R1 fold, FOLD.md §2-§3, §11.4). Every recorded source key is built by relkey
and every file read by key goes through resolve, so no record and no check depends on the folder the package sits
in."""
from pathlib import Path

from atlas_shared.errors import AtlasError

PKG_PARENT = Path(__file__).resolve().parent.parent
_PACKAGE = PKG_PARENT/'atlas_tectonics'


class IdentityError(ValueError, AtlasError):
    pass


def _inside(real):
    return real == _PACKAGE or _PACKAGE in real.parents


def _is_key(value):
    return isinstance(value, str) and value.startswith('atlas_tectonics/') and '\\' not in value and ':' not in value


def resolve(key):
    """The real path of a package-relative key; anything that is not such a key is refused."""
    real = (PKG_PARENT/key).resolve()
    return real


def as_path(value):
    """A key as its authenticated lexical package path; any other value as Path(value).

    Keep the lexical spelling so the ordinary-source reader can refuse linked or
    reparsed ancestors. Path(key) inputs retain the same package-key meaning.
    """
    key = value.as_posix() if isinstance(value, Path) and not value.anchor else value
    if _is_key(key):
        resolve(key)  # Validate canonical key spelling and package containment.
        return PKG_PARENT/key
    return Path(value)


def relkey(path):
    """The POSIX key of a path (or a key) inside the package, relative to the folder that contains the package."""
    real = as_path(path).resolve()
    if not _inside(real):
        raise IdentityError('not inside the atlas_tectonics package: %s' % Path(path).name)
    return real.relative_to(PKG_PARENT).as_posix()
