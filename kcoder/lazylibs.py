"""The Anthropic and OpenAI client libraries, imported on first real use.

Importing the two takes over half a second, and kcoderd and every `kcoder` command paid it at start
even when all the work goes through Claude Code. Modules write `from .lazylibs import anthropic, openai`
and use the names as before.

An `except anthropic.SomeError:` clause is evaluated whenever any exception passes it. While the library
has not been imported nobody can have raised one of its errors, so such a name then resolves to a class
that matches nothing instead of pulling the library in.
"""
from __future__ import annotations

import importlib
import sys


class _Never(Exception):
    """Stands in for a library's error class while the library is not loaded. Never raised."""


class _Lazy:
    def __init__(self, name: str):
        self.__dict__["_name"] = name

    def __getattr__(self, attr: str):
        name = self.__dict__["_name"]
        mod = sys.modules.get(name)
        if mod is None:
            if attr.endswith("Error"):
                return _Never
            mod = importlib.import_module(name)
        return getattr(mod, attr)


anthropic = _Lazy("anthropic")
openai = _Lazy("openai")
