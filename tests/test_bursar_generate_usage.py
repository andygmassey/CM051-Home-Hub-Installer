#!/usr/bin/env python3
import io
import json
import sys
import unittest
import types
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parent.parent
CM019 = ROOT / "vendor" / "cm019_preferences"
sys.path.insert(0, str(CM019))
sys.path.insert(0, str(ROOT / "vendor" / "cm041" / "assistant_api"))

services = types.ModuleType("services")
services.__path__ = [str(CM019 / "services")]
enrich = types.ModuleType("services.enrich")
enrich.__path__ = [str(CM019 / "services" / "enrich")]
enrich_src = types.ModuleType("services.enrich.src")
enrich_src.__path__ = [str(CM019 / "services" / "enrich" / "src")]
sys.modules.update({"services": services, "services.enrich": enrich, "services.enrich.src": enrich_src})

import browsing_enrich
from services.enrich.src.derive import cuisine_local_model, stated_model

CM019_WRITER = "services.ingest.src._vendor.ostler_usage_journal.record_usage"
CM041_WRITER = "_vendor.ostler_usage_journal.usage_journal.record_usage"


class Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def payload(response, measured=True):
    doc = {"response": response}
    if measured:
        doc.update(prompt_eval_count=11, eval_count=5)
    return Response(json.dumps(doc).encode())


def check_record(writer, model, prefix):
    writer.assert_called_once()
    kwargs = writer.call_args.kwargs
    assert kwargs["model"] == model
    assert kwargs["input_tokens"] == 11
    assert kwargs["output_tokens"] == 5
    assert kwargs["purpose"] == "enriching"
    assert kwargs["session_id"].startswith(prefix)


class GenerateUsageTests(unittest.TestCase):
    def test_stated_model_records_measured_usage(self):
        opener = Mock()
        opener.open.return_value = payload('{"items":[]}')
        with patch("urllib.request.build_opener", return_value=opener), patch(CM019_WRITER) as writer:
            got = stated_model.OllamaPolarityModel("qwen3.5:4b")("synthetic text", [("food", "coffee")])
        self.assertEqual(got, {"items": []})
        check_record(writer, "qwen3.5:4b", "cm019-stated-")

    def test_cuisine_model_records_measured_usage(self):
        with patch("urllib.request.urlopen", return_value=payload("italian")), patch(CM019_WRITER) as writer:
            got = cuisine_local_model.ollama_generate(model="qwen3.5:4b")("synthetic prompt")
        self.assertEqual(got, "italian")
        check_record(writer, "qwen3.5:4b", "cm019-cuisine-")

    def test_browsing_model_records_measured_usage(self):
        with patch.object(browsing_enrich, "summary_model", return_value="qwen3.5:4b"), \
             patch("urllib.request.urlopen", return_value=payload('{"summary":"synthetic"}')), \
             patch(CM041_WRITER) as writer:
            got = browsing_enrich.ollama_generate("synthetic prompt")
        self.assertEqual(got, '{"summary":"synthetic"}')
        check_record(writer, "qwen3.5:4b", "cm041-browse-")

    def test_unmeasured_response_never_invents_counts(self):
        with patch("urllib.request.urlopen", return_value=payload("italian", measured=False)), patch(CM019_WRITER) as writer:
            cuisine_local_model.ollama_generate(model="qwen3.5:4b")("synthetic prompt")
        kwargs = writer.call_args.kwargs
        self.assertIsNone(kwargs["input_tokens"])
        self.assertIsNone(kwargs["output_tokens"])

    def test_transport_failures_do_not_record_work(self):
        with patch("urllib.request.urlopen", side_effect=OSError("offline")), patch(CM019_WRITER) as writer:
            self.assertIsNone(cuisine_local_model.ollama_generate(model="qwen3.5:4b")("synthetic prompt"))
            writer.assert_not_called()
        opener = Mock()
        opener.open.side_effect = OSError("offline")
        with patch("urllib.request.build_opener", return_value=opener), patch(CM019_WRITER) as writer:
            with self.assertRaises(OSError):
                stated_model.OllamaPolarityModel("qwen3.5:4b")("synthetic text", [("food", "coffee")])
            writer.assert_not_called()

    def test_writer_failure_cannot_break_enrichment(self):
        with patch("urllib.request.urlopen", return_value=payload("italian")), patch(CM019_WRITER, side_effect=OSError("disk full")):
            got = cuisine_local_model.ollama_generate(model="qwen3.5:4b")("synthetic prompt")
        self.assertEqual(got, "italian")


if __name__ == "__main__":
    unittest.main()
