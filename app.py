"""Windows document reader and vocabulary trainer."""

from __future__ import annotations

import base64
import bisect
from dataclasses import replace
from functools import lru_cache
import os
from pathlib import Path
from queue import Empty, Queue
import re
import shutil
import sqlite3
import sys
from threading import Thread
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk
import webbrowser

from desktop_shortcut import ensure_desktop_shortcut
from local_model import LocalModel
from portable import DATABASE_NAME, PORTABLE_DATA_NAME, create_portable_copy, export_cards
from providers import (
    BAIDU_STANDARD_MAX_CHARS, MYMEMORY_MAX_BYTES, YOUDAO_MAX_CHARS,
    SecretError, load_settings, test_provider, translate_selected,
    validate_settings, youdao_dictionary_url,
)
from providers import save_settings as save_settings_to_store
from reader import DocumentError, open_document
from study import EXAMS, Lexicon, StudyStore, TranslationError, group_cards, make_cloze
from youdao_popup import open_youdao_popup


INK = "#172c2a"
MUTED = "#526764"
RAIL = "#eaf2ef"
BG = "#f4f7f5"
PAPER = "#ffffff"
LINE = "#d9e4df"
ACCENT = "#136655"
PALE = "#deeee6"
MARK = "#f8e5a9"
UI = "Microsoft YaHei UI"
READER_FONT_SIZE = 18
WORD_RE = re.compile(r"[A-Za-z]+(?:[’'-][A-Za-z]+)*")
HERE = Path(__file__).resolve().parent
DEMO = HERE / "sample" / "The Power of Small Habits.docx"
PROVIDERS = {
    "mymemory": "免费在线（免密钥）",
    "dictionary": "仅离线词典",
    "ollama": "本机 Ollama",
    "baidu": "百度通用翻译",
    "youdao": "有道智云",
    "azure": "微软 Azure 翻译",
    "compatible": "OpenAI 兼容 API",
}
QUICK_PROVIDERS = ("mymemory", "dictionary")
ADVANCED_PROVIDERS = ("baidu", "youdao", "ollama", "azure", "compatible")
ADVANCED_OPTION = "高级服务"
TRANSLATION_LIMITS = {"baidu": BAIDU_STANDARD_MAX_CHARS, "youdao": YOUDAO_MAX_CHARS}
EXPORT_FORMATS = {
    "CSV 表格": ("CSV", ".csv"),
    "Markdown": ("Markdown", ".md"),
    "PDF 文档": ("PDF", ".pdf"),
    "Word 文档": ("Word", ".docx"),
}
PROVIDER_FIELDS = {
    "mymemory": (),
    "dictionary": (),
    "ollama": (("ollama_model", "已安装的模型名", False),),
    "baidu": (("baidu_app_id", "应用 ID（APP ID）", False), ("baidu_secret", "应用密钥", True)),
    "youdao": (("youdao_app_key", "应用 ID（AppKey）", False), ("youdao_secret", "应用密钥（AppSecret）", True)),
    "azure": (("azure_key", "资源密钥（Key）", True), ("azure_region", "资源区域（Region）", False)),
    "compatible": (
        ("compatible_base_url", "服务地址（Base URL）", False),
        ("compatible_model", "模型名称", False),
        ("compatible_key", "API 密钥", True),
    ),
}
PROVIDER_HELP = {
    "mymemory": (f"无需注册或填写密钥。单次最多 {MYMEMORY_MAX_BYTES} 个字节，有每日用量上限。",
                 "https://mymemory.translated.net/doc/usagelimits.php"),
    "dictionary": ("内置词典可查常用词。可用「网页查词」在浏览器中查单词。", ""),
    "ollama": ("模型名需和本机 ollama list 显示的一致，例如 qwen3.5:4b。", "https://docs.ollama.com/windows"),
    "baidu": ("开通百度通用文本翻译，填写应用 ID 和密钥。标准版有月度免费额度，超额按平台规则计费。",
              "https://fanyi-api.baidu.com/product/112"),
    "youdao": ("在有道智云创建应用并绑定文本翻译服务。平台提供体验额度，实际用量按平台规则计费。",
               "https://ai.youdao.com/DOCSIRMA/html/trans/api/wbfy/index.html"),
    "azure": ("在 Azure 翻译资源的「密钥和终结点」页获取密钥和区域，例如 eastasia。",
              "https://learn.microsoft.com/en-us/azure/ai-services/translator/text-translation/reference/v3/translate"),
    "compatible": ("填写服务商给出的 Base URL 和模型名。也接受完整的 chat/completions 地址。本机免密服务可留空密钥。",
                   "https://developers.openai.com/api/reference/resources/chat"),
}
DEMO_CN = (
    "许多学生认为，要有明显进步，就得彻底改变学习方式。然而，有证据表明，小习惯也能带来持久的改善。每天读一页英语，比偶尔一次读完一整章更容易坚持。",
    "要养成可持续的学习习惯，可以把它与一件已经在做的事连起来。例如，晚饭后复习今天最难的三个单词。这种做法能减少开始学习所需的精力，让进步更容易察觉。",
    "真正的挑战是，即使忙碌或疲惫，也继续坚持这个习惯。遇到特别困难的一天，就把目标缩小到只学一个词。关键是保持练习，让它成为日常生活的一部分。",
)


def widget_font(size=10, bold=False):
    return (UI, size, "bold" if bold else "normal")


def label(parent, text="", *, size=10, bold=False, fg=INK, bg=None, **options):
    return tk.Label(
        parent, text=text, fg=fg, bg=bg or parent.cget("bg"),
        font=widget_font(size, bold), anchor="w", **options,
    )


def button(parent, text, command, *, kind="quiet", **options):
    colors = {
        "primary": (ACCENT, PAPER, "#0b5144"),
        "quiet": (PAPER, INK, PALE),
        "rail": (RAIL, INK, PALE),
        "soft": (PALE, ACCENT, "#cfe6da"),
        "danger": ("#fff0f0", "#902e31", "#f9dddd"),
    }
    bg, fg, active = colors[kind]
    result = tk.Button(
        parent, text=text, command=command, bg=bg, fg=fg, activebackground=active,
        activeforeground=fg, relief="flat", bd=0, cursor="hand2",
        highlightthickness=1, highlightbackground=bg, highlightcolor=ACCENT,
        font=widget_font(10, kind in ("primary", "soft")), padx=13, pady=6,
        disabledforeground="#83928d", **options,
    )
    result.bind("<Enter>", lambda e: result.configure(bg=active) if result["state"] == "normal" else None)
    result.bind("<Leave>", lambda e: result.configure(bg=bg))
    return result


def source_context(unit, start, end):
    text = unit.text
    # A reflowed PDF line can end in a layout newline instead of punctuation.
    before = list(re.finditer(r"[.!?。！？]+(?:[\s”’]+|$)|\n{2,}", text[:start]))
    left = before[-1].end() if before else 0
    after = re.search(r"[.!?。！？]+(?=\s|$)|\n{2,}", text[end:])
    right = end + after.end() if after else len(text)
    left = max(left, start - 390)
    right = min(right, end + 390)
    prefix = " ".join(unit.readable_text(left, start).split())
    suffix = " ".join(unit.readable_text(end, right).split())
    if prefix and (text[start - 1].isspace() or start in unit.inferred_spaces):
        prefix += " "
    if suffix and (text[end].isspace() or end in unit.inferred_spaces):
        suffix = " " + suffix
    chosen = " ".join(unit.readable_text(start, end).split())
    return prefix + chosen + suffix, len(prefix)


def translation_parts(text, limit=2700):
    remaining = text.strip()
    while len(remaining) > limit:
        window = remaining[:limit + 1]
        ends = list(re.finditer(r"[.!?。！？](?=\s)|\n(?=\n)", window))
        if not ends:
            ends = list(re.finditer(r"[,;:，；：](?=\s)", window[limit // 2:]))
            split = limit // 2 + ends[-1].end() if ends else window.rfind(" ")
        else:
            split = ends[-1].end()
        if split <= 0:
            split = limit
        yield remaining[:split].strip()
        remaining = remaining[split:].strip()
    if remaining:
        yield remaining


def library_directory():
    if override := os.environ.get("ENGLISH_PICK_DATA"):
        return Path(override).expanduser().resolve()
    if getattr(sys, "frozen", False):
        beside_program = Path(sys.executable).resolve().parent / PORTABLE_DATA_NAME
        if (beside_program / DATABASE_NAME).is_file():
            return beside_program
    return (Path(os.environ.get("LOCALAPPDATA", Path.home())) / "英语拾词").resolve()


class App:
    def __init__(self, root, initial=None):
        self.root = root
        directory = library_directory()
        self.library = directory
        directory.mkdir(parents=True, exist_ok=True)
        self.demo_path = directory / "示例" / DEMO.name
        self.demo_text = ()
        if DEMO.is_file():
            if not self.demo_path.is_file():
                self.demo_path.parent.mkdir(exist_ok=True)
                shutil.copyfile(DEMO, self.demo_path)
            demo = open_document(DEMO)
            self.demo_text = tuple(unit.text for unit in demo.units)
            demo.close()
        self.store = StudyStore(directory / DATABASE_NAME)
        self.lexicon = Lexicon()
        self.local_model = LocalModel()
        self.events = Queue()
        self.jobs = Queue()
        self.document = None
        self.unit = None
        self.index = 0
        self.pdf_text = False
        self.zoom = 1.0
        self.selection = None
        self.drag_word = None
        self.pdf_photo = None
        self.pdf_geometry = None
        self.pdf_zoom_anchor = None
        self.text_space_positions = ()
        self.render_after = None
        self.jump_after = None
        self.page_cards = []
        self.card = None
        self.view = None
        self.exam = tk.StringVar(value=self.store.get_setting("exam", EXAMS[0]))
        self.auto = tk.BooleanVar(value=self.store.get_setting("auto_translate", True))
        self.translation_config = load_settings(self.store, default_provider="mymemory")
        self.translation_revision = 0
        self.connection_test = None
        self.settings_window = None
        self.recent = self.store.get_setting("recent", [])
        self.translation_cache = {}
        self.translate_cached = lru_cache(maxsize=128)(translate_selected)
        self.translation_pending = set()
        self.focus_pending = {}
        self.last_deleted = ()
        self.card_action = ""
        self.right_tab = "word"
        self.translation_target = None
        self.youdao = None
        self.table_groups = {}
        self.review_card = None
        self.review_revealed = False
        self.root.title("英语拾词")
        self.root.geometry("1310x820")
        self.root.minsize(1050, 680)
        self.root.configure(bg=BG)
        icon = HERE / "sample" / "icon.ico"
        if icon.exists():
            self.root.iconbitmap(str(icon))
        self.build()
        self.root.bind("<Control-o>", lambda e: self.open_dialog())
        self.root.bind("<Control-Return>", self.capture_selection)
        self.root.bind("<Control-z>", self.undo_deleted_cards)
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.poll_after = self.root.after(75, self.poll)
        Thread(target=self.translation_worker, daemon=True).start()
        self.switch_view("reader")
        if initial:
            self.open_path(initial)
        elif self.demo_path.exists():
            self.open_path(self.demo_path)

    def build(self):
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure("Vertical.TScrollbar", background=LINE, troughcolor=PAPER, bordercolor=PAPER,
                        arrowcolor=MUTED, lightcolor=PAPER, darkcolor=LINE, width=11)
        style.configure("Treeview", font=widget_font(10), rowheight=42, borderwidth=0,
                        background=PAPER, foreground=INK, fieldbackground=PAPER)
        style.configure("Treeview.Heading", font=widget_font(9, True), background=BG,
                        foreground=MUTED, relief="flat", padding=(9, 8))
        style.map("Treeview", background=[("selected", PALE)], foreground=[("selected", INK)])
        style.configure("TCombobox", padding=(6, 5), font=widget_font())

        header = tk.Frame(self.root, bg=PAPER, height=66)
        header.pack(fill="x")
        header.pack_propagate(False)
        brand = tk.Frame(header, bg=PAPER)
        brand.pack(side="left", padx=22, pady=13)
        glyph = tk.Canvas(brand, width=32, height=32, bg=PAPER, highlightthickness=0)
        glyph.pack(side="left", padx=(0, 9))
        glyph.create_oval(1, 1, 31, 31, fill=ACCENT, outline="")
        glyph.create_polygon(11, 9, 22, 9, 22, 24, 16.5, 20, 11, 24, fill=PAPER, outline="")
        label(brand, "英语拾词", size=16, bold=True).pack(side="left")
        self.sidebar_button = button(header, "隐藏侧栏", self.toggle_sidebar)
        self.sidebar_button.pack(side="left", pady=13)
        button(header, "打开文档", self.open_dialog, kind="primary").pack(side="right", padx=(8, 19), pady=13)
        button(header, "设置", self.settings).pack(side="right", pady=13)
        tk.Frame(self.root, bg=LINE, height=1).pack(fill="x")

        work = tk.Frame(self.root, bg=BG)
        work.pack(fill="both", expand=True)
        rail = self.sidebar = tk.Frame(work, bg=RAIL, width=190)
        rail.pack(side="left", fill="y")
        rail.pack_propagate(False)
        label(rail, "学习阶段", size=9, bold=True, fg=MUTED).pack(fill="x", padx=17, pady=(22, 7))
        exam = ttk.Combobox(rail, textvariable=self.exam, values=EXAMS, state="readonly", font=widget_font())
        exam.pack(fill="x", padx=17)
        exam.bind("<<ComboboxSelected>>", self.exam_changed)
        bar = tk.Frame(rail, bg=LINE, height=1)
        bar.pack(fill="x", padx=17, pady=(19, 9))
        self.nav = {}
        for key, caption in (("reader", "阅读文档"), ("cards", "我的词卡"), ("review", "复习队列")):
            item = button(rail, caption, lambda k=key: self.switch_view(k), kind="rail", anchor="w")
            item.pack(fill="x", padx=11, pady=2)
            self.nav[key] = item
        label(rail, "最近阅读", size=9, bold=True, fg=MUTED).pack(fill="x", padx=17, pady=(23, 7))
        self.recent_box = tk.Frame(rail, bg=RAIL)
        self.recent_box.pack(fill="x")
        button(rail, "打开示例", lambda: self.open_path(self.demo_path), kind="rail", anchor="w").pack(
            side="bottom", fill="x", padx=11, pady=13,
        )

        self.main = tk.Frame(work, bg=BG)
        self.main.pack(side="left", fill="both", expand=True)
        self.views = {
            "reader": tk.Frame(self.main, bg=BG),
            "cards": tk.Frame(self.main, bg=BG),
            "review": tk.Frame(self.main, bg=BG),
        }
        self.build_reader(self.views["reader"])
        self.build_cards(self.views["cards"])
        self.build_review(self.views["review"])
        footer = tk.Frame(self.root, bg=PAPER)
        footer.pack(before=work, side="bottom", fill="x")
        self.status = label(footer, "准备就绪", fg=MUTED, size=9)
        self.status.pack(side="left", padx=18, pady=5)
        self.counter = label(footer, "", fg=MUTED, size=9)
        self.counter.pack(side="right", padx=18)
        self.refresh_recent()
        self.refresh_count()

    def build_reader(self, parent):
        self.side = tk.Frame(parent, bg=PAPER, width=325, highlightthickness=1, highlightbackground=LINE)
        self.side.pack(side="right", fill="y", padx=(0, 16), pady=15)
        self.side.pack_propagate(False)
        self.build_side(self.side)

        center = tk.Frame(parent, bg=BG)
        center.pack(side="left", fill="both", expand=True, padx=(18, 15), pady=15)
        self.doc_title = label(center, "打开一篇英文资料", size=18, bold=True, wraplength=620, justify="left")
        self.doc_title.pack(fill="x")
        center.bind("<Configure>", lambda event: self.doc_title.configure(wraplength=max(180, event.width - 10)))
        self.doc_detail = label(center, "PDF · DOC · DOCX", size=9, fg=MUTED)
        self.doc_detail.pack(fill="x", pady=(3, 11))
        toolbar = tk.Frame(center, bg=PAPER, highlightthickness=1, highlightbackground=LINE)
        toolbar.pack(fill="x")
        self.prev_button = button(toolbar, "上一处", lambda: self.show_unit(self.index - 1))
        self.prev_button.pack(side="left", padx=(4, 0), pady=3)
        self.position = label(toolbar)
        self.position.pack(side="left", padx=8)
        self.next_button = button(toolbar, "下一处", lambda: self.show_unit(self.index + 1))
        self.next_button.pack(side="left", pady=3)
        self.mode_button = button(toolbar, "切换为文本", self.toggle_pdf)
        button(toolbar, "翻译当前处", self.request_current_translation).pack(side="right", padx=4, pady=3)
        self.mode_button.pack(side="right", pady=3)

        self.viewport = tk.Frame(center, bg=PAPER, highlightthickness=1, highlightbackground=LINE)
        self.viewport.pack(fill="both", expand=True, pady=(9, 0))
        self.scroll = ttk.Scrollbar(self.viewport, orient="vertical")
        self.scroll.pack(side="right", fill="y")
        self.text = tk.Text(
            self.viewport, bg=PAPER, fg=INK, bd=0, highlightthickness=0,
            font=("Georgia", READER_FONT_SIZE), wrap="word", padx=34, pady=29,
            spacing1=3, spacing3=12, insertbackground=INK, selectbackground=PALE,
            selectforeground=INK, yscrollcommand=self.scroll.set, cursor="xterm",
        )
        self.text.tag_configure("saved", background=MARK, foreground="#513810")
        self.text.tag_configure("active", background="#cce9dc", foreground="#0b463a")
        self.text.tag_raise("sel")
        self.text.configure(state="disabled")
        self.text.bind("<ButtonPress-1>", self.clear_text_selection)
        self.text.bind("<Double-Button-1>", self.capture_text_at)
        self.pdf_hscroll = ttk.Scrollbar(self.viewport, orient="horizontal")
        self.canvas = tk.Canvas(self.viewport, bg="#e6ede9", bd=0, highlightthickness=0,
                                yscrollcommand=self.scroll.set, xscrollcommand=self.pdf_hscroll.set,
                                cursor="crosshair")
        self.pdf_hscroll.configure(command=self.canvas.xview)
        self.canvas.bind("<Configure>", self.resize_pdf)
        self.canvas.bind("<ButtonPress-1>", self.begin_pdf_selection)
        self.canvas.bind("<B1-Motion>", self.extend_pdf_selection)
        self.canvas.bind("<Double-Button-1>", self.capture_pdf_at)
        self.canvas.bind("<MouseWheel>", self.scroll_pdf)
        self.canvas.bind("<Button-4>", lambda e: self.canvas.yview_scroll(-3, "units"))
        self.canvas.bind("<Button-5>", lambda e: self.canvas.yview_scroll(3, "units"))
        for widget in (self.text, self.canvas):
            widget.bind("<Control-MouseWheel>", self.zoom_reader)
            widget.bind("<Control-Button-4>", self.zoom_reader)
            widget.bind("<Control-Button-5>", self.zoom_reader)
            # Preserve the dragged range through the first click of the shortcut.
            widget.bind("<Control-Button-1>", lambda _: "break")
            widget.bind("<Control-B1-Motion>", lambda _: "break")
            widget.bind("<Control-Double-Button-1>", self.capture_selection)
        self.text.pack(side="left", fill="both", expand=True)

        foot = tk.Frame(center, bg=BG)
        foot.pack(before=self.viewport, side="bottom", fill="x", pady=(6, 0))
        self.gesture_hint = label(foot, "左键双击取词  ·  Ctrl + 双击左键收藏选区", fg=MUTED, size=9)
        self.gesture_hint.pack(side="left", padx=2)
        button(foot, "收藏选区", self.capture_selection).pack(side="right")
        button(foot, "翻译选区", self.request_selection_translation).pack(side="right", padx=4)

    def build_side(self, parent):
        tabs = tk.Frame(parent, bg=PAPER)
        tabs.pack(fill="x", padx=13, pady=(11, 5))
        self.word_tab = button(tabs, "词卡", lambda: self.switch_side("word"), kind="soft")
        self.word_tab.pack(side="left")
        self.cn_tab = button(tabs, "译文", lambda: self.switch_side("cn"))
        self.cn_tab.pack(side="left", padx=4)
        tk.Frame(parent, bg=LINE, height=1).pack(fill="x", padx=13)
        self.side_body = tk.Frame(parent, bg=PAPER)
        self.side_youdao = tk.Frame(parent, bg=PAPER)
        result_header = tk.Frame(self.side_youdao, bg=PAPER)
        result_header.pack(fill="x", pady=(0, 6))
        label(result_header, "中文译文", size=15, bold=True).pack(side="left")
        button(result_header, "返回", self.close_web_translation).pack(side="right")
        label(self.side_youdao, "有道翻译", fg=MUTED, size=9).pack(fill="x", pady=(0, 5))
        self.switch_side("word")

    def build_cards(self, parent):
        area = tk.Frame(parent, bg=BG)
        area.pack(fill="both", expand=True, padx=25, pady=21)
        label(area, "我的词卡", size=23, bold=True).pack(fill="x")
        tools = tk.Frame(area, bg=BG)
        tools.pack(fill="x", pady=(11, 12))
        label(tools, "考试筛选", size=9, fg=MUTED).pack(side="left", padx=(0, 8))
        self.filter = tk.StringVar(value="全部")
        combo = ttk.Combobox(tools, textvariable=self.filter, values=("全部", *EXAMS),
                             state="readonly", width=8, font=widget_font())
        combo.pack(side="left")
        combo.bind("<<ComboboxSelected>>", lambda e: self.refresh_table())
        self.jump_button = button(tools, "跳回原文", self.jump_selected)
        self.jump_button.pack(side="right")
        self.undo_button = button(tools, "撤销删除", self.undo_deleted_cards)
        self.undo_button.pack(side="right", padx=(0, 6))
        self.delete_button = button(tools, "删除所选", self.delete_selected_cards, kind="danger")
        self.delete_button.pack(side="right", padx=(0, 6))
        self.export_button = button(tools, "导出词卡", self.export_cards_dialog, kind="soft")
        self.export_button.pack(side="right", padx=(0, 6))
        button(tools, "便携副本", self.portable_copy_dialog).pack(side="right", padx=(0, 6))
        table = tk.Frame(area, bg=PAPER, highlightthickness=1, highlightbackground=LINE)
        table.pack(fill="both", expand=True)
        columns = ("term", "captures", "meaning", "exam", "source")
        self.tree = ttk.Treeview(table, columns=columns, show="headings", selectmode="extended")
        captions = ("生词 / 短语", "收藏次数", "中文释义", "考试", "来源")
        for key, caption, width in zip(columns, captions, (155, 82, 250, 85, 185)):
            anchor = "center" if key == "captures" else "w"
            self.tree.heading(key, text=caption, anchor=anchor)
            self.tree.column(key, width=width, anchor=anchor, stretch=key in ("meaning", "source"))
        scroll = ttk.Scrollbar(table, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.tree.pack(side="left", fill="both", expand=True)
        self.tree.bind("<Double-Button-1>", lambda e: self.jump_selected() if self.tree.identify_row(e.y) else None)
        self.tree.bind("<Return>", lambda e: self.jump_selected())
        self.tree.bind("<<TreeviewSelect>>", lambda e: self.refresh_card_actions())
        self.tree.bind("<Control-a>", self.select_filtered_cards)
        self.tree.bind("<KeyRelease-Delete>", self.delete_selected_cards)
        self.list_info = label(area, fg=MUTED, size=9)
        self.list_info.pack(fill="x", pady=(7, 0))
        label(area, "Ctrl+A 全选当前筛选结果  ·  Delete 删除  ·  Ctrl+Z 撤销",
              fg=MUTED, size=9).pack(fill="x")
        self.refresh_card_actions()

    def export_cards_dialog(self):
        all_groups = group_cards(self.store.cards())
        if not all_groups:
            messagebox.showinfo("导出词卡", "还没有可以导出的词卡。", parent=self.root)
            return
        filtered = group_cards(self.store.cards(exam=self.filter.get()))
        selected_ids = set(self.tree.selection())
        selected = [group for group in filtered if any(str(card.id) in selected_ids for card in group.cards)]
        scopes = {"selected": selected, "filtered": filtered, "all": all_groups}
        window = tk.Toplevel(self.root, bg=PAPER)
        window.title("导出词卡")
        window.transient(self.root)
        window.resizable(False, False)
        window.grab_set()
        body = tk.Frame(window, bg=PAPER)
        body.pack(fill="both", padx=20, pady=16)
        label(body, "导出范围", size=15, bold=True).pack(fill="x", pady=(0, 8))
        scope = tk.StringVar(value="selected" if selected else "filtered" if filtered else "all")
        for value, caption in (("selected", "当前选中"), ("filtered", "当前筛选"), ("all", "全部词卡")):
            count = len(scopes[value])
            tk.Radiobutton(
                body, text=f"{caption}  ·  {count} 张", variable=scope, value=value,
                state="normal" if count else "disabled", bg=PAPER, fg=INK, activebackground=PAPER,
                font=widget_font(),
            ).pack(anchor="w", pady=2)
        label(body, "文件格式", bold=True).pack(fill="x", pady=(10, 4))
        selected_format = tk.StringVar(value=next(iter(EXPORT_FORMATS)))
        ttk.Combobox(body, values=tuple(EXPORT_FORMATS), textvariable=selected_format,
                     state="readonly", font=widget_font(), width=31).pack(fill="x")
        label(body, "每种格式只导出词形和释义。",
              fg=MUTED, size=9).pack(fill="x", pady=(8, 8))

        def choose_file():
            name, suffix = EXPORT_FORMATS[selected_format.get()]
            destination = filedialog.asksaveasfilename(
                parent=window, title=f"保存词卡 {name}", initialfile=f"英语拾词词卡{suffix}",
                defaultextension=suffix, filetypes=((f"{name} 文件", f"*{suffix}"),),
            )
            if not destination:
                return
            path = Path(destination)
            if path.suffix.lower() != suffix:
                messagebox.showerror("文件格式不匹配", f"请使用 {suffix} 扩展名保存。", parent=window)
                return
            try:
                cards = (replace(group.card, meaning=group.meaning) for group in scopes[scope.get()])
                count = export_cards(self.store, cards, path)
            except (OSError, ValueError, sqlite3.Error, RuntimeError) as error:
                messagebox.showerror("导出失败", str(error), parent=window)
                return
            window.destroy()
            self.card_action = f"已导出 {count} 张"
            self.refresh_card_actions()
            messagebox.showinfo("导出完成", f"已导出 {count} 张词卡\n{destination}", parent=self.root)

        actions = tk.Frame(body, bg=PAPER)
        actions.pack(fill="x")
        save_button = button(actions, "保存 CSV", choose_file, kind="primary")
        save_button.pack(side="right")
        button(actions, "取消", window.destroy).pack(side="right", padx=5)
        selected_format.trace_add("write", lambda *_: save_button.configure(
            text=f"保存 {EXPORT_FORMATS[selected_format.get()][0]}"))

    def portable_copy_dialog(self):
        if not getattr(sys, "frozen", False):
            messagebox.showinfo("便携副本", "请从打包后的英语拾词.exe 创建便携副本。", parent=self.root)
            return
        folder = filedialog.askdirectory(parent=self.root, title="选择便携副本的保存位置", mustexist=True)
        if not folder:
            return
        self.root.configure(cursor="watch")
        self.root.update_idletasks()
        try:
            copied = create_portable_copy(self.store, Path(sys.executable), Path(folder) / "英语拾词便携版")
        except (OSError, ValueError, sqlite3.Error) as error:
            messagebox.showerror("创建便携副本失败", str(error), parent=self.root)
            return
        finally:
            self.root.configure(cursor="")
        messagebox.showinfo(
            "便携副本已创建",
            f"{copied}\n\n换电脑时复制整个文件夹，再双击其中的英语拾词.exe。"
            "\n词卡和复习进度已保留。免费联网可直接使用，高级服务请重新配置。",
            parent=self.root,
        )

    def build_review(self, parent):
        area = tk.Frame(parent, bg=BG)
        area.pack(fill="both", expand=True, padx=25, pady=21)
        label(area, "复习队列", size=23, bold=True).pack(fill="x")
        self.review_info = label(area, fg=MUTED)
        self.review_info.pack(fill="x", pady=(5, 14))
        self.review_panel = tk.Frame(area, bg=PAPER, highlightthickness=1, highlightbackground=LINE)
        self.review_panel.pack(fill="x")

    def toggle_sidebar(self):
        if self.sidebar.winfo_manager():
            self.sidebar.pack_forget()
            self.sidebar_button.configure(text="显示侧栏")
        else:
            self.sidebar.pack(before=self.main, side="left", fill="y")
            self.sidebar_button.configure(text="隐藏侧栏")

    def switch_view(self, name):
        if self.view:
            self.views[self.view].pack_forget()
        self.view = name
        self.views[name].pack(fill="both", expand=True)
        for key, item in self.nav.items():
            item.configure(state="disabled" if name == key else "normal",
                           disabledforeground=ACCENT, bg=PALE if name == key else RAIL)
        if name == "cards":
            self.refresh_table()
            self.tree.focus_set()
        elif name == "review":
            self.show_review()

    def exam_changed(self, event=None):
        self.store.set_setting("exam", self.exam.get())
        if self.view == "review":
            self.show_review()

    def settings(self):
        if self.settings_window and self.settings_window.winfo_exists():
            self.settings_window.lift()
            return
        window = tk.Toplevel(self.root, bg=PAPER)
        self.settings_window = window
        window.title("英语拾词设置")
        window.transient(self.root)
        window.resizable(False, False)
        window.grab_set()
        body = tk.Frame(window, bg=PAPER)
        body.pack(fill="both", expand=True, padx=22, pady=18)
        label(body, "翻译设置", size=16, bold=True).pack(fill="x", pady=(0, 13))
        auto = tk.BooleanVar(value=self.auto.get())
        label(body, "翻译服务", bold=True).pack(fill="x")
        quick_codes = {PROVIDERS[name]: name for name in QUICK_PROVIDERS}
        advanced_codes = {PROVIDERS[name]: name for name in ADVANCED_PROVIDERS}
        active_provider = self.translation_config.provider
        service = tk.StringVar(value=(ADVANCED_OPTION if active_provider in ADVANCED_PROVIDERS
                                      else PROVIDERS[active_provider]))
        advanced = tk.StringVar(value=PROVIDERS[active_provider if active_provider in ADVANCED_PROVIDERS else "baidu"])
        ttk.Combobox(body, textvariable=service, values=(*quick_codes, ADVANCED_OPTION), state="readonly",
                     font=widget_font()).pack(fill="x", pady=(5, 9))
        advanced_box = ttk.Combobox(body, textvariable=advanced, values=tuple(advanced_codes), state="readonly",
                                   font=widget_font())
        fields = tk.Frame(body, bg=PAPER)
        fields.pack(fill="x")
        fields.columnconfigure(1, weight=1)
        values = {
            field: tk.StringVar(value=getattr(self.translation_config, field))
            for rows in PROVIDER_FIELDS.values() for field, _, _ in rows
        }
        help_text = label(body, fg=MUTED, size=9, justify="left", wraplength=460)
        help_text.pack(fill="x", pady=(6, 1))
        help_button = button(body, "查看服务说明", lambda: webbrowser.open(PROVIDER_HELP[provider_name()][1]))
        auto_box = tk.Checkbutton(body, text="使用本机 Ollama 自动翻译当前页或段", variable=auto, font=widget_font(),
                                  fg=INK, bg=PAPER, activebackground=PAPER)
        network_note = label(body, "在线翻译会在点击翻译时将对应文字发给所选服务。测试只发送固定示例。",
                             fg=MUTED, size=9, justify="left", wraplength=460)
        network_note.pack(fill="x", pady=(5, 6))
        label(body, f"资料目录  {self.library}", fg=MUTED, size=9, justify="left", wraplength=460).pack(fill="x")
        test_status = label(body, fg=MUTED, size=9, justify="left", wraplength=460)
        test_status.pack(fill="x", pady=(6, 0))
        actions = tk.Frame(body, bg=PAPER)
        actions.pack(fill="x", pady=(11, 0))

        def provider_name():
            if service.get() == ADVANCED_OPTION:
                return advanced_codes[advanced.get()]
            return quick_codes[service.get()]

        def input_config():
            return replace(
                self.translation_config, provider=provider_name(),
                **{field: value.get().strip() for field, value in values.items()},
            )

        def change_fields(*_):
            chosen = provider_name()
            if chosen in ADVANCED_PROVIDERS:
                advanced_box.pack(before=fields, fill="x", pady=(0, 7))
            else:
                advanced_box.pack_forget()
            for child in fields.winfo_children():
                child.destroy()
            for row, (field, caption, secret) in enumerate(PROVIDER_FIELDS[chosen]):
                label(fields, caption, size=9).grid(row=row, column=0, sticky="w", padx=(0, 8), pady=3)
                entry = ttk.Entry(fields, textvariable=values[field], show="*" if secret else "", font=widget_font())
                entry.grid(row=row, column=1, sticky="ew", pady=3)
            help_text.configure(text=PROVIDER_HELP[chosen][0])
            if PROVIDER_HELP[chosen][1]:
                help_button.configure(text="查看免费用量" if chosen == "mymemory" else "查看服务说明")
                help_button.pack(before=network_note, anchor="w")
            else:
                help_button.pack_forget()
            if chosen == "ollama":
                auto_box.pack(before=network_note, anchor="w", pady=(6, 0))
            else:
                auto_box.pack_forget()
            invalidate_test()

        def invalidate_test(*_):
            self.connection_test = None
            can_test = provider_name() != "dictionary"
            test_button.configure(state="normal" if can_test else "disabled")
            test_status.configure(text="" if can_test else "离线词典无需连接测试。", fg=MUTED)

        def close_settings():
            self.connection_test = None
            self.settings_window = None
            window.destroy()

        def check_connection():
            config = input_config()
            try:
                validate_settings(config)
            except TranslationError as error:
                test_status.configure(text=str(error), fg="#8e421d")
                return
            token = object()
            self.connection_test = (token, test_status, test_button)
            test_button.configure(state="disabled")
            test_status.configure(text="正在用固定英文句子测试…", fg=MUTED)

            def work():
                try:
                    result = test_provider(config, self.local_model)
                except Exception as error:
                    self.events.put((("test", token), None, str(error)))
                else:
                    self.events.put((("test", token), result, None))

            Thread(target=work, daemon=True).start()

        def save_settings():
            config = input_config()
            try:
                validate_settings(config)
                save_settings_to_store(self.store, config)
            except (TranslationError, SecretError, sqlite3.Error) as error:
                test_status.configure(text=str(error), fg="#8e421d")
                return
            self.auto.set(auto.get())
            if config != self.translation_config:
                self.translation_config = config
                self.translation_revision += 1
                self.translation_target = None
                self.translation_cache.clear()
                self.translate_cached.cache_clear()
                self.focus_pending.clear()
            for key, value in (("auto_translate", self.auto.get()), ("model", config.ollama_model)):
                self.store.set_setting(key, value)
            close_settings()
            if self.unit and self.auto.get():
                self.request_current_translation(show=False)
            self.refresh_side()

        test_button = button(actions, "测试连接", check_connection, kind="soft")
        test_button.pack(side="left")
        button(actions, "保存设置", save_settings, kind="primary").pack(side="right")
        button(actions, "取消", close_settings).pack(side="right", padx=5)
        window.protocol("WM_DELETE_WINDOW", close_settings)
        service.trace_add("write", change_fields)
        advanced.trace_add("write", change_fields)
        for field_value in values.values():
            field_value.trace_add("write", invalidate_test)
        change_fields()

    def open_dialog(self):
        path = filedialog.askopenfilename(parent=self.root, title="打开英文资料",
                                          filetypes=[("支持的文档", "*.pdf *.doc *.docx"),
                                                     ("PDF", "*.pdf"), ("Word", "*.doc *.docx")])
        if path:
            self.open_path(path)

    def open_path(self, path, requested_key=None, unit_index=None):
        doc = None
        try:
            doc = open_document(path)
            if requested_key and requested_key != doc.key:
                messagebox.showwarning("无法定位原文", "来源文件的内容已经变更。词卡仍保留原句。", parent=self.root)
                doc.close()
                return False
            saved_index = self.store.get_setting("position:" + doc.key, 0) if unit_index is None else unit_index
            index = min(max(0, saved_index), len(doc.units) - 1)
            unit = doc.units[index]
        except (DocumentError, OSError, IndexError) as error:
            if doc:
                doc.close()
            messagebox.showerror("无法打开文档", str(error) or "没有可阅读正文。", parent=self.root)
            return False
        if self.document:
            self.document.close()
        self.document = doc
        self.pdf_text = False
        self.card = None
        self.root.title(f"{doc.path.stem} · 英语拾词")
        self.doc_title.configure(text=doc.path.stem)
        place = str(doc.path)
        units = "页" if doc.is_pdf else "段正文"
        self.doc_detail.configure(text=f"{doc.path.suffix[1:].upper()}  ·  {len(doc.units)} {units}")
        self.recent = [place, *(old for old in self.recent if old != place)][:8]
        self.store.set_setting("recent", self.recent)
        self.refresh_recent()
        self.switch_view("reader")
        self.show_unit(index, unit=unit)
        self.switch_side("word")
        return True

    def refresh_recent(self):
        for child in self.recent_box.winfo_children():
            child.destroy()
        for path in self.recent[:6]:
            name = Path(path).name
            display = (name[:18] + "…") if len(name) > 19 else name
            button(self.recent_box, display, lambda p=path: self.open_path(p),
                   kind="rail", anchor="w").pack(fill="x", padx=11, pady=1)

    def show_unit(self, index, unit=None):
        if not self.document or not 0 <= index < len(self.document.units):
            return
        try:
            self.unit = unit if unit is not None else self.document.units[index]
        except DocumentError as error:
            self.status.configure(text=str(error))
            return
        self.index = index
        self.selection = self.drag_word = None
        self.pdf_geometry = None
        self.card = None
        self.translation_target = None
        self.store.set_setting("position:" + self.document.key, index)
        self.page_cards = [card for card in self.store.cards(doc_key=self.document.key) if card.unit == index]
        self.position.configure(text=f"{self.unit.label} / {len(self.document.units)}")
        self.prev_button.configure(state="normal" if index else "disabled")
        self.next_button.configure(state="normal" if index + 1 < len(self.document.units) else "disabled")
        if self.document.is_pdf:
            if not self.mode_button.winfo_manager():
                self.mode_button.pack(side="right", pady=3)
            self.mode_button.configure(text="查看原页" if self.pdf_text else "切换为文本")
        else:
            self.mode_button.pack_forget()
        self.paint_unit()
        self.refresh_side()
        caption = "本页没有可提取文本。扫描页需要带文字层的副本。" if not self.unit.text else self.unit.label
        self.status.configure(text=caption)
        if self.auto.get() and self.unit.text:
            self.request_current_translation(show=False)

    def toggle_pdf(self):
        if not self.document or not self.document.is_pdf:
            return
        self.pdf_text = not self.pdf_text
        self.mode_button.configure(text="查看原页" if self.pdf_text else "切换为文本")
        self.paint_unit()

    def use_canvas(self):
        return self.document and self.document.is_pdf and not self.pdf_text

    def paint_unit(self):
        self.pdf_zoom_anchor = None
        if self.use_canvas():
            self.text.pack_forget()
            self.scroll.configure(command=self.canvas.yview)
            self.canvas.pack(side="left", fill="both", expand=True)
            self.canvas.xview_moveto(0)
            self.canvas.yview_moveto(0)
            self.resize_pdf()
            return
        self.canvas.pack_forget()
        self.pdf_hscroll.pack_forget()
        self.scroll.configure(command=self.text.yview)
        self.text.pack(side="left", fill="both", expand=True)
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        self.text_space_positions = tuple(offset + index for index, offset in enumerate(self.unit.inferred_spaces))
        self.text.insert("1.0", self.unit.readable_text() or "本处没有可提取的文字。")
        self.text.configure(state="disabled")
        self.text.yview_moveto(0)
        self.refresh_marks()

    def resize_pdf(self, event=None):
        if self.render_after is not None:
            self.root.after_cancel(self.render_after)
        self.render_after = self.root.after(95, self.render_pdf)

    def render_pdf(self):
        self.render_after = None
        if not self.use_canvas() or self.unit is None:
            return
        available = self.canvas.winfo_width()
        fit_width = max(240, min(960, available - 32))
        width = round(fit_width * self.zoom)
        if not self.pdf_geometry or self.pdf_geometry[:2] != (self.index, width):
            try:
                png = self.document.render_page(self.index, width)
                self.pdf_photo = tk.PhotoImage(data=base64.b64encode(png).decode("ascii"), format="png")
            except (DocumentError, OSError, tk.TclError) as error:
                self.status.configure(text=f"原页预览失败，已切换到文本视图。{error}")
                self.toggle_pdf()
                return
        left = max(16, (available - self.pdf_photo.width()) // 2)
        top = 16
        sx, sy = self.pdf_photo.width() / self.unit.width, self.pdf_photo.height() / self.unit.height
        self.pdf_geometry = (self.index, width, left, top, sx, sy)
        extent_x = max(available, left + self.pdf_photo.width() + 16)
        extent_y = top + self.pdf_photo.height() + 17
        if extent_x > available:
            if not self.pdf_hscroll.winfo_manager():
                self.pdf_hscroll.pack(before=self.canvas, side="bottom", fill="x")
        else:
            self.pdf_hscroll.pack_forget()
        self.canvas.delete("all")
        self.canvas.create_image(left, top, image=self.pdf_photo, anchor="nw")
        self.canvas.configure(scrollregion=(0, 0, extent_x, extent_y))
        if self.pdf_zoom_anchor is not None:
            x, y, page_x, page_y = self.pdf_zoom_anchor
            self.pdf_zoom_anchor = None
            self.canvas.xview_moveto((left + page_x * sx - x) / extent_x)
            self.canvas.yview_moveto((top + page_y * sy - y) / extent_y)
        self.refresh_marks()

    def zoom_reader(self, event):
        if self.unit is None:
            return "break"
        delta = {4: 120, 5: -120}.get(event.num, event.delta)
        zoom = max(0.5, min(2.5, round(self.zoom + delta / 1200, 3)))
        if zoom == self.zoom:
            return "break"
        self.zoom = zoom
        first_visible = self.text.index("@0,0") if not self.use_canvas() else None
        self.text.configure(font=("Georgia", round(READER_FONT_SIZE * zoom)))
        if first_visible is not None:
            self.text.yview(first_visible)
        else:
            if self.pdf_geometry:
                self.pdf_zoom_anchor = (event.x, event.y, *self.pdf_point(event.x, event.y))
            self.resize_pdf()
        return "break"

    def scroll_pdf(self, event):
        step = -int(event.delta / 120)
        self.canvas.yview_scroll(step * 3, "units")
        return "break"

    def hit_pdf(self, event):
        if not self.pdf_geometry:
            return None
        x, y = self.pdf_point(event.x, event.y)
        return next((word for word in self.unit.words if word.box[0] <= x <= word.box[2]
                     and word.box[1] <= y <= word.box[3]), None)

    def pdf_point(self, x, y):
        _, _, left, top, sx, sy = self.pdf_geometry
        return (self.canvas.canvasx(x) - left) / sx, (self.canvas.canvasy(y) - top) / sy

    def begin_pdf_selection(self, event):
        self.canvas.focus_set()
        self.drag_word = self.hit_pdf(event)
        if self.drag_word:
            self.selection = (self.drag_word.start, self.drag_word.end)
        else:
            self.selection = None
        self.refresh_marks()

    def extend_pdf_selection(self, event):
        word = self.hit_pdf(event)
        if self.drag_word and word:
            self.selection = (min(word.start, self.drag_word.start), max(word.end, self.drag_word.end))
            self.refresh_marks()

    def capture_pdf_at(self, event):
        self.save_pdf_word(self.hit_pdf(event))
        return "break"

    def save_pdf_word(self, word):
        if word:
            raw = self.unit.text[word.start:word.end]
            match = WORD_RE.search(raw)
            if match:
                self.save_range(word.start + match.start(), word.start + match.end())

    def capture_text_at(self, event):
        if self.unit is None:
            return None
        cursor = self.text.index(f"@{event.x},{event.y}")
        box = self.text.bbox(cursor)
        if box and box[0] <= event.x < box[0] + box[2] and box[1] <= event.y < box[1] + box[3]:
            offset = self.raw_text_offset(cursor)
            if self.document.is_pdf:
                if not self.text.get(cursor).isspace():
                    self.save_pdf_word(next((word for word in self.unit.words if word.start <= offset < word.end), None))
                return "break"
            text = self.unit.text
            line_start = text.rfind("\n", 0, offset) + 1
            line_end = text.find("\n", offset)
            for match in WORD_RE.finditer(text, line_start, len(text) if line_end == -1 else line_end):
                if match.start() <= offset < match.end():
                    self.save_range(match.start(), match.end())
                    break
        return "break"

    def clear_text_selection(self, event):
        self.selection = None
        self.refresh_marks()

    def selected_range(self):
        if self.use_canvas():
            return self.selection
        ranges = self.text.tag_ranges("sel")
        if ranges:
            return tuple(self.raw_text_offset(endpoint) for endpoint in ranges[:2])
        return self.selection

    def raw_text_offset(self, index):
        visible = len(self.text.get("1.0", index))
        return visible - bisect.bisect_left(self.text_space_positions, visible)

    def text_index(self, offset, *, end=False):
        bisect_offset = bisect.bisect_left if end else bisect.bisect_right
        visible = offset + bisect_offset(self.unit.inferred_spaces, offset)
        return f"1.0+{visible}c"

    def capture_selection(self, event=None):
        if self.view != "reader" or not self.unit:
            return None
        chosen = self.selected_range()
        if chosen:
            self.save_range(*chosen)
        else:
            self.status.configure(text="先拖选英文单词或短语，再收藏。")
        return "break"

    def refresh_marks(self):
        if not self.unit:
            return
        if self.use_canvas():
            self.canvas.delete("mark")
            if not self.pdf_geometry:
                return
            _, _, left, top, sx, sy = self.pdf_geometry
            starts = [word.start for word in self.unit.words]
            ranges = [(card.start, card.end, "#b8801c") for card in self.page_cards]
            if self.selection:
                ranges.append((*self.selection, ACCENT))
            for start, end, color in ranges:
                offset = max(0, bisect.bisect_right(starts, start) - 1)
                for word in self.unit.words[offset:]:
                    if word.start >= end:
                        break
                    if word.end > start:
                        x0, y0, x1, y1 = word.box
                        self.canvas.create_rectangle(left + x0 * sx - 1, top + y0 * sy,
                                                     left + x1 * sx + 1, top + y1 * sy,
                                                     outline=color, width=2, tags=("mark",))
            return
        for tag in ("saved", "active"):
            self.text.tag_remove(tag, "1.0", "end")
        for card in self.page_cards:
            self.text.tag_add("saved", self.text_index(card.start), self.text_index(card.end, end=True))
        if self.selection:
            start, end = self.selection
            self.text.tag_add("active", self.text_index(start), self.text_index(end, end=True))

    def save_range(self, start, end):
        original = self.unit.text[start:end]
        start += len(original) - len(original.lstrip())
        end -= len(original) - len(original.rstrip())
        term = " ".join(self.unit.readable_text(start, end).split())
        if not WORD_RE.search(term) or len(term) > 150:
            self.status.configure(text="请选择含英文的单词或短语，最多 150 个字符。")
            return
        context, offset = source_context(self.unit, start, end)
        entry = self.lexicon.lookup(term)
        card = self.store.save(
            self.document.key, str(self.document.path), self.document.title, self.index,
            start, end, term, context, make_cloze(context, term, start=offset), self.exam.get(),
            meaning=entry.meaning if entry else "", lemma=entry.lemma if entry else "",
            phonetic=entry.phonetic if entry else "", tags=entry.tags if entry else (),
        )
        self.card = card
        self.selection = (start, end)
        if not self.use_canvas():
            self.text.tag_remove("sel", "1.0", "end")
        self.page_cards = [saved for saved in self.page_cards if saved.id != card.id] + [card]
        self.refresh_marks()
        self.switch_side("word")
        self.refresh_count()
        self.status.configure(text=f"已收藏 {card.term}  ·  {self.unit.label}")
        if not card.meaning and self.translation_config.provider == "ollama":
            self.translate_card()

    def switch_side(self, name):
        self.right_tab = name
        for key, item in (("word", self.word_tab), ("cn", self.cn_tab)):
            item.configure(state="disabled" if name == key else "normal",
                           disabledforeground=ACCENT, bg=PALE if name == key else PAPER)
        self.refresh_side()

    def refresh_side(self):
        if self.youdao and self.youdao[0] != self.translation_target:
            self.discard_youdao()
        if self.right_tab == "cn" and self.youdao:
            self.side_body.pack_forget()
            self.side_youdao.pack(fill="both", expand=True, padx=16, pady=13)
            return
        self.side_youdao.pack_forget()
        self.side_body.pack(fill="both", expand=True, padx=16, pady=13)
        for child in self.side_body.winfo_children():
            child.destroy()
        body = self.side_body
        if self.right_tab == "cn":
            self.paint_translation(body)
            return
        if self.card is None:
            label(body, "收藏一个生词", size=15, bold=True).pack(fill="x", pady=(9, 6))
            label(body, "左键双击收藏单词。拖选短语后，按住 Ctrl 双击左键收藏。",
                  fg=MUTED, justify="left", wraplength=275).pack(fill="x")
            return
        card = self.card
        actions = tk.Frame(body, bg=PAPER)
        actions.pack(fill="x", pady=(0, 4))
        button(actions, "网页查词", self.lookup_card, kind="soft").pack(side="left")
        provider = self.translation_config.provider
        if not card.meaning and provider != "dictionary":
            caption = "免费联网翻译" if provider == "mymemory" else "翻译此词"
            action = button(actions, caption, self.translate_card)
            action.pack(side="left", padx=(5, 0))
            if card.id in self.focus_pending:
                action.configure(state="disabled")
        scroll = ttk.Scrollbar(body, orient="vertical")
        scroll.pack(side="right", fill="y")
        panel = tk.Text(body, font=widget_font(11), bg=PAPER, fg=INK, bd=0, highlightthickness=0,
                        wrap="word", padx=2, pady=4, yscrollcommand=scroll.set)
        panel.pack(fill="both", expand=True)
        scroll.configure(command=panel.yview)
        panel.tag_configure("term", font=("Georgia", 24, "bold"), spacing3=5)
        panel.tag_configure("meta", font=widget_font(9), foreground=MUTED, spacing3=11)
        panel.tag_configure("section", font=widget_font(10, True), foreground=ACCENT, spacing1=13, spacing3=3)
        panel.tag_configure("body", spacing3=7)
        panel.tag_configure("context", font=("Georgia", 13), spacing1=3, spacing3=6)
        panel.insert("end", card.term + "\n", "term")
        subtitle = [*dict.fromkeys((card.exam, *card.tags))]
        if card.phonetic:
            subtitle.insert(0, f"/{card.phonetic.strip('/')}/")
        panel.insert("end", "  ·  ".join(value for value in subtitle if value) + "\n", "meta")
        panel.insert("end", "中文释义\n", "section")
        meaning = card.meaning or ("正在查句中词义…" if card.id in self.focus_pending else "待补充")
        panel.insert("end", meaning + "\n", "body")
        panel.insert("end", "原句速记\n", "section")
        panel.insert("end", card.cloze + "\n", "context")
        panel.insert("end", f"答案  {card.term}\n", "meta")
        panel.insert("end", "原文\n", "section")
        panel.insert("end", card.context + "\n", "context")
        panel.insert("end", "\n")
        panel.window_create("end", window=button(panel, "编辑释义", self.edit_meaning, kind="soft"))
        panel.configure(state="disabled")

    def edit_meaning(self):
        card = self.card
        value = simpledialog.askstring("编辑释义", card.term, initialvalue=card.meaning, parent=self.root)
        if value is not None:
            self.focus_pending.pop(card.id, None)
            self.card = self.store.update_meaning(card.id, value.strip())
            self.refresh_side()

    def lookup_card(self):
        if not self.card:
            return
        try:
            opened = webbrowser.open(youdao_dictionary_url(self.card.term))
        except TranslationError as error:
            self.status.configure(text=str(error))
            return
        except (OSError, webbrowser.Error):
            opened = False
        if not opened:
            self.status.configure(text="无法打开浏览器。请检查 Windows 的默认浏览器设置。")

    def translate_card(self):
        card = self.card
        if not card or card.id in self.focus_pending:
            return
        request = object()
        self.focus_pending[card.id] = request
        self.refresh_side()
        config = self.translation_config
        self.jobs.put((("focus", (card, request)), lambda: self.run_translate(card.context, config, focus=card.term)))

    def request_current_translation(self, show=True):
        if not self.unit or not self.unit.text:
            self.status.configure(text="当前内容没有可翻译文字。")
            return
        sample = None
        if self.is_demo_unit():
            sample = DEMO_CN[self.index]
        if not show and sample is None and self.translation_config.provider != "ollama":
            return
        self.request_translation((self.document.key, self.index, self.translation_revision), show, sample)

    def is_demo_unit(self):
        return (
            self.document and self.document.path == self.demo_path and self.unit
            and self.index < min(len(self.demo_text), len(DEMO_CN))
            and self.unit.text == self.demo_text[self.index]
        )

    def request_selection_translation(self):
        chosen = self.selected_range() if self.unit else None
        if not chosen:
            self.status.configure(text="先拖选想翻译的英文。")
            return
        start, end = chosen
        identity = (self.document.key, self.index, self.translation_revision, start, end)
        self.request_translation(identity, True)

    def translation_source(self, identity):
        start, end = identity[-2:] if len(identity) == 5 else (0, len(self.unit.text))
        bounds = (start, *(offset for offset in self.unit.block_breaks if start < offset < end), end)
        parts = (" ".join(self.unit.readable_text(left, right).split()) for left, right in zip(bounds, bounds[1:]))
        return "\n\n".join(part for part in parts if part)

    def keyless_translation_limit(self, identity, source):
        if self.translation_config.provider != "mymemory":
            return None
        if self.document.is_pdf and len(identity) != 5:
            return "免费在线请在 PDF 中拖选短句。整页可用下方的有道翻译。"
        if "\n\n" in source:
            return "免费在线请在同一段内选短句。较长的选区可用下方的有道翻译。"
        if len(source.encode("utf-8")) > MYMEMORY_MAX_BYTES:
            return f"这段超过免费在线的 {MYMEMORY_MAX_BYTES} 字节上限，可用下方的有道翻译。"
        return None

    def request_translation(self, identity, show, sample=None):
        source = self.translation_source(identity)
        if not source.strip():
            self.status.configure(text="当前内容没有可翻译文字。")
            return
        self.translation_target = identity
        if sample is not None:
            self.translation_cache[identity] = (sample, None)
        elif error := self.keyless_translation_limit(identity, source):
            self.status.configure(text=error)
            self.translation_cache[identity] = ("", error)
        elif identity not in self.translation_pending and (
            identity not in self.translation_cache or (show and self.translation_cache[identity][1])
        ):
            self.translation_cache.pop(identity, None)
            self.translation_pending.add(identity)
            config = self.translation_config
            self.jobs.put((("unit", identity), lambda: self.run_translate(source, config, identity=identity)))
        if show:
            self.switch_side("cn")
        elif self.right_tab == "cn":
            self.refresh_side()

    def open_web_translation(self, identity):
        if self.unit is None or self.translation_target != identity:
            return
        if self.youdao and self.youdao[0] == identity:
            self.switch_side("cn")
            return
        self.discard_youdao()
        source = self.translation_source(identity)
        host = tk.Frame(self.side_youdao, bg=PAPER)
        host.pack(fill="both", expand=True)
        try:
            process = open_youdao_popup(source, self.library / "youdao-webview", parent_hwnd=host.winfo_id())
        except OSError as error:
            host.destroy()
            messagebox.showerror("有道翻译未打开", str(error), parent=self.root)
            return
        self.youdao = (identity, host, process)
        self.switch_side("cn")

    def discard_youdao(self):
        if self.youdao:
            _, host, _ = self.youdao
            self.youdao = None
            host.destroy()

    def close_web_translation(self):
        self.discard_youdao()
        self.refresh_side()

    def paint_translation(self, body):
        label(body, "中文译文", size=15, bold=True).pack(fill="x", pady=(3, 5))
        target = self.translation_target
        selected = target and len(target) == 5
        sample = not selected and self.is_demo_unit()
        place = "当前选区" if selected else (self.unit.label if self.unit else "当前阅读内容")
        service = "示例译文" if sample else PROVIDERS[self.translation_config.provider]
        label(body, f"{place}  ·  {service}",
              fg=MUTED, size=9).pack(fill="x", pady=(0, 10))
        if not target:
            caption = ("拖选英文短句并点击「翻译选区」，即可免费联网翻译。"
                       if self.translation_config.provider == "mymemory" else "点击「翻译当前处」查看译文。")
            label(body, caption, fg=MUTED, wraplength=270, justify="left").pack(fill="x")
            return
        result, error = self.translation_cache.get(target, ("", None))
        if target in self.translation_pending:
            label(body, "正在翻译当前内容…", fg=MUTED).pack(fill="x")
            button(body, "在右侧用有道翻译", lambda: self.open_web_translation(target)).pack(anchor="w", pady=9)
        elif error:
            if self.translation_config.provider == "dictionary":
                error = "当前使用离线词典。点击下方按钮，用有道翻译此处。"
            label(body, error, fg="#8e421d", justify="left", wraplength=275).pack(fill="x")
            button(body, "在右侧用有道翻译", lambda: self.open_web_translation(target),
                   kind="soft").pack(anchor="w", pady=(9, 3))
            if self.translation_config.provider != "dictionary" and not self.keyless_translation_limit(
                target, self.translation_source(target)
            ):
                button(body, "重试翻译", lambda: self.request_translation(target, True)).pack(anchor="w")
        elif result:
            scroll = ttk.Scrollbar(body, orient="vertical")
            scroll.pack(side="right", fill="y")
            text = tk.Text(body, font=widget_font(11), bg=PAPER, fg=INK, bd=0, highlightthickness=0,
                           padx=1, wrap="word", spacing3=9, yscrollcommand=scroll.set)
            text.insert("1.0", result)
            text.configure(state="disabled")
            scroll.configure(command=text.yview)
            text.pack(fill="both", expand=True)

    def run_translate(self, source, config, focus=None, *, identity=None):
        if focus or config.provider == "mymemory":
            # Online dictionary requests only depend on the selected term.
            request_text = focus if focus and config.provider != "ollama" else source
            return self.translate_cached(request_text, config, self.local_model, focus=focus).text
        parts = translation_parts(source, TRANSLATION_LIMITS.get(config.provider, 2700))
        translated = []
        for part in parts:
            if identity is not None and identity != self.translation_target:
                return None
            translated.append(self.translate_cached(part, config, self.local_model).text)
        return "\n\n".join(translated)

    def translation_worker(self):
        while (job := self.jobs.get()) is not None:
            key, action = job
            if key[0] == "unit" and key[1] != self.translation_target:
                self.events.put((("skipped", key[1]), "", None))
                continue
            if key[0] == "focus":
                card, request = key[1]
                if self.focus_pending.get(card.id) is not request:
                    continue
            try:
                result = action()
            except Exception as error:
                self.events.put((key, "", str(error)))
            else:
                if result is None and key[0] == "unit":
                    self.events.put((("skipped", key[1]), "", None))
                else:
                    self.events.put((key, result, None))

    def poll(self):
        if self.youdao and self.youdao[2].poll() is not None:
            self.discard_youdao()
            self.status.configure(text="有道翻译已退出，可重新打开。")
            self.refresh_side()
        while True:
            try:
                (kind, identity), result, error = self.events.get_nowait()
            except Empty:
                break
            if kind == "test":
                self.finish_connection_test(identity, result, error)
                continue
            if kind == "skipped":
                self.translation_pending.discard(identity)
                if identity == self.translation_target and self.unit:
                    self.request_translation(identity, False)
                continue
            if kind == "unit":
                self.translation_pending.discard(identity)
                if identity[2] == self.translation_revision:
                    self.translation_cache[identity] = (result, error)
                    if identity == self.translation_target and self.right_tab == "cn":
                        self.refresh_side()
                continue
            self.finish_focus_translation(*identity, result, error)
        self.poll_after = self.root.after(75, self.poll)

    def finish_connection_test(self, token, result, error):
        pending = self.connection_test
        if not pending or pending[0] is not token:
            return
        self.connection_test = None
        _, status, test_button = pending
        if error:
            status.configure(text=error, fg="#8e421d")
        else:
            status.configure(text=f"连接成功  ·  {result.text}", fg=ACCENT)
        test_button.configure(state="normal")

    def finish_focus_translation(self, original, request, result, error):
        if self.focus_pending.get(original.id) is not request:
            return
        del self.focus_pending[original.id]
        try:
            card = self.store.get_card(original.id)
        except KeyError:
            return
        if (card.doc_key, card.unit, card.start, card.end) != (
            original.doc_key, original.unit, original.start, original.end,
        ):
            return
        if not error and not card.meaning:
            card = self.store.update_meaning(card.id, result)
        if self.card and self.card.id == card.id:
            self.card = card
            if error:
                self.status.configure(text=error)
            self.refresh_side()
        if self.view == "cards" and not error:
            self.refresh_table()

    def refresh_count(self):
        total = len(group_cards(self.store.cards()))
        due = len(self.store.cards(due_only=True))
        self.counter.configure(text=f"{total} 张词卡  ·  {due} 次待复习")

    def card_location(self, card):
        if card.doc_key.startswith("external:"):
            source = self.store.get_source(card.id)
            if source:
                title = Path(source.source_path).name if source.source_path else source.window_title or source.source_app
                page = f" · 第 {source.page} 页" if source.page else ""
                return f"{title or card.title}{page}"
            return card.title
        unit = "页" if Path(card.path).suffix.lower() == ".pdf" else "段"
        return f"{card.title} · 第 {card.unit + 1} {unit}"

    def refresh_table(self, select_ids=None, *, fallback_index=None):
        selected = set(self.tree.selection() if select_ids is None else map(str, select_ids))
        focus = self.tree.focus()
        self.tree.delete(*self.tree.get_children())
        groups = group_cards(self.store.cards(exam=self.filter.get()))
        self.table_groups = {str(group.card.id): group for group in groups}
        visible = []
        for item, group in self.table_groups.items():
            summary = " ".join(group.meaning.split()) or "待补充"
            exams = "、".join(dict.fromkeys(card.exam for card in group.cards if card.exam))
            source = self.document_card(group) or group.card
            self.tree.insert("", "end", iid=item, values=(
                group.card.term, group.capture_count, summary, exams, self.card_location(source),
            ))
            if any(str(card.id) in selected for card in group.cards):
                visible.append(item)
        if not visible and groups and fallback_index is not None:
            visible = [str(groups[min(fallback_index, len(groups) - 1)].card.id)]
        if visible:
            item = focus if focus in visible else visible[0]
            self.tree.selection_set(*visible)
            self.tree.focus(item)
            self.tree.see(item)
        self.refresh_card_actions()

    @staticmethod
    def document_card(group):
        return next((card for card in group.cards if card.path and not card.doc_key.startswith("external:")), None)

    def selected_document_card(self):
        selected = self.tree.selection()
        group = self.table_groups.get(selected[0]) if len(selected) == 1 else None
        return self.document_card(group) if group else None

    def refresh_card_actions(self):
        selected = self.tree.selection()
        self.delete_button.configure(state="normal" if selected else "disabled")
        self.undo_button.configure(state="normal" if self.last_deleted else "disabled")
        self.jump_button.configure(state="normal" if self.selected_document_card() else "disabled")
        caption = f"{len(self.table_groups)} 张词卡" if self.table_groups else "当前筛选下没有词卡"
        if selected:
            caption += f"  ·  已选 {len(selected)} 张"
        if self.card_action:
            caption += f"  ·  {self.card_action}"
        self.list_info.configure(text=caption)

    def select_filtered_cards(self, event=None):
        items = self.tree.get_children()
        if items:
            self.tree.selection_set(*items)
            self.refresh_card_actions()
        return "break"

    def delete_selected_cards(self, event=None):
        selected = self.tree.selection()
        if self.view != "cards" or not selected:
            return "break"
        first = min(self.tree.index(item) for item in selected)
        card_ids = (card.id for item in selected for card in self.table_groups[item].cards)
        try:
            deleted = self.store.delete_cards(card_ids)
        except sqlite3.Error:
            self.card_action = "删除失败，请重试"
            self.refresh_card_actions()
            return "break"
        if deleted:
            self.last_deleted = deleted
            groups = group_cards(item.card for item in deleted)
            self.card_action = f"已删除 {len(groups)} 张，可撤销本批"
            self.sync_card_changes({item.card.id for item in deleted})
        self.refresh_table(fallback_index=first)
        self.tree.focus_set()
        return "break"

    def undo_deleted_cards(self, event=None):
        if self.view != "cards":
            return None
        if not self.last_deleted:
            return "break"
        try:
            restored = self.store.restore_cards(self.last_deleted)
        except sqlite3.Error:
            self.card_action = "撤销失败，请重试"
            self.refresh_card_actions()
            return "break"
        duplicates = len(self.last_deleted) - len(restored)
        self.last_deleted = ()
        groups = group_cards(self.store.get_card(card_id) for card_id in restored)
        self.card_action = f"已恢复 {len(groups)} 张"
        if duplicates:
            self.card_action += f"，{duplicates} 处已重新收藏"
        self.sync_card_changes()
        self.refresh_table(restored)
        self.tree.focus_set()
        return "break"

    def sync_card_changes(self, removed=()):
        for card_id in removed:
            self.focus_pending.pop(card_id, None)
        if self.card and self.card.id in removed:
            if self.selection == (self.card.start, self.card.end):
                self.selection = None
            self.card = None
            if self.jump_after is not None:
                self.root.after_cancel(self.jump_after)
                self.jump_after = None
            self.refresh_side()
        if self.review_card and self.review_card.id in removed:
            self.review_card = None
            self.review_revealed = False
        if self.document:
            self.page_cards = [card for card in self.store.cards(doc_key=self.document.key) if card.unit == self.index]
            self.refresh_marks()
        self.refresh_count()

    def jump_selected(self):
        card = self.selected_document_card()
        if card:
            self.jump_to(card)

    def jump_to(self, card):
        if not card.path or card.doc_key.startswith("external:"):
            return
        if not self.document or self.document.key != card.doc_key:
            if not self.open_path(card.path, requested_key=card.doc_key, unit_index=card.unit):
                return
        else:
            self.switch_view("reader")
            self.show_unit(card.unit)
        self.card = card
        self.selection = (card.start, card.end)
        self.switch_side("word")
        self.refresh_marks()
        if self.jump_after is not None:
            self.root.after_cancel(self.jump_after)
        self.jump_after = self.root.after(150, lambda: self.scroll_to_card(card))

    def scroll_to_card(self, card):
        self.jump_after = None
        if not self.document or self.document.key != card.doc_key or self.index != card.unit:
            return
        if self.use_canvas() and self.pdf_geometry:
            word = next((item for item in self.unit.words if item.end > card.start and item.start < card.end), None)
            if word:
                _, _, left, top, sx, sy = self.pdf_geometry
                height = top + self.pdf_photo.height() + 17
                target = top + word.box[1] * sy - 45
                self.canvas.yview_moveto(max(0, target / height))
                view_left = self.canvas.canvasx(0)
                view_width = self.canvas.winfo_width()
                word_left = left + word.box[0] * sx
                if word_left < view_left or left + word.box[2] * sx > view_left + view_width:
                    width = max(view_width, left + self.pdf_photo.width() + 16)
                    self.canvas.xview_moveto((word_left - 45) / width)
        elif not self.use_canvas():
            self.text.see(self.text_index(card.start))

    def show_review(self, keep_card=False):
        items = self.store.cards(exam=self.exam.get(), due_only=True)
        self.review_info.configure(text=f"{self.exam.get()}  ·  {len(items)} 张到期词卡")
        if not keep_card:
            self.review_card = items[0] if items else None
            self.review_revealed = False
        for child in self.review_panel.winfo_children():
            child.destroy()
        body = tk.Frame(self.review_panel, bg=PAPER)
        body.pack(fill="x", padx=26, pady=24)
        card = self.review_card
        if not card:
            label(body, "当前没有到期词卡", size=16, bold=True).pack(fill="x", pady=(0, 12))
            button(body, "返回阅读", lambda: self.switch_view("reader"), kind="soft").pack(anchor="w")
            return
        label(body, "根据原句回忆单词", size=10, bold=True, fg=ACCENT).pack(fill="x")
        prompt = label(body, card.cloze, justify="left", wraplength=720)
        prompt.configure(font=("Georgia", 19))
        prompt.pack(fill="x", pady=(10, 17))
        if card.meaning:
            label(body, f"提示  {card.meaning}", fg=MUTED, justify="left", wraplength=690).pack(fill="x", pady=(0, 12))
        if self.review_revealed:
            label(body, card.term, size=18, bold=True).pack(fill="x", pady=(2, 12))
            actions = tk.Frame(body, bg=PAPER)
            actions.pack(fill="x")
            button(actions, "想起来了", lambda: self.grade(True), kind="primary").pack(side="left")
            button(actions, "还要复习", lambda: self.grade(False), kind="soft").pack(side="left", padx=7)
            if card.path and not card.doc_key.startswith("external:"):
                button(actions, "查看原文", lambda: self.jump_to(card)).pack(side="left", padx=7)
        else:
            button(body, "揭晓答案", self.reveal, kind="primary").pack(anchor="w")

    def reveal(self):
        self.review_revealed = True
        self.show_review(keep_card=True)

    def grade(self, remembered):
        self.store.review(self.review_card.id, remembered)
        self.refresh_count()
        self.show_review()

    def close(self):
        self.discard_youdao()
        for timer in (self.poll_after, self.render_after, self.jump_after):
            if timer is not None:
                self.root.after_cancel(timer)
        self.jobs.put(None)
        self.local_model.close()
        if self.document:
            self.document.close()
        self.lexicon.close()
        self.store.close()
        self.root.destroy()


def create_default_shortcut(executable):
    try:
        ensure_desktop_shortcut(executable)
    except OSError:
        # Desktop access is optional for running the reader.
        pass


def main():
    root = tk.Tk()
    try:
        app = App(root, sys.argv[1] if len(sys.argv) > 1 else None)
    except (OSError, sqlite3.Error) as error:
        root.withdraw()
        messagebox.showerror(
            "无法打开英语拾词资料库",
            f"请确认资料目录和文件可读写。\n{library_directory()}\n\n{error}",
            parent=root,
        )
        root.destroy()
        return
    if sys.platform == "win32" and getattr(sys, "frozen", False) and not os.environ.get("ENGLISH_PICK_DATA"):
        executable = Path(sys.executable).resolve()
        if app.library != executable.parent / PORTABLE_DATA_NAME:
            Thread(target=create_default_shortcut, args=(executable,), daemon=True).start()
    root.mainloop()


if __name__ == "__main__":
    main()
