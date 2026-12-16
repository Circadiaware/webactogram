"""WebActogram package.

The legacy web actogram stack is imported lazily so the timestamp-only digital actogram modules stay lean and dependency-free when imported or packaged separately.
"""

import importlib

__all__ = [
    "Actography",
    "main",
    "normalize_freq",
    "resolve_freq",
]


def __getattr__(name):
    module = importlib.import_module(".webactogram", __name__)
    try:
        return getattr(module, name)
    except AttributeError as exc:
        raise AttributeError(name) from exc
