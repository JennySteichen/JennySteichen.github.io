import sys
from pathlib import Path

# Make the modules in code/ importable no matter where pytest is run from.
CODE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(CODE_DIR))
