"""Run the PeopleDesk test-suite with concise failure output.

Usage:
    python -m tests.run            # from the project root
    python tests/run.py
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

MAX_LINE = 500


class ConciseResult(unittest.TextTestResult):
    """Keep assertion failures readable by trimming huge HTML diffs."""

    def _exc_info_to_string(self, err, test):
        text = super()._exc_info_to_string(err, test)
        lines = []
        for line in text.splitlines():
            if len(line) > MAX_LINE:
                line = f"{line[:MAX_LINE]} … [truncated, {len(line)} chars total]"
            lines.append(line)
        return "\n".join(lines)


def main() -> int:
    loader = unittest.defaultTestLoader
    names = sys.argv[1:]
    if names:
        # Allow short module names such as "test_auth" or dotted test names.
        suite = unittest.TestSuite(
            loader.loadTestsFromName(name if "." in name else f"tests.{name}")
            for name in names
        )
    else:
        suite = loader.discover(
            start_dir=str(Path(__file__).resolve().parent),
            top_level_dir=str(ROOT),
            pattern="test_*.py",
        )
    runner = unittest.TextTestRunner(verbosity=2, resultclass=ConciseResult)
    result = runner.run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main())
