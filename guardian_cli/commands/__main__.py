"""Allow running command scripts as modules."""

import sys

if __name__ == "__main__":
    print("This module should be run as: python -m guardian_cli.commands.run_unit_tests")
    sys.exit(1)
