"""Regression checks for public card exports and independent learning copies."""

from contextlib import closing
import csv
from dataclasses import replace
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from portable import DATABASE_NAME, PORTABLE_DATA_NAME, create_portable_copy, export_cards
from study import StudyStore


class PortableChecks(unittest.TestCase):
    def setUp(self):
        workspace = TemporaryDirectory(prefix="english-pick-portable-test-")
        self.addCleanup(workspace.cleanup)
        self.directory = Path(workspace.name)
        self.database = self.directory / "source" / DATABASE_NAME
        self.store = StudyStore(self.database)
        self.addCleanup(self.store.close)

    def local_card(self):
        return self.store.save(
            "pdf-key", r"C:\Users\private-folder\备考, 笔记.pdf", "New notes", 2, 1, 12,
            "  ＝SUM(2,3)", 'He said, "Study".\n继续阅读。', "He said, ____.", "四级",
            meaning="中文释义, 多义词", phonetic="ˈstʌdi", tags=("四级", "考研"),
        )

    def external_card(self):
        address = "https://private-user:private-pass@example.test/report?key=private-secret"
        return self.store.save_external(
            "memory", "记忆", "六级", context="Memory takes practice.", cloze="____ takes practice.",
            source_app="旧版浏览器", window_title=f"Review page — {address}", source_url=address,
            page="7", range_id="token-8", provider="manual",
        )

    def test_csv_has_only_the_selected_words_and_meanings(self):
        local = self.store.review(self.local_card().id, True)
        external = self.external_card()
        self.store.save_external("not selected", "未选", "高考")
        output = self.directory / "词卡.csv"
        self.assertEqual(export_cards(self.store, [external, local], output), 2)
        raw = output.read_bytes()
        self.assertTrue(raw.startswith(b"\xef\xbb\xbf"))
        for private in (b"private-folder", b"private-user", b"private-pass", b"private-secret"):
            self.assertNotIn(private, raw)
        with output.open(encoding="utf-8-sig", newline="") as stream:
            self.assertEqual(list(csv.reader(stream)), [
                ["词形", "释义"], ["memory", "记忆"], ["'  ＝SUM(2,3)", "中文释义, 多义词"],
            ])

    def test_failed_export_preserves_existing_output(self):
        local = self.local_card()
        output = self.directory / "existing.pdf"
        output.write_bytes(b"old data")

        def fail_after_writing(path, rows):
            path.write_bytes(b"incomplete file")
            raise OSError("fixture failure")

        with patch.dict("portable.WORDLIST_WRITERS", {".pdf": fail_after_writing}):
            with self.assertRaises(OSError):
                export_cards(self.store, [local], output)
        self.assertEqual(output.read_bytes(), b"old data")
        self.assertFalse(list(self.directory.glob(".english-pick-*")))
        with self.assertRaises(ValueError):
            export_cards(self.store, [local], self.database)

    def test_markdown_preserves_word_form_and_escapes_table_content(self):
        card = replace(self.local_card(), term="studied", lemma="study-root", meaning="首行 | `解释` \\ 路径\r\n<词义> &")
        blank = replace(self.external_card(), meaning="")
        output = self.directory / "词卡.MD"
        self.assertEqual(export_cards(self.store, iter([card, blank]), output), 2)
        self.assertEqual(output.read_text(encoding="utf-8"), (
            "| 词形 | 释义 |\n"
            "| :--- | :--- |\n"
            "| studied | 首行 \\| \\`解释\\` \\\\ 路径<br>&lt;词义&gt; &amp; |\n"
            "| memory |  |\n"
        ))

    def test_docx_has_two_editable_columns_and_a_repeating_header(self):
        card = replace(self.local_card(), term="studied", lemma="study-root", meaning="首行 | <词义>\r\n\t下一行")
        blank = replace(self.external_card(), meaning="")
        output = self.directory / "词卡.docx"
        self.assertEqual(export_cards(self.store, [card, blank], output), 2)
        with ZipFile(output) as archive:
            self.assertIsNone(archive.testzip())
            self.assertEqual(set(archive.namelist()), {"[Content_Types].xml", "_rels/.rels", "word/document.xml"})
            document = ET.fromstring(archive.read("word/document.xml"))
        ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
        rows = document.findall(".//w:tr", ns)
        self.assertIsNotNone(rows[0].find("w:trPr/w:tblHeader", ns))
        self.assertEqual(len(document.findall(".//w:tblGrid/w:gridCol", ns)), 2)
        page = document.find(".//w:pgSz", ns)
        self.assertEqual((page.get(f"{{{ns['w']}}}w"), page.get(f"{{{ns['w']}}}h")), ("11906", "16838"))
        contents = []
        for row in rows:
            values = []
            for cell in row.findall("w:tc", ns):
                content = []
                for item in cell.findall("w:p/w:r/*", ns):
                    if item.tag == f"{{{ns['w']}}}br":
                        content.append("\n")
                    if item.tag == f"{{{ns['w']}}}tab":
                        content.append("\t")
                    if item.tag == f"{{{ns['w']}}}t":
                        content.append(item.text or "")
                values.append("".join(content))
            contents.append(values)
        self.assertEqual(contents, [["词形", "释义"], ["studied", "首行 | <词义>\n\t下一行"], ["memory", ""]])

    def test_pdf_paginates_a_long_definition_with_no_clipped_text(self):
        first = replace(self.local_card(), term="studied", lemma="study-root", meaning="研读")
        multiline = "\n".join(f"释义第 {n:02} 行" for n in range(80))
        long_card = replace(self.external_card(), term="vocabulary",
                            meaning=multiline + "\n" + "长释义，覆盖列宽并检查自动折行。" * 5 + "\n最后一行")
        final = replace(first, term="Last", meaning="")
        output = self.directory / "词卡.pdf"
        self.assertEqual(export_cards(self.store, [first, long_card, final], output), 3)
        with pymupdf.open(output) as pdf:
            self.assertGreaterEqual(len(pdf), 3)
            found = []
            for page in pdf:
                self.assertEqual((page.rect.width, page.rect.height), (595, 842))
                text = page.get_text()
                self.assertTrue(text.startswith("词形\n释义\n"), text[:25])
                found.append(text)
                for block in page.get_text("dict")["blocks"]:
                    for line in block["lines"]:
                        for span in line["spans"]:
                            left, top, right, bottom = span["bbox"]
                            column_limit = 200 if left < 200 else 543
                            self.assertTrue(52 <= left < right <= column_limit, span)
                            self.assertTrue(52 <= top < bottom <= 790, span)
        all_text = "".join(found)
        for n in range(80):
            self.assertEqual(all_text.count(f"释义第 {n:02} 行"), 1)
        self.assertIn("studied\n研读\n", all_text)
        self.assertIn("最后一行\n", all_text)
        self.assertTrue(all_text.endswith("Last\n"))
        self.assertNotIn("study-root", all_text)
        self.assertNotIn("private", all_text)

    def test_portable_copy_retains_data_but_not_api_settings(self):
        local = self.store.review(self.local_card().id, True)
        external = self.external_card()
        public = {"exam": "六级", "gesture": "右键双击", "auto_translate": False, "model": "qwen3.5:4b"}
        for key, value in public.items():
            self.store.set_setting(key, value)
        self.store.set_setting("background.translators", {"secret": "encrypted-test-fixture"})
        self.store.set_setting("translation_profile", {"api_key": "plaintext-test-fixture"})
        self.store.set_setting("recent", ["private-recent-file.pdf"])
        original = self.database.read_bytes()
        executable = self.directory / "英语拾词.exe"
        executable.write_bytes(b"standalone-executable-fixture")
        destination = self.directory / "英语拾词便携版"

        self.assertEqual(create_portable_copy(self.store, executable, destination), destination)
        self.assertEqual((destination / executable.name).read_bytes(), executable.read_bytes())
        self.assertEqual(self.database.read_bytes(), original)
        copied = destination / PORTABLE_DATA_NAME / DATABASE_NAME
        self.assertEqual({path.name for path in destination.iterdir()}, {executable.name, PORTABLE_DATA_NAME})
        self.assertEqual([path.name for path in copied.parent.iterdir()], [DATABASE_NAME])
        raw = copied.read_bytes()
        for key in (b"encrypted-test-fixture", b"plaintext-test-fixture", b"private-recent-file.pdf"):
            self.assertNotIn(key, raw)
        with closing(StudyStore(copied)) as reopened:
            self.assertEqual(reopened.cards(), [external, local])
            self.assertEqual(reopened.get_source(external.id), self.store.get_source(external.id))
            for key, value in public.items():
                self.assertEqual(reopened.get_setting(key), value)
            self.assertIsNone(reopened.get_setting("background.translators"))
            self.assertIsNone(reopened.get_setting("translation_profile"))
            reopened.delete_cards([local.id])
        self.assertEqual(self.store.get_card(local.id), local)
        with self.assertRaises(FileExistsError):
            create_portable_copy(self.store, executable, destination)
        with closing(StudyStore(copied)) as reopened:
            self.assertEqual(reopened.cards(), [external])

    def test_portable_staging_cleans_failure_and_keeps_competing_destination(self):
        self.local_card()
        for key, value in (("exam", "something else"), ("gesture", ["unknown"]),
                           ("auto_translate", 1), ("model", "https://id:pw@example.test/test")):
            self.store.set_setting(key, value)
        _, settings = self.store.learning_snapshot()
        self.assertEqual(settings, {})
        executable = self.directory / "test.exe"
        executable.write_bytes(b"exe")
        target = self.directory / "nightly"
        with patch("portable.shutil.copy2", side_effect=PermissionError("fixture failure")):
            with self.assertRaises(PermissionError):
                create_portable_copy(self.store, executable, target)
        self.assertFalse(target.exists())
        self.assertFalse(list(self.directory.glob(".english-pick-*")))

        def race_copy(*_):
            target.mkdir()
            (target / "keep.txt").write_text("mine", encoding="utf-8")

        with patch("portable.shutil.copy2", side_effect=race_copy):
            with self.assertRaises(FileExistsError):
                create_portable_copy(self.store, executable, target)
        self.assertEqual([path.name for path in target.iterdir()], ["keep.txt"])
        self.assertFalse(list(self.directory.glob(".english-pick-*")))


if __name__ == "__main__":
    unittest.main(verbosity=2)
