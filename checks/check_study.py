"""Check the vocabulary and translation path without sending document text."""

from __future__ import annotations

import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import study


class StudyChecks(unittest.TestCase):
    def test_distinct_occurrences_and_persisted_review_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "study.sqlite3"
            store = study.StudyStore(path)
            context = "Evidence needs evidence."
            self.assertEqual(study.make_cloze(context, "evidence", 15), "Evidence needs ▁▁▁▁.")
            values = {"doc_key": "abc", "path": "learning.pdf", "title": "learning.pdf",
                      "unit": 0, "term": "evidence", "context": context,
                      "cloze": "▁▁▁▁ needs evidence.", "exam": "高考", "tags": ("四级", "六级")}
            first = store.save(**values, start=0, end=8)
            self.assertEqual(store.save(**values, start=0, end=8).id, first.id)
            second = store.save(**values, start=15, end=23)
            self.assertNotEqual(second.id, first.id)
            version = store.save(**(values | {"doc_key": "changed"}), start=0, end=8)
            self.assertNotEqual(version.id, first.id)
            store.update_meaning(first.id, " 证据 ")
            recent = store.review(first.id, remembered=True)
            self.assertEqual((recent.review_count, recent.streak), (1, 1))
            self.assertEqual({row.id for row in store.cards("abc", due_only=True)}, {second.id})
            store.set_setting("gesture", "右键双击")
            store.close()

            store = study.StudyStore(path)
            try:
                self.assertEqual(store.get_setting("gesture"), "右键双击")
                self.assertEqual(store.cards("abc", "考研"), [])
                self.assertEqual(len(store.cards("abc", "六级")), 2)
                record = store.cards("abc", "高考")[-1]
                self.assertEqual((record.meaning, record.review_count), ("证据", 1))
                self.assertEqual(store.review(first.id, remembered=False).streak, 0)
            finally:
                store.close()

    def test_lexicon_normalization_and_inherited_reference_tags(self):
        lexicon = study.Lexicon()
        try:
            evidence = lexicon.lookup("  Evidence! ")
            self.assertIn("证据", evidence.meaning)
            self.assertEqual(evidence.tags, study.EXAMS)
            maintained = lexicon.lookup("maintained")
            self.assertEqual(maintained.lemma, "maintain")
            self.assertIn("四级", maintained.tags)
            self.assertIn("可持续", lexicon.lookup("sustainable").meaning)
            self.assertIsNone(lexicon.lookup("nxzqphraseomitted"))
        finally:
            lexicon.close()

    @patch("study.build_opener")
    def test_translation_uses_the_local_ollama_contract(self, build_opener):
        body = {"message": {"content": " 维护 "}, "done": True, "done_reason": "stop"}
        opener = build_opener.return_value
        opener.open.return_value = io.BytesIO(json.dumps(body).encode())
        result = study.translate("Students maintain the garden.", url="http://localhost:9999", focus="maintain")
        self.assertEqual(result, "维护")
        request = opener.open.call_args.args[0]
        self.assertEqual(request.full_url, "http://127.0.0.1:9999/api/chat")
        payload = json.loads(request.data)
        self.assertEqual(payload["model"], study.DEFAULT_MODEL)
        self.assertEqual(json.loads(payload["messages"][1]["content"]),
                         {"source": "Students maintain the garden.", "term": "maintain"})
        self.assertFalse(payload["stream"])
        self.assertFalse(payload["think"])

    @patch("study.build_opener")
    def test_truncated_output_and_missing_model_are_visible(self, build_opener):
        opener = build_opener.return_value
        body = {"message": {"content": "译文"}, "done": True, "done_reason": "length"}
        opener.open.return_value = io.BytesIO(json.dumps(body).encode())
        with self.assertRaisesRegex(study.TranslationError, "未译完"):
            study.translate("Students maintain the garden.")
        opener.open.side_effect = HTTPError("http://127.0.0.1", 404, "missing", {}, MagicMock())
        with self.assertRaisesRegex(study.TranslationError, "找不到模型"):
            study.translate("Students maintain the garden.")

    @patch("study.build_opener")
    def test_remote_cloud_or_overlong_requests_are_not_sent(self, build_opener):
        with self.assertRaises(study.TranslationError):
            study.translate("Local note.", url="https://example.com")
        with self.assertRaises(study.TranslationError):
            study.translate("Local note.", model="qwen3.5:397b-cloud")
        with self.assertRaises(study.TranslationError):
            study.translate("a" * (study.MAX_TRANSLATION_CHARS + 1))
        build_opener.assert_not_called()


if __name__ == "__main__":
    unittest.main(verbosity=2)
