"""Moved to anvil_lang.mechanisms (the study-language split, contract section 52, r69).

This module is an alias: `anvil_engine.mechanisms` and `from .mechanisms import X` resolve to the very same module object
as `anvil_lang.mechanisms`, so private names, monkeypatching and exception identity keep working. Edit the code in
the anvil-lang repo; the engine pins its commit in pyproject.toml / uv.lock.
"""

import sys

from anvil_lang import mechanisms as _module

sys.modules[__name__] = _module
