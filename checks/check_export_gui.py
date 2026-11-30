"""Check scope selection and online translation gates in the Tk application."""

import csv
import os
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
from threading import Event
import tkinter as tk
from tkinter import ttk
from urllib.parse import parse_qs, urlsplit
from unittest.mock import patch

import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import App, DEMO, EXPORT_FORMATS, library_directory
from check_app import draw
from portable import DATABASE_NAME, PORTABLE_DATA_NAME
from providers import TranslationResult, TranslationSettings, load_settings, save_settings
from study import StudyStore


def descendants(window):
    for child in window.winfo_children():
        yield child
        yield from descendants(child)


def named(window, widget_type, caption):
    return next(widget for widget in descendants(window)
                if isinstance(widget, widget_type) and widget.cget("text").startswith(caption))


def check_gui():
    with TemporaryDirectory(prefix="english-pick-export-gui-") as folder:
        directory = Path(folder)
        config = TranslationSettings(provider="compatible", compatible_base_url="http://127.0.0.1:7211/v1",
                                     compatible_model="fixture-model")
        store = StudyStore(directory / DATABASE_NAME)
        save_settings(store, config)
        store.set_setting("auto_translate", True)
        store.save_external("filtered one", "中文一", "四级")
        store.save_external("filtered two", "中文二", "四级")
        store.save_external("filtered two", "中文二", "四级", window_title="另一处来源")
        store.save_external("filtered two", "中文二", "考研", window_title="另一考试来源")
        store.save_external("other exam", "另一考试", "考研")
        store.close()
        test_document = directory / "imported.docx"
        shutil.copyfile(DEMO, test_document)
        calls = []
        sample_started = Event()
        sample_release = Event()

        def network(source, settings, local_model, *, focus=None):
            calls.append((settings.provider, source, focus))
            return TranslationResult("这是测试译文。", settings.provider)

        def test_fixed_sentence(settings, local_model):
            sample_started.set()
            assert sample_release.wait(timeout=4)
            return TranslationResult("固定测试翻译。", settings.provider)

        with (patch.dict(os.environ, ENGLISH_PICK_DATA=folder),
              patch("app.translate_selected", side_effect=network),
              patch("app.test_provider", side_effect=test_fixed_sentence),
              patch("app.filedialog.asksaveasfilename",
                    side_effect=lambda **options: str(directory / ("cards" + options["defaultextension"]))),
              patch("app.messagebox.showinfo")):
            root = tk.Tk()
            app = App(root, test_document)
            try:
                draw(root)
                app.show_unit(1)
                with patch.object(app.lexicon, "lookup", return_value=None):
                    app.save_range(0, 2)
                draw(root)
                assert not calls, "Opening, paging and saving unknown words must stay local."
                app.request_current_translation()
                draw(root)
                assert calls == [("compatible", app.unit.text, None)]

                app.switch_view("cards")
                app.filter.set("四级")
                app.refresh_table()
                app.tree.selection_set(*app.tree.get_children())
                for caption, (name, suffix) in EXPORT_FORMATS.items():
                    app.export_button.invoke()
                    export_window = next(child for child in root.winfo_children() if isinstance(child, tk.Toplevel))
                    assert named(export_window, tk.Radiobutton, "当前选中").cget("state") == "normal"
                    if suffix == ".md":
                        named(export_window, tk.Radiobutton, "全部词卡").invoke()
                    formats = next(widget for widget in descendants(export_window) if isinstance(widget, ttk.Combobox))
                    formats.set(caption)
                    named(export_window, tk.Button, f"保存 {name}").invoke()
                    delivery = directory / ("cards" + suffix)
                    assert delivery.is_file()
                    if suffix == ".csv":
                        with delivery.open(encoding="utf-8-sig", newline="") as stream:
                            rows = csv.DictReader(stream)
                            assert rows.fieldnames == ["词形", "释义"]
                            assert [row["词形"] for row in rows] == ["filtered two", "filtered one"]
                    elif suffix == ".md":
                        markdown = delivery.read_text(encoding="utf-8")
                        assert "other exam" in markdown and markdown.count("filtered two") == 1

                app.settings()
                window = app.settings_window
                controls = [child for child in descendants(window) if isinstance(child, ttk.Combobox)]
                service = next(child for child in controls if "仅离线词典" in child["values"])
                advanced = next(child for child in controls if "OpenAI 兼容 API" in child["values"])
                assert service.get() == "高级服务" and advanced.get() == "OpenAI 兼容 API"
                assert named(window, tk.Label, "服务地址").winfo_exists()
                named(window, tk.Button, "测试连接").invoke()
                assert sample_started.wait(timeout=2)
                service.set("仅离线词典")
                sample_release.set()
                draw(root)
                assert named(window, tk.Button, "测试连接").cget("state") == "disabled"
                assert not any(isinstance(widget, tk.Label) and "连接成功" in widget.cget("text")
                               for widget in descendants(window))
                service.set("高级服务")
                named(window, tk.Button, "测试连接").invoke()
                draw(root)
                assert named(window, tk.Label, "连接成功").winfo_exists()
                named(window, tk.Button, "保存设置").invoke()
                assert load_settings(app.store) == config
            finally:
                sample_release.set()
                app.close()


def check_free_gui():
    with TemporaryDirectory(prefix="english-pick-free-gui-") as folder:
        pdf = Path(folder) / "short.pdf"
        with pymupdf.open() as document:
            page = document.new_page()
            page.insert_text((50, 50), "Reading across\ntwo lines.")
            page.insert_text((50, 170), "Other paragraph.")
            document.save(pdf)
        calls = []

        def network(source, settings, local_model, *, focus=None):
            calls.append((settings.provider, source, focus))
            return TranslationResult("免费译文。", settings.provider)

        with (patch.dict(os.environ, ENGLISH_PICK_DATA=folder),
              patch("app.translate_selected", side_effect=network),
              patch("app.webbrowser.open", return_value=True) as browser):
            root = tk.Tk()
            app = App(root, pdf)
            try:
                draw(root)
                assert app.translation_config.provider == "mymemory"
                assert len(app.unit.block_breaks) == 1
                app.request_current_translation()
                app.selection = (0, len(app.unit.text))
                app.request_selection_translation()
                assert "同一段" in app.status.cget("text")
                draw(root)
                assert not calls
                app.selection = (0, app.unit.block_breaks[0])
                app.request_selection_translation()
                draw(root)
                assert calls == [("mymemory", "Reading across two lines.", None)]

                with patch.object(app.lexicon, "lookup", return_value=None):
                    app.save_range(0, len("Reading"))
                draw(root)
                assert len(calls) == 1 and not browser.called
                named(app.side_body, tk.Button, "网页查词").invoke()
                url = urlsplit(browser.call_args.args[0])
                assert url.hostname == "dict.youdao.com" and parse_qs(url.query)["word"] == ["Reading"]
                named(app.side_body, tk.Button, "免费联网翻译").invoke()
                draw(root)
                assert len(calls) == 2 and calls[-1][2] == "Reading"
                assert app.card.meaning == "免费译文。"

                app.settings()
                draw(root)
                assert not any(type(widget) is ttk.Entry and widget.winfo_ismapped()
                               for widget in descendants(app.settings_window))
                named(app.settings_window, tk.Button, "保存设置").invoke()
                assert load_settings(app.store).provider == "mymemory"
            finally:
                app.close()


def check_portable_precedence():
    with TemporaryDirectory(prefix="english-pick-paths-") as folder:
        root = Path(folder)
        executable = root / "英语拾词.exe"
        portable = root / PORTABLE_DATA_NAME
        portable.mkdir()
        (portable / DATABASE_NAME).touch()
        with (patch.dict(os.environ, {}, clear=True),
              patch.object(sys, "frozen", True, create=True), patch.object(sys, "executable", str(executable))):
            assert library_directory() == portable.resolve()
            os.environ["ENGLISH_PICK_DATA"] = str(root / "explicit-override")
            assert library_directory() == (root / "explicit-override").resolve()


if __name__ == "__main__":
    check_gui()
    check_free_gui()
    check_portable_precedence()
    print("PASS: scoped four-format export, portable directory, explicit short-text translation and browser lookup.")
