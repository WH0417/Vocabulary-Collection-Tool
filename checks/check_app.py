"""Exercise the reader, persistence and review through Tk with temporary data."""

from contextlib import contextmanager
from pathlib import Path
import os
import sys
from tempfile import TemporaryDirectory
import time
import tkinter as tk

import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import App
from study import StudyStore


def draw(root, wait=0.2):
    until = time.monotonic() + wait
    while time.monotonic() < until:
        root.update()
        time.sleep(0.01)


def right_click_twice(widget, x, y):
    for timestamp in (1000, 1120):
        widget.event_generate("<ButtonPress-3>", x=x, y=y, time=timestamp)
        widget.event_generate("<ButtonRelease-3>", x=x, y=y, time=timestamp + 40)


def row_click(tree, item, state=0):
    x, y, width, height = tree.bbox(str(item))
    tree.event_generate("<ButtonPress-1>", x=x + width // 4, y=y + height // 2, state=state)
    tree.event_generate("<ButtonRelease-1>", x=x + width // 4, y=y + height // 2, state=state)
    tree.update()


@contextmanager
def open_app():
    root = tk.Tk()
    app = App(root)
    try:
        yield root, app
    finally:
        app.close()


def smoke():
    with TemporaryDirectory(prefix="english-pick-gui-") as tmp:
        os.environ["ENGLISH_PICK_DATA"] = tmp
        with open_app() as (root, app):
            draw(root)
            assert app.document.path == app.demo_path
            assert app.gesture_hint.winfo_height() > 1 and app.status.winfo_height() > 1
            start = app.unit.text.index("Evidence")
            x, y, w, h = app.text.bbox(f"1.0+{start}c")
            right_click_twice(app.text, x + w // 2, y + h // 2)
            assert app.card.term == "Evidence" and app.card.meaning
            assert "▁▁▁▁" in app.card.cloze
            assert len(app.text.tag_ranges("saved")) == 2
            app.save_range(start, start + len("Evidence"))
            assert len(app.store.cards()) == 1
            app.request_current_translation()
            assert "有证据表明" in app.translation_cache[app.translation_target][0]
            app.switch_view("cards")
            app.tree.selection_set(str(app.card.id))
            app.jump_selected()
            assert app.view == "reader" and app.selection[0] == start
            app.switch_view("review")
            assert app.review_card.term == "Evidence" and not app.review_revealed
            app.reveal()
            assert app.review_revealed
            app.grade(True)
            assert not app.store.cards(due_only=True)

        with open_app() as (root, app):
            draw(root)
            assert len(app.store.cards()) == 1 and app.text.tag_ranges("saved")
            app.auto.set(False)
            pdf_path = Path(tmp) / "layout.pdf"
            with pymupdf.open() as pdf:
                page = pdf.new_page()
                page.insert_text((50, 80), "The evidence supports this approach.", fontsize=21)
                pdf.save(pdf_path)
            source = pdf_path.read_bytes()
            assert app.open_path(pdf_path)
            draw(root)
            evidence = next(word for word in app.unit.words if app.unit.text[word.start:word.end] == "evidence")
            _, _, left, top, sx, sy = app.pdf_geometry
            x0, y0, x1, y1 = evidence.box
            x = int(left + (x0 + x1) / 2 * sx)
            y = int(top + (y0 + y1) / 2 * sy)
            right_click_twice(app.canvas, x, y)
            assert app.card.term == "evidence"
            assert app.canvas.find_withtag("mark")
            app.toggle_pdf()
            approach = app.unit.text.index("approach")
            app.save_range(approach, approach + len("approach"))
            app.toggle_pdf()
            draw(root)
            assert len(app.canvas.find_withtag("mark")) >= 3
            assert pdf_path.read_bytes() == source
    print("GUI smoke passed")


def test_reader_card_deletion():
    with TemporaryDirectory(prefix="english-pick-page-cards-") as tmp:
        os.environ["ENGLISH_PICK_DATA"] = tmp
        root = tk.Tk()
        app = App(root)
        expected_terms = set()
        try:
            app.auto.set(False)
            path = Path(tmp) / "layout.pdf"
            with pymupdf.open() as pdf:
                pdf.new_page().insert_text((50, 80), "The evidence supports this approach.", fontsize=21)
                pdf.save(path)
            original_document = path.read_bytes()
            assert app.open_path(path)
            draw(root)
            native = []
            for term in ("evidence", "approach"):
                start = app.unit.text.index(term)
                app.save_range(start, start + len(term))
                native.append(app.card)
            assert len(app.canvas.find_withtag("mark")) == 3
            legacy = app.store.save_external("legacy", "旧词", "四级", window_title="旧 PDF", page="9")
            preserved = app.store.save_external("preserved", "保留", "高考")
            app.switch_view("cards")
            draw(root)
            app.tree.focus_force()
            row_click(app.tree, legacy.id)
            assert app.tree.item(str(legacy.id), "values")[3] == "旧 PDF · 第 9 页"
            assert app.jump_button["state"] == "disabled"
            row_click(app.tree, native[0].id, state=0x0004)
            assert set(app.tree.selection()) == {str(legacy.id), str(native[0].id)}
            row_click(app.tree, legacy.id)
            row_click(app.tree, native[0].id, state=0x0001)
            assert set(app.tree.selection()) == {str(legacy.id), *(str(card.id) for card in native)}
            app.tree.selection_set(str(native[1].id))
            draw(root)
            app.delete_button.invoke()
            assert app.card is None and len(app.canvas.find_withtag("mark")) == 1
            assert app.undo_button["state"] == "normal" and "已删除 1 张" in app.list_info["text"]
            app.tree.event_generate("<Control-z>")
            draw(root)
            assert len(app.canvas.find_withtag("mark")) == 2
            assert app.tree.exists(str(native[1].id)) and "已恢复 1 张" in app.list_info["text"]
            app.filter.set("四级")
            app.refresh_table()
            app.tree.event_generate("<Control-a>")
            draw(root)
            selected = set(app.tree.get_children())
            assert set(app.tree.selection()) == selected and str(legacy.id) in selected
            assert str(preserved.id) not in selected
            for _ in range(3):
                app.tree.event_generate("<KeyPress-Delete>")
            assert set(app.tree.get_children()) == selected
            app.tree.event_generate("<KeyRelease-Delete>")
            draw(root)
            assert not app.tree.get_children() and app.delete_button["state"] == "disabled"
            assert "没有词卡" in app.list_info["text"]
            assert app.store.get_card(preserved.id) == preserved and app.store.get_source(legacy.id) is None
            app.filter.set("全部")
            obsolete = app.store.save_external("old translation", "", "高考")
            app.refresh_table()
            app.tree.selection_set(str(obsolete.id))
            old_request = object()
            app.focus_pending[obsolete.id] = old_request
            draw(root)
            app.delete_button.invoke()
            current = app.store.save_external("replacement translation", "", "高考")
            assert current.id == obsolete.id
            new_request = object()
            app.focus_pending[current.id] = new_request
            app.finish_focus_translation(obsolete, old_request, "旧译文", None)
            app.finish_focus_translation(obsolete, old_request, "", "旧错误")
            assert app.focus_pending[current.id] is new_request and not app.store.get_card(current.id).meaning
            app.finish_focus_translation(current, new_request, "新译文", None)
            assert app.store.get_card(current.id).meaning == "新译文"
            assert path.read_bytes() == original_document
            expected_terms = {card.term for card in app.store.cards()}
        finally:
            app.close()
        store = StudyStore(Path(tmp) / "study.db")
        try:
            assert {card.term for card in store.cards()} == expected_terms
        finally:
            store.close()
    print("Reader card selection, deletion, undo, persistence and stale translation passed")


if __name__ == "__main__":
    smoke()
    test_reader_card_deletion()
