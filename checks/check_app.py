"""Exercise the reader, persistence and review through Tk with temporary data."""

from contextlib import contextmanager
from math import isclose
from pathlib import Path
import os
import sys
from tempfile import TemporaryDirectory
import time
import tkinter as tk
from tkinter import font as tkfont
from unittest.mock import patch

import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import App
from study import StudyStore


def draw(root, wait=0.2):
    until = time.monotonic() + wait
    while time.monotonic() < until:
        root.update()
        time.sleep(0.01)


def wait_for_pdf(app, *, jumped=False):
    until = time.monotonic() + 2
    while time.monotonic() < until:
        app.root.update()
        if app.pdf_geometry and app.render_after is None and (not jumped or app.jump_after is None):
            return
        time.sleep(0.01)
    raise AssertionError("PDF view did not finish rendering")


def double_click(widget, x, y, *, button=1, when=1000):
    for timestamp in (when, when + 120):
        widget.event_generate(f"<ButtonPress-{button}>", x=x, y=y, time=timestamp)
        widget.event_generate(f"<ButtonRelease-{button}>", x=x, y=y, time=timestamp + 40)


def row_click(tree, item, state=0):
    x, y, width, height = tree.bbox(str(item))
    tree.event_generate("<ButtonPress-1>", x=x + width // 4, y=y + height // 2, state=state)
    tree.event_generate("<ButtonRelease-1>", x=x + width // 4, y=y + height // 2, state=state)
    tree.update()


def wheel(widget, delta, *, control=False, x=48, y=48):
    widget.event_generate("<MouseWheel>", delta=delta, state=0x0004 if control else 0, x=x, y=y)


def body_font_size(widget):
    return tkfont.Font(root=widget, font=widget.cget("font")).actual("size")


def pdf_word_point(app, word):
    _, _, left, top, sx, sy = app.pdf_geometry
    x0, y0, x1, y1 = word.box
    return (
        round(left + (x0 + x1) * sx / 2 - app.canvas.canvasx(0)),
        round(top + (y0 + y1) * sy / 2 - app.canvas.canvasy(0)),
    )


def pdf_word(app, term):
    return next(word for word in app.unit.words if app.unit.text[word.start:word.end] == term)


def text_point(widget, offset, *, quarter=2):
    x, y, w, h = widget.bbox(f"1.0+{offset}c")
    return x + w * quarter // 4, y + h // 2


def drag_selection(widget, start, end):
    widget.event_generate("<ButtonPress-1>", x=start[0], y=start[1], time=1000)
    widget.event_generate("<Motion>", x=end[0], y=end[1], state=0x0100, time=1040)
    widget.event_generate("<ButtonRelease-1>", x=end[0], y=end[1], state=0x0100, time=1080)


def control_double_click(app, widget, point, selection):
    x, y = point
    for click, stamp in enumerate((1800, 1920)):
        widget.event_generate("<ButtonPress-1>", x=x, y=y, state=0x0004, time=stamp)
        if click == 0:
            assert app.selected_range() == selection
        widget.event_generate("<ButtonRelease-1>", x=x, y=y, state=0x0104, time=stamp + 40)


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
            double_click(app.text, x + w // 2, y + h // 2)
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
            wait_for_pdf(app)
            evidence = next(word for word in app.unit.words if app.unit.text[word.start:word.end] == "evidence")
            _, _, left, top, sx, sy = app.pdf_geometry
            x0, y0, x1, y1 = evidence.box
            x = int(left + (x0 + x1) / 2 * sx)
            y = int(top + (y0 + y1) / 2 * sy)
            double_click(app.canvas, x, y)
            assert app.card.term == "evidence"
            assert app.canvas.find_withtag("mark")
            app.toggle_pdf()
            approach = app.unit.text.index("approach")
            app.save_range(approach, approach + len("approach"))
            app.toggle_pdf()
            wait_for_pdf(app)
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
            wait_for_pdf(app)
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
            assert app.tree.set(str(legacy.id), "source") == "旧 PDF · 第 9 页"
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


def test_reader_zoom():
    with TemporaryDirectory(prefix="english-pick-page-zoom-") as tmp:
        os.environ["ENGLISH_PICK_DATA"] = tmp
        with open_app() as (root, app):
            draw(root)
            app.auto.set(False)
            assert app.document.path == app.demo_path and isclose(app.zoom, 1.0)
            base_font = body_font_size(app.text)
            for document_path in (app.demo_path, Path(__file__).with_name("poi-simple.doc")):
                assert app.open_path(document_path)
                draw(root)
                wheel(app.text, 120, control=True)
                draw(root)
                assert isclose(app.zoom, 1.1) and body_font_size(app.text) > base_font
                wheel(app.text, -120)
                draw(root)
                assert isclose(app.zoom, 1.1)
                wheel(app.text, -120, control=True)
                draw(root)
                assert isclose(app.zoom, 1.0) and body_font_size(app.text) == base_font

            path = Path(tmp) / "zoom-fixture.pdf"
            with pymupdf.open() as pdf:
                page = pdf.new_page(width=595, height=842)
                page.insert_text((286, 238), "evidence", fontsize=25)
                page.insert_text((520, 244), "meaning", fontsize=14)
                pdf.save(path)
            assert app.open_path(path)
            wait_for_pdf(app)
            canvas = app.canvas
            full_width = app.pdf_photo.width()
            before_scroll = canvas.yview()
            wheel(canvas, -120)
            draw(root)
            assert canvas.yview()[0] > before_scroll[0] and isclose(app.zoom, 1.0)

            word = pdf_word(app, "evidence")
            x0, y0, x1, y1 = word.box
            doc_x, doc_y = (x0 + x1) / 2, (y0 + y1) / 2
            _, _, left, top, sx, sy = app.pdf_geometry
            point_x = round(left + doc_x * sx - canvas.canvasx(0))
            point_y = round(top + doc_y * sy - canvas.canvasy(0))
            for _ in range(3):
                wheel(canvas, 120, control=True, x=point_x, y=point_y)
                wait_for_pdf(app)
            assert isclose(app.zoom, 1.3) and app.pdf_photo.width() > full_width
            x_start, x_end = canvas.xview()
            assert x_end - x_start < 1.0
            _, _, left, top, sx, sy = app.pdf_geometry
            assert abs((canvas.canvasx(point_x) - left) / sx - doc_x) < 5
            assert abs((canvas.canvasy(point_y) - top) / sy - doc_y) < 5
            actual_x = round(left + doc_x * sx - canvas.canvasx(0))
            actual_y = round(top + doc_y * sy - canvas.canvasy(0))
            double_click(canvas, actual_x, actual_y)
            assert app.card.term == "evidence" and canvas.find_withtag("mark")

            app.toggle_pdf()
            draw(root)
            assert isclose(app.zoom, 1.3) and body_font_size(app.text) > base_font
            assert app.text.tag_ranges("saved")
            wheel(app.text, -120, control=True)
            draw(root)
            assert isclose(app.zoom, 1.2)
            app.toggle_pdf()
            wait_for_pdf(app)
            assert isclose(app.zoom, 1.2) and app.pdf_photo.width() > full_width
            assert canvas.find_withtag("mark")
            edge_word = pdf_word(app, "meaning")
            _, _, left, _, sx, _ = app.pdf_geometry
            assert left + edge_word.box[2] * sx > canvas.winfo_width()
            canvas.xview_moveto(1)
            double_click(canvas, *pdf_word_point(app, edge_word), when=2200)
            assert app.card.term == "meaning"
            card_id = app.card.id
            app.switch_view("cards")
            app.tree.selection_set(str(card_id))
            app.jump_selected()
            wait_for_pdf(app, jumped=True)
            assert app.view == "reader" and canvas.canvasx(0) > 0
            _, _, left, _, sx, _ = app.pdf_geometry
            assert canvas.canvasx(0) <= left + edge_word.box[0] * sx
            assert left + edge_word.box[2] * sx <= canvas.canvasx(canvas.winfo_width())
    print("Reader Ctrl+wheel zoom, scrolling, pointer anchor, and saved PDF word passed")


def test_reader_phrase_gesture():
    with TemporaryDirectory(prefix="english-pick-phrase-gesture-") as tmp:
        os.environ["ENGLISH_PICK_DATA"] = tmp
        store = StudyStore(Path(tmp) / "study.db")
        try:
            store.set_setting("gesture", "右键双击")
        finally:
            store.close()
        with open_app() as (root, app), patch.object(app, "run_translate", return_value="测试译文"):
            draw(root)
            app.auto.set(False)
            phrase = "significant progress"
            start = app.unit.text.index(phrase)
            end = start + len(phrase)
            start_point = text_point(app.text, start, quarter=1)
            end_point = text_point(app.text, end, quarter=1)
            drag_selection(app.text, start_point, end_point)
            dragged = app.selected_range()
            assert dragged and app.unit.text[slice(*dragged)].strip() == phrase
            control_double_click(app, app.text, text_point(app.text, start + 2), dragged)
            assert app.card.term == phrase and (app.card.start, app.card.end) == (start, end)
            other = text_point(app.text, app.unit.text.index("Evidence"))
            double_click(app.text, *other, button=3, when=2600)
            assert len(app.store.cards(doc_key=app.document.key)) == 1
            double_click(app.text, *other, when=3400)
            assert app.card.term == "Evidence"

            path = Path(tmp) / "phrase-fixture.pdf"
            with pymupdf.open() as pdf:
                pdf.new_page().insert_text((50, 80), "The evidence supports this approach.", fontsize=21)
                pdf.save(path)
            assert app.open_path(path)
            wait_for_pdf(app)
            first = pdf_word(app, "evidence")
            last = pdf_word(app, "supports")
            start_point = pdf_word_point(app, first)
            end_point = pdf_word_point(app, last)
            drag_selection(app.canvas, start_point, end_point)
            assert app.selected_range() == (first.start, last.end)
            control_double_click(app, app.canvas, start_point, (first.start, last.end))
            assert app.card.term == "evidence supports" and (app.card.start, app.card.end) == (first.start, last.end)
            other = pdf_word_point(app, pdf_word(app, "this"))
            double_click(app.canvas, *other, button=3, when=2600)
            assert len(app.store.cards(doc_key=app.document.key)) == 1
            double_click(app.canvas, *other, when=3400)
            assert app.card.term == "this"
    print("Reader drag, Ctrl+left-double-click phrase, and plain left-double-click word passed")


def test_reader_capture_groups():
    with TemporaryDirectory(prefix="english-pick-capture-groups-") as tmp:
        os.environ["ENGLISH_PICK_DATA"] = tmp
        with open_app() as (root, app), patch.object(app.lexicon, "lookup", return_value=None):
            app.auto.set(False)
            path = Path(tmp) / "group-fixture.pdf"
            with pymupdf.open() as pdf:
                page = pdf.new_page()
                for y, text in (
                    (80, "Evidence starts here."),
                    (140, "More evidence appears."),
                    (220, "Other EVIDENCE remains."),
                ):
                    page.insert_text((50, y), text, fontsize=21)
                pdf.save(path)
            assert app.open_path(path)
            wait_for_pdf(app)

            app.exam.set("四级")
            first = pdf_word_point(app, pdf_word(app, "Evidence"))
            double_click(app.canvas, *first, when=1000)
            original = app.card
            double_click(app.canvas, *first, when=2200)
            assert app.card.id == original.id and app.card.capture_count == 2
            double_click(app.canvas, *pdf_word_point(app, pdf_word(app, "evidence")), when=3400)
            latest_visible = app.card
            assert latest_visible.id != original.id and latest_visible.capture_count == 1
            app.exam.set("考研")
            double_click(app.canvas, *pdf_word_point(app, pdf_word(app, "EVIDENCE")), when=4600)
            other = app.card
            assert len({original.id, latest_visible.id, other.id}) == 3

            app.switch_view("cards")
            app.filter.set("四级")
            app.refresh_table()
            draw(root)
            assert app.tree["columns"][1] == "captures"
            row = str(latest_visible.id)
            assert app.tree.get_children() == (row,)
            assert int(app.tree.set(row, "captures")) == 3
            app.tree.selection_set(row)
            draw(root)
            app.jump_selected()
            wait_for_pdf(app, jumped=True)
            assert app.view == "reader" and app.card.id == latest_visible.id
            assert app.selected_range() == (latest_visible.start, latest_visible.end)

            app.switch_view("cards")
            app.tree.selection_set(row)
            draw(root)
            app.delete_button.invoke()
            assert not app.tree.get_children()
            assert [card.id for card in app.store.cards()] == [other.id]
            app.undo_button.invoke()
            assert app.tree.get_children() == (row,) and int(app.tree.set(row, "captures")) == 3
            assert app.store.get_card(original.id).capture_count == 2
            app.filter.set("全部")
            app.refresh_table()
            assert app.tree.get_children() == (str(other.id),)
            assert int(app.tree.set(str(other.id), "captures")) == 4
    print("My Cards aggregates case and locations, jumps to the newest, and deletes/undoes only visible records")


def test_reader_sidebar():
    with TemporaryDirectory(prefix="english-pick-reader-sidebar-") as tmp:
        os.environ["ENGLISH_PICK_DATA"] = tmp
        with open_app() as (root, app), patch.object(app, "run_translate", return_value="测试译文"):
            app.auto.set(False)
            app.show_unit(1)
            draw(root)
            term = app.unit.text.split()[0]
            start = app.unit.text.index(term)
            app.save_range(start, start + len(term))
            card_id = app.card.id
            position = (app.document.key, app.index, app.selected_range())
            normal_width = app.text.winfo_width()
            assert app.sidebar.winfo_ismapped() and app.side_body.winfo_ismapped()

            app.sidebar_button.invoke()
            draw(root)
            assert not app.sidebar.winfo_ismapped()
            assert app.text.winfo_width() > normal_width and app.side_body.winfo_ismapped()
            assert app.card.id == card_id
            assert (app.document.key, app.index, app.selected_range()) == position

            app.sidebar_button.invoke()
            draw(root)
            assert app.sidebar.winfo_ismapped() and app.side_body.winfo_ismapped()
            assert app.text.winfo_width() == normal_width and app.card.id == card_id
            assert (app.document.key, app.index, app.selected_range()) == position
    print("Reader sidebar toggle widens the text and retains reading position, selection and card")


if __name__ == "__main__":
    smoke()
    test_reader_card_deletion()
    test_reader_zoom()
    test_reader_phrase_gesture()
    test_reader_capture_groups()
    test_reader_sidebar()
