"""Drive the packaged reading window without using the real vocabulary database."""

from contextlib import closing, contextmanager
import ctypes as c
from ctypes import wintypes as w
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

import pymupdf

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from reader import open_document
from study import StudyStore, make_cloze


user = c.WinDLL("user32", use_last_error=True)
kernel = c.WinDLL("kernel32", use_last_error=True)
WINDOW_ENUM = c.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)


class WindowInfo(c.Structure):
    _fields_ = [
        ("size", w.DWORD), ("window", w.RECT), ("client", w.RECT), ("style", w.DWORD),
        ("extended_style", w.DWORD), ("status", w.DWORD), ("border_x", w.UINT),
        ("border_y", w.UINT), ("window_type", w.WORD), ("version", w.WORD),
    ]


class KeyboardInput(c.Structure):
    _fields_ = [
        ("key", w.WORD), ("scan", w.WORD), ("flags", w.DWORD), ("time", w.DWORD),
        ("extra", c.c_size_t),
    ]


class MouseInput(c.Structure):
    _fields_ = [
        ("x", w.LONG), ("y", w.LONG), ("data", w.DWORD), ("flags", w.DWORD),
        ("time", w.DWORD), ("extra", c.c_size_t),
    ]


class InputValue(c.Union):
    _fields_ = [("keyboard", KeyboardInput), ("mouse", MouseInput)]


class Input(c.Structure):
    _fields_ = [("kind", w.DWORD), ("value", InputValue)]


def declare(library, name, result, *arguments):
    function = getattr(library, name)
    function.restype = result
    function.argtypes = arguments
    return function


enum = declare(user, "EnumWindows", w.BOOL, WINDOW_ENUM, w.LPARAM)
caption = declare(user, "GetWindowTextW", c.c_int, w.HWND, w.LPWSTR, c.c_int)
foreground = declare(user, "GetForegroundWindow", w.HWND)
activate = declare(user, "SetForegroundWindow", w.BOOL, w.HWND)
bring_to_top = declare(user, "BringWindowToTop", w.BOOL, w.HWND)
attach = declare(user, "AttachThreadInput", w.BOOL, w.DWORD, w.DWORD, w.BOOL)
thread_process = declare(user, "GetWindowThreadProcessId", w.DWORD, w.HWND, c.POINTER(w.DWORD))
window_info = declare(user, "GetWindowInfo", w.BOOL, w.HWND, c.POINTER(WindowInfo))
window_close = declare(user, "PostMessageW", w.BOOL, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
cursor_set = declare(user, "SetPhysicalCursorPos", w.BOOL, c.c_int, c.c_int)
cursor_get = declare(user, "GetPhysicalCursorPos", w.BOOL, c.POINTER(w.POINT))
send = declare(user, "SendInput", w.UINT, w.UINT, c.POINTER(Input), c.c_int)
peek = declare(user, "PeekMessageW", w.BOOL, c.POINTER(w.MSG), w.HWND, w.UINT, w.UINT, w.UINT)
current_thread = declare(kernel, "GetCurrentThreadId", w.DWORD)


def key_input(key, *, released=False, unicode=False):
    flags = (2 if released else 0) | (4 if unicode else 0)
    return Input(1, InputValue(keyboard=KeyboardInput(0 if unicode else key, key if unicode else 0, flags)))


def input_events(*events):
    pending = (Input * len(events))(*events)
    if send(len(pending), pending, c.sizeof(Input)) != len(pending):
        raise RuntimeError("Windows did not accept all input events for the test window.")


def require_foreground(hwnd):
    if foreground() != hwnd:
        raise AssertionError("Focus changed. No input was sent to another window.")


def press(hwnd, *keys):
    require_foreground(hwnd)
    input_events(*(key_input(key) for key in keys),
                 *(key_input(key, released=True) for key in reversed(keys)))


def write_text(hwnd, value):
    require_foreground(hwnd)
    encoded = value.encode("utf-16-le")
    codes = [int.from_bytes(encoded[i:i + 2], "little") for i in range(0, len(encoded), 2)]
    input_events(*(event for code in codes for event in (
        key_input(code, unicode=True), key_input(code, unicode=True, released=True),
    )))


def wait_for(action, *, timeout=12, error="The expected UI action did not complete."):
    ends = time.monotonic() + timeout
    while time.monotonic() < ends:
        result = action()
        if result:
            return result
        time.sleep(0.06)
    raise AssertionError(error)


def text_of(hwnd):
    text = c.create_unicode_buffer(300)
    caption(hwnd, text, len(text))
    return text.value


def document_window(document):
    result = []
    expected = f"{document.stem} · 英语拾词"

    @WINDOW_ENUM
    def visit(hwnd, _):
        if text_of(hwnd) == expected:
            result.append(hwnd)
        return True

    enum(visit, 0)
    return next(iter(result), None)


def pid_of(hwnd):
    pid = w.DWORD()
    thread_process(hwnd, c.byref(pid))
    return pid.value


def focus(hwnd):
    message = w.MSG()
    peek(c.byref(message), None, 0, 0, 0)
    owner = current_thread()
    threads = {thread_process(foreground(), None), thread_process(hwnd, None)} - {0, owner}
    attached = [thread for thread in threads if attach(owner, thread, True)]
    try:
        bring_to_top(hwnd)
        activate(hwnd)
    finally:
        for thread in attached:
            attach(owner, thread, False)
    wait_for(lambda: foreground() == hwnd, timeout=4, error="The test reader is not the foreground window.")


def real_click(hwnd, center, basis, *, ctrl=False):
    require_foreground(hwnd)
    info = WindowInfo(size=c.sizeof(WindowInfo))
    assert window_info(hwnd, c.byref(info)), "The test reader has no client bounds."
    rect = info.client
    x = rect.left + round(center[0] * (rect.right - rect.left) / basis[0])
    y = rect.top + round(center[1] * (rect.bottom - rect.top) / basis[1])
    assert cursor_set(x, y)
    modifiers = [key_input(0x11)] if ctrl else []
    release = [key_input(0x11, released=True)] if ctrl else []
    input_events(*modifiers, Input(0, InputValue(mouse=MouseInput(flags=2))),
                 Input(0, InputValue(mouse=MouseInput(flags=4))), *release)
    time.sleep(0.22)


def db_rows(database):
    with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as connection:
        return dict(connection.execute("SELECT id, term FROM cards"))


def client_layout(path, database):
    """Measure the current source view so the OS clicks follow its actual layout."""
    import tkinter as tk
    from app import App

    before = os.environ.get("ENGLISH_PICK_DATA")
    os.environ["ENGLISH_PICK_DATA"] = str(database.parent)
    root = tk.Tk()
    app = None
    try:
        app = App(root, path)
        root.update()

        def location(widget, x=None, y=None):
            return (widget.winfo_rootx() - root.winfo_rootx() + (x if x is not None else widget.winfo_width() // 2),
                    widget.winfo_rooty() - root.winfo_rooty() + (y if y is not None else widget.winfo_height() // 2))

        def find_button(parent, title):
            for child in parent.winfo_children():
                if child.winfo_class() in ("Button", "TButton") and str(child.cget("text")) == title:
                    return child
                found = find_button(child, title)
                if found is not None:
                    return found
            return None

        basis = root.winfo_width(), root.winfo_height()
        reader_button = location(find_button(root, "打开文档"))
        cards_button = location(app.nav["cards"])
        app.switch_view("cards")
        root.update()
        delete_button = find_button(root, "删除所选")
        assert delete_button is not None, "The reading page has no delete button."
        rows = {}
        for item in app.tree.get_children():
            x, y, width, height = app.tree.bbox(item)
            rows[int(item)] = location(app.tree, x + min(width // 3, 90), y + height // 2)
        return basis, reader_button, cards_button, location(delete_button), rows
    finally:
        if app:
            app.close()
        else:
            root.destroy()
        if before is None:
            os.environ.pop("ENGLISH_PICK_DATA", None)
        else:
            os.environ["ENGLISH_PICK_DATA"] = before


@contextmanager
def start_reader(executable, directory, document):
    process = subprocess.Popen([str(executable), str(document)], cwd=ROOT,
                               env=dict(os.environ, ENGLISH_PICK_DATA=str(directory)))
    hwnd = None
    try:
        hwnd = wait_for(lambda: document_window(document), timeout=25,
                        error=f"The packaged reader did not open {document.name}.")
        yield hwnd
    finally:
        if hwnd:
            active = foreground()
            if active and active != hwnd and pid_of(active) == pid_of(hwnd):
                window_close(active, 0x0010, 0, 0)
                time.sleep(0.3)
            window_close(hwnd, 0x0010, 0, 0)
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.terminate()
            process.wait(timeout=5)
            raise AssertionError("The test reader did not close normally.")


def setup(directory):
    title = directory.name
    docx = directory / f"{title}.docx"
    pdf = directory / f"{title}-pdf.pdf"
    legacy_doc = directory / f"{title}-legacy.doc"
    shutil.copyfile(ROOT / "sample" / "The Power of Small Habits.docx", docx)
    shutil.copyfile(ROOT / "checks" / "poi-simple.doc", legacy_doc)
    with pymupdf.open() as document:
        page = document.new_page()
        page.insert_text((50, 90), "The evidence supports this approach.", fontsize=24)
        document.save(pdf)
    database = directory / "study.db"
    store = StudyStore(database)
    document = open_document(docx)
    try:
        store.set_setting("auto_translate", False)
        text = document.units[0].text
        first = []
        for term in ("Evidence", "students"):
            start = text.index(term)
            first.append(store.save(document.key, docx, document.title, 0, start, start + len(term),
                                    term, text, make_cloze(text, term, start), "四级", meaning="测试词义").id)
        retained = store.save_external("retained card", "保留的卡", "高考", source_app="验收夹具").id
    finally:
        document.close()
        store.close()
    return database, docx, pdf, legacy_doc, first, retained


def exercise():
    assert foreground(), "This check needs an interactive Windows desktop."
    executable = ROOT / "英语拾词.exe"
    assert executable.is_file(), "Build the standalone reader first."
    prior = w.POINT()
    cursor_get(c.byref(prior))
    with TemporaryDirectory(prefix="english-pick-reader-") as temporary:
        directory = Path(temporary).resolve()
        database, docx, pdf, legacy_doc, remove, retained = setup(directory)
        original_files = {path: path.read_bytes() for path in (docx, pdf, legacy_doc)}
        basis, import_button, cards_button, delete_button, rows = client_layout(docx, database)
        original = db_rows(database)
        try:
            with start_reader(executable, directory, docx) as hwnd:
                focus(hwnd)
                real_click(hwnd, import_button, basis)
                dialog = wait_for(lambda: (active if (active := foreground()) != hwnd and active
                                          and pid_of(active) == pid_of(hwnd) else None),
                                  error="The reader's Open Document button did not open the Windows file picker.")
                press(dialog, 0x12, ord("N"))  # Standard Windows file-name field.
                write_text(dialog, str(pdf))
                press(dialog, 0x0D)
                wait_for(lambda: document_window(pdf) == hwnd, error="The page did not import the fixture PDF.")
                focus(hwnd)
                real_click(hwnd, cards_button, basis)
                real_click(hwnd, rows[remove[0]], basis)
                real_click(hwnd, delete_button, basis)
                wait_for(lambda: db_rows(database) == {i: term for i, term in original.items() if i != remove[0]},
                         error="Clicking Delete Selected did not remove exactly the selected card.")
                real_click(hwnd, rows[retained], basis)
                press(hwnd, 0x11, ord("Z"))
                wait_for(lambda: db_rows(database) == original, error="Ctrl+Z did not restore the deleted card.")
                real_click(hwnd, rows[remove[0]], basis)
                real_click(hwnd, rows[remove[1]], basis, ctrl=True)
                press(hwnd, 0x2E)  # Delete
                wait_for(lambda: db_rows(database) == {retained: original[retained]},
                         error="The Delete key did not remove the two marked cards.")
                assert not text_of(dialog), "The file picker should already be closed."
            with start_reader(executable, directory, legacy_doc):
                assert db_rows(database) == {retained: original[retained]}
                with closing(sqlite3.connect(database)) as connection:
                    stored = connection.execute("SELECT source_app FROM card_sources WHERE card_id = ?", (retained,)).fetchone()
                assert stored == ("验收夹具",)
            assert all(path.read_bytes() == data for path, data in original_files.items())
        finally:
            cursor_set(prior.x, prior.y)
    print("PASS: packaged DOCX/PDF/DOC import, card button deletion, Ctrl+Z, Ctrl-click+Delete, source integrity and reopen persistence")


if __name__ == "__main__":
    exercise()
