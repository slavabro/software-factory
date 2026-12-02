import sys

from .cli import main
from .config import ConfigError

try:
    sys.exit(main())
except ConfigError as e:  # a broken .factory.toml: say which file and key, never a traceback
    print(f"factory: {e}", file=sys.stderr)
    sys.exit(1)
