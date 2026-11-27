"""Run OpenDL test suite inside a Colab VM (expects `opendl` importable + `tests` present)."""
import os
import sys
import unittest


def main() -> int:
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    sys.path.insert(0, here)
    os.chdir(here)
    loader = unittest.TestLoader()
    suite = loader.discover(os.path.join(here, "tests"), top_level_dir=here)
    runner = unittest.TextTestRunner(verbosity=2)
    result = runner.run(suite)
    # summary line for CI scraping
    print(f"\nOPENDL_TEST_RESULT ok={result.wasSuccessful()} run={result.testsRun} "
          f"failures={len(result.failures)} errors={len(result.errors)} skipped={len(result.skipped)}")
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
