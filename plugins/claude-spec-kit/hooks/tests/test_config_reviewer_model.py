"""Tests for the `reviewer_model` key resolved by hooks/_config.py."""
import json
import pathlib
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import _config  # noqa: E402


class ReviewerModelTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.proj = pathlib.Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def _write_config(self, cfg):
        path = self.proj / _config.CONFIG_REL
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(cfg), encoding="utf-8")

    def test_defaults_to_auto_without_config(self):
        self.assertEqual(_config.reviewer_model(self.proj), "auto")
        self.assertEqual(_config.review_config(self.proj)["reviewer_model"], "auto")

    def test_reads_valid_value_case_insensitively(self):
        self._write_config({"reviewer_model": "OPUS"})
        self.assertEqual(_config.reviewer_model(self.proj), "opus")

    def test_invalid_value_falls_back_to_auto(self):
        self._write_config({"reviewer_model": "gpt"})
        self.assertEqual(_config.reviewer_model(self.proj), "auto")

    def test_resolve_and_review_config_carry_the_configured_value(self):
        self._write_config({"test_fast": "pytest -q", "reviewer_model": "sonnet"})
        self.assertEqual(_config.resolve(self.proj)["reviewer_model"], "sonnet")
        self.assertEqual(_config.review_config(self.proj)["reviewer_model"], "sonnet")

    def test_detected_stack_without_config_resolves_auto(self):
        (self.proj / "pyproject.toml").write_text("[project]\n", encoding="utf-8")
        self.assertEqual(_config.resolve(self.proj)["reviewer_model"], "auto")
        self.assertEqual(_config.example_config(self.proj)["reviewer_model"], "auto")


if __name__ == "__main__":
    unittest.main()
