"""Moved to anvil_lang.expr (the study-language split, contract section 52, r69).

This module is an alias: `anvil_engine.expr` and `from .expr import X` resolve to the very same module object
as `anvil_lang.expr`, so private names, monkeypatching and exception identity keep working. Edit the code in
the anvil-lang repo; the engine pins its commit in pyproject.toml / uv.lock.
"""

import sys

from anvil_lang import expr as _module

sys.modules[__name__] = _module
