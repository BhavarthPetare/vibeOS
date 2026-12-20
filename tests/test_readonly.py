"""Run: .venv/bin/python -m unittest discover -s tests -v"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from vibeos.tools import readonly  # noqa: E402


class T(unittest.TestCase):
    def test_memory_report_shape(self):
        r = readonly.memory_report(top=3)
        self.assertGreater(r["ram_total_mb"], 0)
        self.assertLessEqual(len(r["top_by_rss"]), 3)
        rss = [x["rss_mb"] for x in r["top_by_rss"]]
        self.assertEqual(rss, sorted(rss, reverse=True))
        self.assertIn("swappiness", r)

    def test_top_is_clamped(self):
        self.assertLessEqual(len(readonly.memory_report(top=9999)["top_by_rss"]), 20)
        self.assertEqual(len(readonly.memory_report(top=0)["top_by_rss"]), 1)

    def test_pressure_parser(self):
        with tempfile.NamedTemporaryFile("w", delete=False) as f:
            f.write("some avg10=1.50 avg60=0.20 avg300=0.00 total=99\n"
                    "full avg10=0.00 avg60=0.00 avg300=0.00 total=5\n")
        try:
            p = readonly._pressure(f.name)
        finally:
            os.unlink(f.name)
        self.assertEqual(p["some"]["avg10"], 1.5)
        self.assertNotIn("total", p["some"])

    def test_pressure_missing_file(self):
        self.assertEqual(readonly._pressure("/nonexistent/psi"), {})


if __name__ == "__main__":
    unittest.main()
