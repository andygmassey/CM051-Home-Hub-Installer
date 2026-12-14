"""The release-disabled derived route is explicit and never reads the store."""
from __future__ import annotations

import importlib.util
import os
import pathlib
import sys
import types
import unittest
from unittest.mock import patch

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
SERVER = REPO_ROOT / "assistant_api" / "ical-server.py"
sys.path.append(str(REPO_ROOT / "assistant_api"))
sys.path.append(str(REPO_ROOT))

try:
    import ostler_security  # noqa: F401
except Exception:
    import sqlite3
    pkg = types.ModuleType("ostler_security")
    pkg.__path__ = []
    sys.modules["ostler_security"] = pkg
    db = types.ModuleType("ostler_security.database")
    db.get_db_connection = lambda p, _k, *a, **k: sqlite3.connect(p)
    sys.modules["ostler_security.database"] = db
    po = types.ModuleType("ostler_security.posture")
    po.record_posture = lambda *a, **k: None
    sys.modules["ostler_security.posture"] = po
    dk = types.ModuleType("ostler_security.db_key")
    dk.resolve_db_key = lambda: types.SimpleNamespace(
        key="", source="synthetic-test", reason="no key in the synthetic fixture")
    sys.modules["ostler_security.db_key"] = dk

_spec = importlib.util.spec_from_file_location("ical_derived_disabled", SERVER)
ICAL = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ICAL)


class DerivedDisabled(unittest.TestCase):
    def test_disabled_route_is_explicit_and_does_not_read_the_store(self):
        with patch.dict(os.environ, {"OSTLER_DERIVED_PREFERENCES_ENABLED": "0"}):
            with patch.object(ICAL, "_sparql_select_unscoped",
                              side_effect=AssertionError("store read attempted")):
                out = ICAL.api_preferences_derived()
        self.assertTrue(out["disabled"])
        self.assertFalse(out["degraded"])
        self.assertEqual(out["items"], [])
        self.assertIn("disabled in this release", out["disabled_reason"])
        self.assertNotIn("still_learning", out)

    def test_default_route_still_uses_the_producer(self):
        with patch.dict(os.environ, {"OSTLER_DERIVED_PREFERENCES_ENABLED": ""}):
            with patch.object(ICAL, "_sparql_select_unscoped", return_value=[]) as read:
                out = ICAL.api_preferences_derived()
        self.assertTrue(out["degraded"])
        self.assertNotIn("disabled", out)
        self.assertGreater(read.call_count, 0)


if __name__ == "__main__":
    unittest.main()
