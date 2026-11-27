"""Check the final Windows exe's export dialogs and portable database location."""

from argparse import ArgumentParser
from codecs import BOM_UTF8
import csv
from contextlib import closing, contextmanager
import ctypes as c
from ctypes import wintypes as w
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from zipfile import ZipFile

import pymupdf

from check_reader_bundle import (
    ROOT, WINDOW_ENUM, cursor_get, cursor_set, db_rows, document_window, enum, focus, foreground, pid_of,
    press, real_click, setup, text_of, wait_for, window_close, write_text,
)
from portable import CSV_HEADERS, DATABASE_NAME, PORTABLE_DATA_NAME, create_portable_copy
from providers import protect_secret
from study import StudyStore


@contextmanager
def launch(executable, document, environment):
    process = subprocess.Popen([str(executable), str(document)], cwd=ROOT, env=environment)
    hwnd = None
    try:
        hwnd = wait_for(lambda: document_window(document), timeout=25,
                        error=f"The packaged app did not open {document.name}.")
        yield hwnd
    finally:
        if hwnd:
            active = foreground()
            if active and active != hwnd and pid_of(active) == pid_of(hwnd):
                window_close(active, 0x0010, 0, 0)
                time.sleep(0.22)
            window_close(hwnd, 0x0010, 0, 0)
        try:
            process.wait(timeout=8)
        except subprocess.TimeoutExpired:
            process.terminate()
            process.wait(timeout=5)
            raise AssertionError("The test application failed to close.")


def center(widget, root, x=None, y=None):
    return (widget.winfo_rootx() - root.winfo_rootx() + (widget.winfo_width() // 2 if x is None else x),
            widget.winfo_rooty() - root.winfo_rooty() + (widget.winfo_height() // 2 if y is None else y))


def find_button(container, title):
    for child in container.winfo_children():
        if child.winfo_class() in ("Button", "TButton") and str(child.cget("text")) == title:
            return child
        found = find_button(child, title)
        if found is not None:
            return found
    return None


def export_layout(path, data_path, card_id):
    import tkinter as tk
    from tkinter import ttk
    from app import App

    saved = os.environ.get("ENGLISH_PICK_DATA")
    os.environ["ENGLISH_PICK_DATA"] = str(data_path)
    root = tk.Tk()
    app = None
    try:
        app = App(root, path)
        root.update()
        basis = root.winfo_width(), root.winfo_height()
        cards_button = center(app.nav["cards"], root)
        app.switch_view("cards")
        root.update()
        x, y, width, height = app.tree.bbox(str(card_id))
        row = center(app.tree, root, x + width // 4, y + height // 2)
        export_button = center(find_button(root, "导出词卡"), root)
        app.tree.selection_set(str(card_id))
        app.export_cards_dialog()
        root.update()
        dialog = next(child for child in root.winfo_children()
                      if isinstance(child, tk.Toplevel) and child.title() == "导出词卡")
        dialog_basis = dialog.winfo_width(), dialog.winfo_height()
        save_button = center(find_button(dialog, "保存 CSV"), dialog)
        format_picker = next(widget for panel in dialog.winfo_children() for widget in panel.winfo_children()
                             if isinstance(widget, ttk.Combobox))
        return {"basis": basis, "cards": cards_button, "row": row, "export": export_button,
                "dialog_basis": dialog_basis, "save": save_button, "format": center(format_picker, dialog)}
    finally:
        app.close() if app else root.destroy()
        if saved is None:
            os.environ.pop("ENGLISH_PICK_DATA", None)
        else:
            os.environ["ENGLISH_PICK_DATA"] = saved


def matching_dialog(parent, title):
    owner = pid_of(parent)

    def visible_dialog():
        matches = []

        @WINDOW_ENUM
        def visit(hwnd, _):
            if pid_of(hwnd) == owner and text_of(hwnd) == title:
                matches.append(hwnd)
            return True

        enum(visit, 0)
        return next(iter(matches), None)

    dialog = wait_for(visible_dialog, error=f"The test application did not open the {title} dialog.")
    if foreground() != dialog:
        focus(dialog)
    return dialog


def test_exports(executable, source, data_path, database, card_id):
    from app import EXPORT_FORMATS

    layout = export_layout(source, data_path, card_id)
    expected = db_rows(database)[card_id]
    prepared = dict(os.environ, ENGLISH_PICK_DATA=str(data_path))
    with launch(executable, source, prepared) as root:
        focus(root)
        real_click(root, layout["cards"], layout["basis"])
        real_click(root, layout["row"], layout["basis"])
        for index, (name, suffix) in enumerate(EXPORT_FORMATS.values()):
            target = data_path / ("selected-card" + suffix)
            focus(root)
            real_click(root, layout["export"], layout["basis"])
            dialog = matching_dialog(root, "导出词卡")
            if index:
                real_click(dialog, layout["format"], layout["dialog_basis"])
                for key in (0x24, *([0x28] * index), 0x0D):
                    active = foreground()
                    assert pid_of(active) == pid_of(root)
                    press(active, key)
                    time.sleep(0.12)
            real_click(dialog, layout["save"], layout["dialog_basis"])
            picker = matching_dialog(root, f"保存词卡 {name}")
            press(picker, 0x12, ord("N"))
            press(picker, 0x11, ord("A"))
            write_text(picker, str(target))
            press(picker, 0x0D)
            wait_for(target.is_file, error=f"The native Save {name} dialog did not create the file.")
            press(matching_dialog(root, "导出完成"), 0x0D)
            time.sleep(0.18)
    csv_path = data_path / "selected-card.csv"
    assert csv_path.read_bytes().startswith(BOM_UTF8)
    with csv_path.open(encoding="utf-8-sig", newline="") as fixture:
        headers, *rows = csv.reader(fixture)
    assert tuple(headers) == CSV_HEADERS and len(rows) == 1 and rows[0][0] == expected
    markdown = (data_path / "selected-card.md").read_text(encoding="utf-8").splitlines()
    assert markdown[0] == "| 词形 | 释义 |" and len(markdown) == 3 and expected in markdown[2]
    with pymupdf.open(data_path / "selected-card.pdf") as pdf:
        page = pdf[0].get_text()
        assert "词形" in page and "释义" in page and expected in page
    with ZipFile(data_path / "selected-card.docx") as word:
        xml = word.read("word/document.xml").decode("utf-8")
        assert xml.count("<w:tr>") == 2 and xml.count("<w:tc>") == 4 and expected in xml
    print("PASS: final exe's native CSV, Markdown, PDF and Word dialogs export the single selected card", flush=True)


def read_setting(database, name):
    with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as store:
        found = store.execute("SELECT value FROM settings WHERE key = ?", (name,)).fetchone()
        return json.loads(found[0]) if found else None


def test_portable(executable, source, directory, database):
    marker = "TEST-PORTABLE-SECRET-NOT-A-CREDENTIAL"
    encrypted = protect_secret(marker)
    target = directory / "portable-bundle"
    with closing(StudyStore(database)) as store:
        store.set_setting("background.translators", {"youdao_secret": marker})
        store.set_setting("translation_settings_v1", {"youdao_secret": encrypted})
        store.set_setting("unlisted_test_setting", marker)
        store.review(next(iter(db_rows(database))), True)
        create_portable_copy(store, executable, target)
    localappdata = directory / "fresh-machine-profile"
    localappdata.mkdir()
    environment = dict(os.environ, LOCALAPPDATA=str(localappdata))
    environment.pop("ENGLISH_PICK_DATA", None)
    portable_db = target / PORTABLE_DATA_NAME / DATABASE_NAME
    portable_exe = target / executable.name
    assert hashlib.sha256(portable_exe.read_bytes()).digest() == hashlib.sha256(executable.read_bytes()).digest()
    raw = portable_db.read_bytes()
    assert marker.encode() not in raw and encrypted.encode() not in raw
    assert read_setting(portable_db, "recent") is None
    with launch(portable_exe, source, environment):
        wait_for(lambda: str(source) in (read_setting(portable_db, "recent") or ()),
                 error="The portable exe did not record its newly opened file in its adjacent database.")
    assert db_rows(database) == db_rows(portable_db)
    with closing(sqlite3.connect(portable_db)) as snapshot:
        assert snapshot.execute("SELECT sum(review_count) FROM cards").fetchone() == (1,)
        assert snapshot.execute("SELECT count(*) FROM card_sources").fetchone() == (1,)
    assert not (localappdata / "英语拾词" / DATABASE_NAME).exists()
    assert read_setting(portable_db, "background.translators") is None
    assert read_setting(portable_db, "translation_settings_v1") is None
    print("PASS: the copied Windows exe uses the adjacent DB on a fresh profile, preserving cards, source and review but excluding settings secrets", flush=True)


def exercise(executable, *, portable_only):
    assert foreground(), "Run this check on the interactive Windows desktop."
    prior = w.POINT()
    cursor_get(c.byref(prior))
    with TemporaryDirectory(prefix="english-pick-portable-") as temporary:
        directory = Path(temporary).resolve()
        database, docx, _, _, selected, _ = setup(directory)
        try:
            test_portable(executable, docx, directory, database)
            if not portable_only:
                test_exports(executable, docx, directory, database, selected[0])
        finally:
            cursor_set(prior.x, prior.y)


if __name__ == "__main__":
    parser = ArgumentParser()
    parser.add_argument("--exe", type=Path, default=ROOT / "英语拾词.exe")
    parser.add_argument("--portable-only", action="store_true")
    arguments = parser.parse_args()
    exercise(arguments.exe.resolve(), portable_only=arguments.portable_only)
