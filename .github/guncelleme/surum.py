"""Tests only: set ai_usage/__init__.py's version (the update test builds 1.4.80 and 1.4.81)."""
import re
import sys
from pathlib import Path

path = Path(__file__).resolve().parents[2] / 'ai_usage/__init__.py'
text = path.read_text(encoding='utf-8')
path.write_text(re.sub(r"^__version__ = '[^']*'", f"__version__ = '{sys.argv[1]}'", text, count=1, flags=re.M), encoding='utf-8')
print(re.search(r"^__version__ = .*$", path.read_text(encoding='utf-8'), re.M).group(0))
