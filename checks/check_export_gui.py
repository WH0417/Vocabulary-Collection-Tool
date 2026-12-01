"""Check scope selection and online translation gates in the Tk application."""

import csv
import os
from pathlib import Path
import re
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
from check_app import double_click, draw
from portable import DATABASE_NAME, PORTABLE_DATA_NAME
from providers import TranslationError, TranslationResult, TranslationSettings, load_settings, save_settings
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


def check_long_translation_gui():
    with TemporaryDirectory(prefix="english-pick-long-translation-") as folder:
        sentences = [
            f"Passage {index:02d} describes how {('vocabulary practice ' * 7).strip()} can improve reading."
            for index in range(42)
        ]
        source = " ".join(sentences)
        assert len(source) > 5000
        calls = []
        retry_text = "Try this exact sentence again."

        def network(text, settings, local_model, *, focus=None):
            calls.append((settings.provider, text, focus))
            if text == retry_text and sum(sent == retry_text for _, sent, _ in calls) == 1:
                raise TranslationError("测试服务暂时不可用。")
            return TranslationResult(f"第 {len(calls)} 段测试译文。", settings.provider)

        with (patch.dict(os.environ, ENGLISH_PICK_DATA=folder),
              patch("app.translate_selected", side_effect=network)):
            root = tk.Tk()
            app = App(root)
            try:
                draw(root)
                assert not calls
                for provider, limit in (("baidu", 1000), ("youdao", 5000)):
                    config = TranslationSettings(provider=provider)
                    first = len(calls)
                    translation = app.run_translate(source, config)
                    submitted = calls[first:]
                    assert len(submitted) >= 2
                    assert all(route == provider and focus is None for route, _, focus in submitted)
                    parts = [text for _, text, _ in submitted]
                    assert all(0 < len(part) <= limit and part.endswith(".") for part in parts)
                    assert " ".join(parts) == source, "Requests must preserve whole sentences in order."
                    assert re.findall(r"第 (\d+) 段测试译文。", translation) == [
                        str(index) for index in range(first + 1, len(calls) + 1)
                    ]

                    before_repeat = len(calls)
                    assert app.run_translate(source, TranslationSettings(provider=provider)) == translation
                    assert len(calls) == before_repeat, "An identical successful request should be cached."

                config = TranslationSettings(provider="baidu")
                brief = "This first sentence is deliberately concise."
                nearly_full = "The shift " + "significant " * 81 + "ends now."
                assert len(nearly_full) <= 1000 < len(f"{brief} {nearly_full}")
                first = len(calls)
                app.run_translate(f"{brief} {nearly_full}", config)
                assert [text for _, text, _ in calls[first:]] == [brief, nearly_full]

                changed = source.replace("improve reading.", "strengthen reading.", 1)
                before_change = len(calls)
                app.run_translate(changed, config)
                assert len(calls) > before_change, "Changing the source must miss the exact-request cache."

                try:
                    app.run_translate(retry_text, config)
                except TranslationError:
                    pass
                else:
                    raise AssertionError("The first failing request should surface its error.")
                recovered = app.run_translate(retry_text, config)
                assert app.run_translate(retry_text, config) == recovered
                assert sum(text == retry_text for _, text, _ in calls) == 2
            finally:
                app.close()


def check_youdao_side(root, app, source, next_selection, browser):
    browser.reset_mock()
    identity = app.translation_target
    with (patch("app.open_youdao_popup") as popup,
          patch.object(root, "clipboard_clear") as clear,
          patch.object(root, "clipboard_append") as append):
        process = popup.return_value
        process.poll.return_value = None
        named(app.side_body, tk.Button, "在右侧用有道翻译").invoke()
        draw(root)
        launched_identity, host, launched_process = app.youdao
        side = app.side_youdao
        assert launched_identity == identity and launched_process is process
        assert side in descendants(app.side_body.master) and host in descendants(side)
        assert host.winfo_ismapped()
        popup.assert_called_once_with(source, app.library / "youdao-webview", parent_hwnd=host.winfo_id())

        app.word_tab.invoke()
        draw(root)
        assert app.youdao[1] is host and host.winfo_exists() and not host.winfo_ismapped()
        assert app.side_body.winfo_ismapped()

        app.cn_tab.invoke()
        draw(root)
        assert app.youdao[1] is host and host.winfo_ismapped()
        popup.assert_called_once()

        app.close_web_translation()
        draw(root)
        assert app.youdao is None and not host.winfo_exists()
        assert app.side_youdao is side and side.winfo_exists()
        assert app.side_body.winfo_ismapped()
        named(app.side_body, tk.Button, "在右侧用有道翻译").invoke()
        draw(root)
        replacement = app.youdao[1]
        assert replacement is not host and replacement.winfo_ismapped()
        assert popup.call_count == 2

        app.selection = next_selection
        app.request_selection_translation()
        draw(root)
        assert app.translation_target != identity
        assert app.youdao is None and not replacement.winfo_exists()
        assert app.side_youdao is side and side.winfo_exists()
        clear.assert_not_called()
        append.assert_not_called()
        browser.assert_not_called()


def check_free_gui():
    with TemporaryDirectory(prefix="english-pick-free-gui-") as folder:
        pdf = Path(folder) / "short.pdf"
        with pymupdf.open() as document:
            page = document.new_page()
            page.insert_text((50, 50), "Reading across\ntwo lines.")
            page.insert_text((50, 170), "Other paragraph.")
            page = document.new_page()
            oversize = " ".join(["café"] * 95)
            assert len(oversize) < 500 < len(oversize.encode("utf-8"))
            assert page.insert_textbox((50, 50, 450, 320), oversize, fontsize=12) >= 0
            page = document.new_page()
            page.insert_text((50, 50), "Theevidenceisclear.")
            document.save(pdf)
        calls = []

        def network(source, settings, local_model, *, focus=None):
            calls.append((settings.provider, source, focus))
            if source == "Other paragraph.":
                raise TranslationError("测试服务暂时不可用。")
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
                assert len(calls) == 2 and calls[-1] == ("mymemory", "Reading", "Reading")
                assert app.card.meaning == "免费译文。"

                selected_original = "Other paragraph."
                start = app.unit.text.index(selected_original)
                app.selection = (start, start + len(selected_original))
                app.request_selection_translation()
                draw(root)
                assert calls[-1] == ("mymemory", selected_original, None)
                assert named(app.side_body, tk.Label, "测试服务暂时不可用").winfo_exists()
                check_youdao_side(root, app, selected_original, (0, app.unit.block_breaks[0]), browser)

                app.show_unit(1)
                draw(root)
                assert not app.unit.block_breaks
                assert len(app.unit.text.encode("utf-8")) > 500
                before_oversize = len(calls)
                app.selection = (0, len(app.unit.text))
                app.request_selection_translation()
                draw(root)
                assert len(calls) == before_oversize, "MyMemory must not receive an oversized UTF-8 request."
                assert "500" in app.status.cget("text") and "字节" in app.status.cget("text")
                assert named(app.side_body, tk.Button, "在右侧用有道翻译").winfo_exists()

                app.show_unit(2)
                draw(root)
                assert app.unit.text == "Theevidenceisclear."
                app.selection = (0, len(app.unit.text))
                app.request_selection_translation()
                draw(root)
                assert calls[-1] == ("mymemory", "The evidence is clear.", None)

                app.toggle_pdf()
                draw(root)
                assert app.text.get("1.0", "end-1c") == "The evidence is clear."
                start = app.unit.text.index("evidence")
                end = start + len("evidence")
                x, y, width, height = app.text.bbox(app.text_index(start))
                double_click(app.text, x + width // 2, y + height // 2)
                assert (app.card.term, app.card.start, app.card.end) == ("evidence", start, end)
                assert app.card.context == "The evidence is clear."
                assert app.text.get(*app.text.tag_ranges("saved")) == "evidence"
                end_of_phrase = end + len("is")
                app.text.tag_add("sel", app.text_index(start), app.text_index(end_of_phrase, end=True))
                assert app.selected_range() == (start, end_of_phrase)
                app.capture_selection()
                assert app.card.term == "evidence is"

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
    check_long_translation_gui()
    check_free_gui()
    check_portable_precedence()
    print("PASS: scoped export, portable paths, cached long translation, MyMemory gates, and embedded Youdao.")
