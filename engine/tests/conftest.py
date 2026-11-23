import os
import tempfile

# tests never touch the user's data dir
os.environ.setdefault("ANVIL_DATA", tempfile.mkdtemp(prefix="anvil-test-"))
