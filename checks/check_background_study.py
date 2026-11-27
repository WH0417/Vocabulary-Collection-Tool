"""Verify source persistence, cloud provider contracts, and credential protection."""

from __future__ import annotations

import argparse
from contextlib import closing
from dataclasses import replace
import hashlib
import io
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import providers
from study import StudyStore, TranslationError, make_cloze


class SourceChecks(unittest.TestCase):
    def test_delete_persists_and_undo_restores_source_and_review(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "study.sqlite3"
            with closing(StudyStore(path)) as store:
                original = store.save_external(
                    "evidence", "证据", "考研", source_app="Reader", source_path=r"C:\Reading\sample.pdf",
                    page=3, range_id="range-a", provider="youdao",
                )
                untouched = store.save(
                    "legacy", "legacy.docx", "legacy", 0, 0, 4, "book", "A book.", "A ____.", "四级", "书",
                )
                reviewed = store.review(original.id, remembered=True)
                source = store.get_source(original.id)
                deleted = store.delete_cards([original.id, original.id, 999])
                self.assertEqual([(item.card, item.source) for item in deleted], [(reviewed, source)])
                self.assertIsNone(store.get_source(original.id))
                self.assertEqual(store.cards(), [untouched])

            with closing(StudyStore(path)) as store:
                self.assertEqual(store.cards(), [untouched])
                with self.assertRaises(KeyError):
                    store.get_card(original.id)
                self.assertEqual(store.restore_cards(deleted), (original.id,))
                self.assertEqual(store.get_card(original.id), reviewed)
                self.assertEqual(store.get_source(original.id), source)
                self.assertNotIn(original.id, {card.id for card in store.cards(due_only=True)})

    def test_undo_preserves_new_card_on_location_and_id_collisions(self):
        with closing(StudyStore(":memory:")) as store:
            first = store.save_external("evidence", "证据", source_app="Reader", range_id="one", provider="youdao")
            first_source = store.get_source(first.id)
            second = store.save_external("information", "情报", source_app="Reader", range_id="two")
            deleted = store.delete_cards([first.id, second.id])
            newer = store.save_external("information", "信息", source_app="Reader", range_id="two", provider="azure")
            self.assertEqual(newer.id, first.id)
            newer_source = store.get_source(newer.id)

            restored, = store.restore_cards(deleted)
            self.assertNotEqual(restored, first.id)
            self.assertEqual(store.get_card(restored), replace(first, id=restored))
            self.assertEqual(store.get_source(restored), replace(first_source, card_id=restored))
            self.assertEqual(store.get_card(newer.id), newer)
            self.assertEqual(store.get_source(newer.id), newer_source)
            self.assertEqual(store.restore_cards(deleted), ())

    def test_delete_and_undo_large_batch(self):
        with closing(StudyStore(":memory:")) as store:
            cards = [store.save_external("test", range_id=str(index)) for index in range(1202)]
            store._connection.setlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER, 64)
            deleted = store.delete_cards(card.id for card in cards[1:])
            self.assertEqual(len(deleted), 1201)
            self.assertEqual(store.cards(), cards[:1])
            self.assertEqual(store._connection.execute("SELECT COUNT(*) FROM card_sources").fetchone()[0], 1)
            self.assertEqual(set(store.restore_cards(deleted)), {card.id for card in cards[1:]})
            self.assertEqual(store.cards(), list(reversed(cards)))

    def test_delete_and_undo_rollback_on_failure(self):
        with closing(StudyStore(":memory:")) as store:
            first = store.save_external("evidence", source_app="First")
            second = store.save_external("example", source_app="Second")
            store._connection.executescript(
                """
                CREATE TRIGGER deny_delete BEFORE DELETE ON cards WHEN OLD.term = 'example'
                BEGIN SELECT RAISE(ABORT, 'test delete failure'); END;
                """
            )
            with self.assertRaises(sqlite3.IntegrityError):
                store.delete_cards([first.id, second.id])
            self.assertEqual(store.cards(), [second, first])
            self.assertEqual(store.get_source(first.id).source_app, "First")
            store._connection.execute("DROP TRIGGER deny_delete")

            deleted = store.delete_cards([first.id, second.id])
            store._connection.executescript(
                """
                CREATE TRIGGER deny_restore BEFORE INSERT ON card_sources WHEN NEW.source_app = 'First'
                BEGIN SELECT RAISE(ABORT, 'test undo failure'); END;
                """
            )
            with self.assertRaises(sqlite3.IntegrityError):
                store.restore_cards(deleted)
            self.assertEqual(store.cards(), [])
            self.assertIsNone(store.get_source(second.id))

    def test_migrate_existing_cards_and_persist_external_sources(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "study.sqlite3"
            store = StudyStore(path)
            original = store.save("original", "sample.docx", "sample", 0, 0, 8, "evidence",
                                  "Evidence is helpful.", "▁▁▁▁ is helpful.", "四级", "证据")
            store.review(original.id, remembered=True)
            store.close()
            with closing(sqlite3.connect(path)) as old_store:
                old_store.execute("DROP TABLE card_sources")

            store = StudyStore(path)
            original = store.get_card(original.id)
            self.assertEqual(original.meaning, "证据")
            self.assertEqual(original.streak, 1)
            self.assertIsNone(store.get_source(original.id))

            card = store.save_external(
                "carefully consider", exam="考研", context="Consider the options carefully.",
                source_app="Example.exe", window_title="Reading material", source_path=r"C:\Reading\sample.pdf",
                source_url="https://example.com/material", page=3, range_id="range-a",
            )
            same = store.save_external(
                "Carefully consider", "仔细考虑", exam="四级", context="Consider the options carefully.",
                source_app="Example.exe", window_title="Changed title", source_path=r"c:\reading\sample.PDF",
                page="3", range_id="range-a", provider="youdao",
            )
            other = store.save_external(
                "carefully consider", context="Consider the options carefully.",
                source_path=r"C:\Reading\sample.pdf", page=3, range_id="range-b", exam="高考",
            )
            self.assertEqual(card.id, same.id)
            self.assertNotEqual(card.id, other.id)
            self.assertEqual(same.meaning, "仔细考虑")
            self.assertEqual(len(store.cards(exam="考研")), 1)
            store.close()

            store = StudyStore(path)
            try:
                source = store.get_source(card.id)
                self.assertEqual((source.source_app, source.window_title, source.page, source.range_id),
                                 ("Example.exe", "Reading material", "3", "range-a"))
                self.assertEqual(source.source_url, "https://example.com/material")
                self.assertEqual(source.provider, "youdao")
                self.assertIn(card.id, {record.id for record in store.cards(due_only=True)})
            finally:
                store.close()

    def test_atomic_source_save_and_manual_meaning(self):
        store = StudyStore(":memory:")
        self.addCleanup(store.close)
        store._connection.executescript(
            """
            CREATE TRIGGER deny_source BEFORE INSERT ON card_sources
            WHEN NEW.source_app = 'Rejected'
            BEGIN
                SELECT RAISE(ABORT, 'test source failure');
            END;
            """
        )
        with self.assertRaises(sqlite3.IntegrityError):
            store.save_external("resource", source_app="Rejected")
        self.assertEqual(store.cards(), [])

        card = store.save_external("resource", source_app="Document reader")
        updated = store.update_external_meaning(card.id, "资源", "azure")
        self.assertEqual(updated.meaning, "资源")
        self.assertEqual(store.get_source(card.id).provider, "azure")
        store.update_meaning(card.id, "")
        updated = store.update_external_meaning(card.id, "资源", "youdao")
        self.assertEqual(updated.meaning, "")
        self.assertEqual(store.get_source(card.id).provider, "manual")

    def test_distinct_context_offsets_and_window_sources(self):
        store = StudyStore(":memory:")
        self.addCleanup(store.close)
        context = "Evidence needs evidence."
        card = store.save_external("evidence", context=context, cloze=make_cloze(context, "evidence", 0),
                                   source_app="Application", window_title="Primary")
        other_occurrence = store.save_external(
            "evidence", context=context, cloze=make_cloze(context, "evidence", 15),
            source_app="Application", window_title="Primary",
        )
        other_window = store.save_external(
            "evidence", context=context, cloze=make_cloze(context, "evidence", 0),
            source_app="Application", window_title="Secondary",
        )
        self.assertEqual(len({card.id, other_occurrence.id, other_window.id}), 3)

    def test_explicit_retry_after_manual_clear_preserves_later_edits(self):
        store = StudyStore(":memory:")
        self.addCleanup(store.close)
        card = store.save_external("resource", source_app="Document reader")
        store.update_meaning(card.id, "")
        store.allow_translation_retry(card.id)
        self.assertEqual(store.get_source(card.id).provider, "")
        self.assertEqual(store.update_external_meaning(card.id, "资源", "youdao").meaning, "资源")

        store.update_meaning(card.id, "")
        store.allow_translation_retry(card.id)
        store.update_meaning(card.id, "材料")
        store.allow_translation_retry(card.id)
        self.assertEqual(store.update_external_meaning(card.id, "资源", "azure").meaning, "材料")
        self.assertEqual(store.get_source(card.id).provider, "manual")

        store.update_meaning(card.id, "")
        store.allow_translation_retry(card.id)
        store.update_meaning(card.id, "")
        self.assertEqual(store.update_external_meaning(card.id, "资源", "azure").meaning, "")
        self.assertEqual(store.get_source(card.id).provider, "manual")


class ProviderChecks(unittest.TestCase):
    @patch("providers.time.time", return_value=1000000000)
    @patch("providers.uuid4", return_value="test-salt")
    @patch("providers.build_opener")
    def test_youdao_signed_form_and_no_fallback_after_success(self, build_opener, _uuid4, _time):
        opener = build_opener.return_value
        opener.open.return_value = io.BytesIO(json.dumps({"errorCode": "0", "translation": ["做笔记。"]}).encode())
        local = Mock()
        config = providers.TranslationSettings("demo-app", "demo-secret", "demo-azure")
        text = "Take notes about our reading."
        result = providers.translate_external(text, config, local)
        self.assertEqual((result.text, result.provider), ("做笔记。", "youdao"))
        local.ensure.assert_not_called()

        request = opener.open.call_args.args[0]
        self.assertEqual(request.full_url, "https://openapi.youdao.com/api")
        self.assertLessEqual(opener.open.call_args.kwargs["timeout"], 5)
        self.assertEqual(request.get_method(), "POST")
        params = parse_qs(request.data.decode("ascii"))
        self.assertEqual(params["q"], [text])
        self.assertEqual((params["from"], params["to"], params["signType"]), (["en"], ["zh-CHS"], ["v3"]))
        signature_input = f"demo-app{text[:10]}{len(text)}{text[-10:]}test-salt1000000000demo-secret"
        self.assertEqual(params["sign"], [hashlib.sha256(signature_input.encode()).hexdigest()])
        self.assertNotIn("demo-secret", request.data.decode())
        self.assertNotIn("demo-secret", repr(config))

    @patch("providers.build_opener")
    def test_youdao_failure_uses_azure_with_expected_headers(self, build_opener):
        seen = []

        def reply(request, *, timeout):
            seen.append(request)
            self.assertLessEqual(timeout, 5)
            if request.full_url == "https://openapi.youdao.com/api":
                return io.BytesIO(b'{"errorCode":"411"}')
            return io.BytesIO(json.dumps([{"translations": [{"to": "zh-Hans", "text": "留意变化。"}]}]).encode())

        build_opener.return_value.open.side_effect = reply
        config = providers.TranslationSettings("youdao", "demo", "azure", "eastasia")
        local = Mock()
        text = "Look out for changes."
        result = providers.translate_external(text, config, local)
        self.assertEqual((result.text, result.provider), ("留意变化。", "azure"))
        self.assertEqual(len(seen), 2)
        self.assertIn("api-version=3.0&from=en&to=zh-Hans", seen[1].full_url)
        self.assertEqual(seen[1].get_header("Ocp-apim-subscription-key"), "azure")
        self.assertEqual(seen[1].get_header("Ocp-apim-subscription-region"), "eastasia")
        self.assertEqual(json.loads(seen[1].data), [{"Text": text}])
        local.ensure.assert_not_called()

    @patch("providers.translate", return_value="依据证据。")
    @patch("providers.build_opener")
    def test_no_cloud_credentials_and_ollama_used_only_if_allowed(self, build_opener, translate):
        local = Mock()
        local.ensure.return_value = "demo:latest"
        config = providers.TranslationSettings(ollama_model="demo")
        result = providers.translate_external("Follow the evidence.", config, local)
        self.assertEqual((result.text, result.provider), ("依据证据。", "ollama"))
        local.ensure.assert_called_once_with("demo")
        translate.assert_called_once_with("Follow the evidence.", model="demo:latest")
        build_opener.assert_not_called()

        local.reset_mock()
        with self.assertRaisesRegex(TranslationError, "请在设置"):
            providers.translate_external("Follow the evidence.", providers.TranslationSettings(allow_ollama=False), local)
        local.ensure.assert_not_called()

    @patch("providers.build_opener")
    def test_cloud_timeout_and_bad_results_fall_back(self, build_opener):
        build_opener.return_value.open.side_effect = [
            TimeoutError, io.BytesIO(json.dumps([{"translations": [{"to": "zh-Hans", "text": "English"}]}]).encode())
        ]
        config = providers.TranslationSettings("app-key", "secret", "azure-key", allow_ollama=False)
        with self.assertRaisesRegex(TranslationError, "有道智云连接超时.*未返回中文译文"):
            providers.translate_external("English", config, None)
        self.assertEqual(build_opener.return_value.open.call_count, 2)

    def test_secret_storage_interface_does_not_accept_plaintext(self):
        self.assertEqual(providers.protect_secret(""), "")
        self.assertEqual(providers.unprotect_secret(""), "")
        with self.assertRaises(providers.SecretError):
            providers.unprotect_secret("test-only-placeholder")
        with self.assertRaises(providers.SecretError):
            providers.unprotect_secret("dpapi:v1:???")

    @unittest.skipUnless(sys.platform == "win32" and "--dpapi" in sys.argv, "run explicitly outside restricted sandbox")
    def test_real_windows_dpapi_and_persistence(self):
        value = "placeholder-译"
        encoded = providers.protect_secret(value)
        self.assertNotIn(value, encoded)
        store = StudyStore(":memory:")
        self.addCleanup(store.close)
        store.set_setting("test_credential", encoded)
        self.assertEqual(providers.unprotect_secret(store.get_setting("test_credential")), value)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--dpapi", action="store_true")
    parser.parse_args()
    unittest.main(argv=[sys.argv[0]], verbosity=2)
