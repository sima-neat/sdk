#!/usr/bin/env python3
"""Keep platform-only extension checks scoped without weakening full SDK checks."""
import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location("check_extensions", Path(__file__).with_name("check-setup-extensions.py"))
checker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(checker)


class ExtensionPolicyTests(unittest.TestCase):
    def test_only_explicit_platform_only_images_skip_optional_agents(self):
        self.assertFalse(checker.requires_agent_extensions({"platform-only": True}))
        for manifest in ({}, {"platform-only": False}, {"platform-only": "true"}):
            self.assertTrue(checker.requires_agent_extensions(manifest))

    def test_neat_remains_required_for_platform_only(self):
        checker.validate(None, "sima-neat.sima-neat@1.0.0")
        with self.assertRaisesRegex(ValueError, "SiMa Neat extension is missing"):
            checker.validate(None, "openai.chatgpt@1.0.0")

    def test_full_sdk_requires_both_agents_at_exact_versions(self):
        expected = {"extensions": {"openai.chatgpt": "1.0.0", "anthropic.claude-code": "2.0.0"}}
        valid = "sima-neat.sima-neat@1.0.0\nopenai.chatgpt@1.0.0\nanthropic.claude-code@2.0.0"
        checker.validate(expected, valid)
        for listing in (valid.replace("1.0.0", "9.0.0"), valid.split("\nanthropic")[0]):
            with self.assertRaises(ValueError):
                checker.validate(expected, listing)


if __name__ == "__main__":
    unittest.main()
