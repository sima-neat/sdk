#!/usr/bin/env python3
"""Exercise smoke-test revision selection against mixed platform package indexes."""
from pathlib import Path
import subprocess
import unittest

SCRIPT = Path(__file__).with_name("run-in-container.sh")
DEFINITIONS = "daily_update_revisions() {" + SCRIPT.read_text().split(
    "daily_update_revisions() {", 1)[1].split("\n}\n", 1)[0] + "\n}\n"


def select(base, original, versions):
    listing = "".join(f"simaai-palette-modalix | {v} | mirror\n" for v in versions)
    result = subprocess.run(
        ["bash", "-c", DEFINITIONS + '\ndaily_update_revisions "$1" "$2"',
         str(SCRIPT), base, original], input=listing, text=True, capture_output=True, check=True)
    return result.stdout.splitlines()


class DailyUpdateSelectionTests(unittest.TestCase):
    def test_mixed_index_selects_only_sdk_platform_and_excludes_active_revision(self):
        for base in ("3.0.0", "3.1.0"):
            with self.subTest(base=base):
                active = base + "~git202612020244.3e3b68e-3120"
                first = base + "~git202612071018.2d0d6c5-3259"
                second = base + "~git202612070221.ea7ae06-3253"
                other_base = "3.1.0" if base == "3.0.0" else "3.0.0"
                versions = [other_base + "~git202611300221.eb05bd7-3056", active,
                            base + "~pre3259", base, first, first, second,
                            base + "~git202612060221.b832d2c-3242"]
                self.assertEqual(select(base, active, versions), [first, second])

    def test_insufficient_matching_versions_are_not_replaced_from_another_platform(self):
        self.assertEqual(select("3.1.0", "3.1.0~git202612020244.3e3b68e-3120",
                                ["3.0.0~git202611300221.eb05bd7-3056"]), [])


if __name__ == "__main__":
    unittest.main()
