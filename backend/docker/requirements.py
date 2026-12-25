"""Print the dependencies of pyproject.toml with the given extras, one per line.

They are installed before the source is copied, so that a change of the code does not download
PyTorch again. Usage: python requirements.py pyproject.toml ml data
"""

import sys
import tomllib
from pathlib import Path

project = tomllib.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))["project"]
extras = project["optional-dependencies"]
print(*project["dependencies"], *(d for extra in sys.argv[2:] for d in extras[extra]), sep="\n")
