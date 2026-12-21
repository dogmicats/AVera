"""Fixed entry point in the immutable installation image."""
from pathlib import Path
import sys

if __name__ == "__main__":
    if not sys.flags.isolated or not sys.dont_write_bytecode:
        sys.exit(2)
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from deploy.upgrade.container import main
    sys.exit(main())
