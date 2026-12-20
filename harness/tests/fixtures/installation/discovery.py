if __name__ == "__main__":
    import sys
    import unittest
    from pathlib import Path

    sys.path.insert(0, str(Path.cwd()))
    from tests.test_perfeng_discovery import DiscoveryTests

    # DiscoveryTests launches its supplied entry with python -c.
    DiscoveryTests.entry = Path(__file__).with_name("perfeng.py").read_text()
    unittest.main()
