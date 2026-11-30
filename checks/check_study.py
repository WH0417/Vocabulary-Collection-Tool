"""Check the vocabulary and translation path without sending document text."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import io
import json
from pathlib import Path
import sqlite3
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
            repeated = store.save(**values, start=0, end=8)
            self.assertEqual((first.capture_count, repeated.id, repeated.capture_count), (1, first.id, 2))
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
                self.assertEqual((record.meaning, record.review_count, record.capture_count), ("证据", 1, 2))
                self.assertEqual(store.review(first.id, remembered=False).streak, 0)
            finally:
                store.close()

    def test_capture_counts_preserve_old_database_and_increment_concurrently(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "study.db"
            args = ("abc", "learning.pdf", "learning", 0, 0, 8, "evidence", "Evidence.", "____.", "高考")
            with closing(study.StudyStore(path)) as store:
                original = store.save(*args)
            with closing(sqlite3.connect(path)) as old_store:
                old_store.execute("DROP TABLE card_capture_counts")
                old_store.commit()
                old_columns = [row[1] for row in old_store.execute("PRAGMA table_info(cards)")]

            with closing(study.StudyStore(path)) as store:
                self.assertEqual(store.get_card(original.id).capture_count, 1)

            def capture_repeatedly(_):
                with closing(study.StudyStore(path)) as store:
                    return [store.save(*args).id for _ in range(12)]

            with ThreadPoolExecutor(max_workers=3) as executor:
                self.assertEqual(list(executor.map(capture_repeatedly, range(3))), [[original.id] * 12] * 3)
            with closing(study.StudyStore(path)) as store:
                self.assertEqual(store.get_card(original.id).capture_count, 37)
                self.assertEqual(len(store.cards()), 1)
            with closing(sqlite3.connect(path)) as old_store:
                self.assertEqual([row[1] for row in old_store.execute("PRAGMA table_info(cards)")], old_columns)
                self.assertEqual(old_store.execute("SELECT count(*) FROM cards").fetchone()[0], 1)

    def test_grouping_uses_surface_form_and_first_nonblank_meaning(self):
        with closing(study.StudyStore(":memory:")) as store:
            evidence = store.save("abc", "file.pdf", "file", 0, 0, 8, "Evidence", "Evidence.", "____.", "四级", " ")
            proof = store.save("abc", "file.pdf", "file", 0, 10, 18, " evidence! ", "Evidence!", "____!", "考研", "证据")
            proof = store.save("abc", "file.pdf", "file", 0, 10, 18, " evidence! ", "Evidence!", "____!", "考研")
            past = store.save_external("Maintained", "维持过", lemma="maintain", range_id="different")
            present = store.save_external("Maintain", "维持", lemma="maintain", range_id="next")
            punctuation = store.save_external("???", range_id="legacy")
            other_punctuation = store.save_external("!", range_id="legacy")
            groups = study.group_cards(iter([evidence, past, proof, present, punctuation, other_punctuation]))
            self.assertEqual([group.card for group in groups], [evidence, past, present, punctuation, other_punctuation])
            self.assertEqual(groups[0].cards, (evidence, proof))
            self.assertEqual((groups[0].capture_count, groups[0].meaning), (3, "证据"))
            self.assertEqual((groups[1].capture_count, groups[1].meaning), (1, "维持过"))
            self.assertEqual(groups[3].meaning, "")

    def test_capture_counts_round_trip_in_learning_snapshot_and_undo(self):
        with closing(study.StudyStore(":memory:")) as store, closing(study.StudyStore(":memory:")) as portable:
            args = ("abc", "file.pdf", "file", 0, 0, 8, "evidence", "Evidence.", "____.", "四级", "证据")
            store.save(*args)
            counted = store.save(*args)
            external = store.save_external("Evidence", "证据", source_app="Reader")
            self.assertEqual(store.save_external("Evidence", "新义", source_app="Reader"), external)
            self.assertEqual(external.capture_count, 1)

            snapshots, _ = store.learning_snapshot()
            portable.restore_cards(snapshots)
            self.assertEqual(portable.cards(), [external, counted])
            self.assertEqual(portable.get_source(external.id), store.get_source(external.id))
            latest = portable.save(*args)
            self.assertEqual(portable.restore_cards(snapshots), ())
            self.assertEqual(portable.get_card(counted.id), latest)

            deleted = store.delete_cards([counted.id])
            self.assertEqual(deleted[0].card.capture_count, 2)
            self.assertEqual(store._connection.execute("SELECT count(*) FROM card_capture_counts").fetchone()[0], 0)
            self.assertEqual(store.restore_cards(deleted), (counted.id,))
            self.assertEqual(store.get_card(counted.id), counted)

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
