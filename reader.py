"""Read-only source documents and stable positions for the desktop reader."""

from __future__ import annotations

import hashlib
import os
import re
import sys
from collections import OrderedDict
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from itertools import groupby
from pathlib import Path
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile
from zlib import error as DecompressionError


class DocumentError(Exception):
    """A document cannot be read or displayed."""


@dataclass(frozen=True, slots=True)
class PdfWord:
    start: int
    end: int
    box: tuple[float, float, float, float]


@dataclass(frozen=True, slots=True)
class Unit:
    label: str
    text: str
    words: tuple[PdfWord, ...] = ()
    width: float = 0
    height: float = 0
    block_breaks: tuple[int, ...] = ()


class _PdfPages(Sequence[Unit]):
    def __init__(self, pdf):
        self._pdf = pdf
        self._page_count = len(pdf)
        self._recent: OrderedDict[int, Unit] = OrderedDict()

    def __len__(self) -> int:
        return self._page_count

    def __getitem__(self, index: int | slice) -> Unit | tuple[Unit, ...]:
        indexes = range(self._page_count)
        if isinstance(index, slice):
            return tuple(self[i] for i in indexes[index])
        index = indexes[index]
        if index not in self._recent:
            try:
                self._recent[index] = _read_page(self._pdf[index], index)
            except (RuntimeError, ValueError) as error:
                raise DocumentError(f"无法读取 PDF 第 {index + 1} 页。") from error
            if len(self._recent) > 8:
                self._recent.popitem(last=False)
        self._recent.move_to_end(index)
        return self._recent[index]


@dataclass(slots=True)
class Document:
    path: Path
    key: str
    units: Sequence[Unit]
    _pdf: object | None = None

    @property
    def title(self) -> str:
        return self.path.name

    @property
    def is_pdf(self) -> bool:
        return self.path.suffix.lower() == ".pdf"

    def render_page(self, index: int, pixel_width: int) -> bytes:
        """Return a PNG in the displayed page orientation."""
        if self._pdf is None:
            raise DocumentError("当前文档没有可渲染的 PDF 页面。")
        import pymupdf

        try:
            page = self._pdf[index]
            width, height = page.rect.width, page.rect.height
            if not width or not height:
                raise DocumentError("此 PDF 页的尺寸无效。")
            scale = min(max(1, pixel_width) / width, 4096 / max(width, height))
            return page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False).tobytes("png")
        except (RuntimeError, ValueError) as error:
            raise DocumentError(f"无法显示 PDF 第 {index + 1} 页。") from error

    def close(self) -> None:
        if self._pdf is not None:
            self._pdf.close()
            self._pdf = None


_ENGLISH_WORD_RE = re.compile(r"[A-Za-z]+(?:[’'-][A-Za-z]+)*")


def _pdf_character_words(text_page):
    words = {}
    for block in text_page.extractRAWDICT()["blocks"]:
        for line_index, line in enumerate(block.get("lines", ())):
            chars = (char for span in line["spans"] for char in span["chars"])
            tokens = (tuple(group) for is_space, group in groupby(chars, lambda char: char["c"].isspace())
                      if not is_space)
            for word_index, token in enumerate(tokens):
                words[block["number"], line_index, word_index] = token
    return words


def _read_page(page, index: int) -> Unit:
    import pymupdf

    parts = []
    words = []
    block_breaks = []
    previous_line = None
    offset = 0
    rotation = page.rotation_matrix
    text_page = page.get_textpage(flags=pymupdf.TEXTFLAGS_WORDS)
    character_words = None
    for x0, y0, x1, y1, word, block, line, word_index in page.get_text(
        "words", sort=True, textpage=text_page
    ):
        if not word:
            continue
        if previous_line is not None:
            if previous_line[0] != block:
                block_breaks.append(offset)
            separator = "\n" if previous_line != (block, line) else " "
            parts.append(separator)
            offset += len(separator)
        parts.append(word)
        matches = list(_ENGLISH_WORD_RE.finditer(word))
        if not matches or (len(matches) == 1 and matches[0].group() == word):
            bounds = pymupdf.Rect(x0, y0, x1, y1) * rotation
            words.append(PdfWord(offset, offset + len(word), tuple(bounds)))
        else:
            if character_words is None:
                character_words = _pdf_character_words(text_page)
            chars = character_words.get((block, line, word_index), ())
            if "".join(char["c"] for char in chars) == word and len(chars) == len(word):
                for match in matches:
                    bounds = pymupdf.Rect()
                    for char in chars[match.start():match.end()]:
                        bounds |= pymupdf.Rect(char["bbox"])
                    words.append(PdfWord(offset + match.start(), offset + match.end(), tuple(bounds * rotation)))
            elif len(matches) == 1:
                match = matches[0]
                bounds = pymupdf.Rect(x0, y0, x1, y1) * rotation
                words.append(PdfWord(offset + match.start(), offset + match.end(), tuple(bounds)))
        offset += len(word)
        previous_line = block, line
    return Unit(
        f"第 {index + 1} 页", "".join(parts), tuple(words), page.rect.width, page.rect.height, tuple(block_breaks)
    )


_WORD_NAMESPACES = (
    "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
    "http://purl.oclc.org/ooxml/wordprocessingml/main",
)


def _paragraph_text(node: ElementTree.Element, prefix: str) -> Iterator[str]:
    for child in node:
        if child.tag in {prefix + "p", prefix + "del", prefix + "moveFrom"}:
            continue
        if child.tag == prefix + "t":
            yield child.text or ""
        elif child.tag in {prefix + "tab", prefix + "ptab"}:
            yield "\t"
        elif child.tag == prefix + "br" or child.tag == prefix + "cr":
            yield "\n"
        elif child.tag == prefix + "noBreakHyphen":
            yield "\u2011"
        elif child.tag == prefix + "softHyphen":
            yield "\u00ad"
        else:
            yield from _paragraph_text(child, prefix)


def _visible_paragraphs(node: ElementTree.Element, prefix: str) -> Iterator[str]:
    if node.tag in {prefix + "del", prefix + "moveFrom"}:
        return
    if node.tag == prefix + "p":
        yield "".join(_paragraph_text(node, prefix))
    for child in node:
        yield from _visible_paragraphs(child, prefix)


def _read_docx(data: bytes) -> Iterator[str]:
    from io import BytesIO

    if data.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        raise DocumentError("无法打开此 DOCX。文件可能受密码保护，或其扩展名与实际格式不同。")
    try:
        with ZipFile(BytesIO(data)) as archive:
            content = archive.getinfo("word/document.xml")
            if content.file_size > 64 * 1024 * 1024:
                raise DocumentError("DOCX 正文超过 64 MB。请另存较小的文档后再打开。")
            xml = archive.read(content)
        if b"<!DOCTYPE" in xml.replace(b"\x00", b"").upper():
            raise DocumentError("此 DOCX 包含不受支持的 XML 文档类型。")
        main = ElementTree.fromstring(xml)
    except (BadZipFile, KeyError, ElementTree.ParseError, RuntimeError, DecompressionError) as error:
        raise DocumentError("无法打开此 DOCX。文件可能已损坏或缺少 Word 正文。") from error
    for namespace in _WORD_NAMESPACES:
        prefix = "{" + namespace + "}"
        body = main.find(prefix + "body")
        if body is not None:
            yield from _visible_paragraphs(body, prefix)
            return
    raise DocumentError("此 DOCX 中没有可读取的 Word 正文。")


def _read_doc(data: bytes) -> Iterator[str]:
    try:
        try:
            from legacy_doc import LegacyDocError, extract_text
        except ModuleNotFoundError as error:
            if error.name != "legacy_doc":
                raise
            wheel = Path(__file__).resolve().parent / "vendor" / "legacy_doc-0.2.1-py3-none-any.whl"
            if not wheel.is_file():
                raise
            sys.path.insert(0, str(wheel))
            try:
                from legacy_doc import LegacyDocError, extract_text
            finally:
                sys.path.remove(str(wheel))
    except ImportError as error:
        raise DocumentError("缺少旧版 Word 解码器。请重新安装应用，或将此文件另存为 DOCX。") from error
    try:
        result = extract_text(data)
    except LegacyDocError as error:
        message = str(error).casefold()
        if "encrypt" in message or "obfuscat" in message:
            raise DocumentError("此 DOC 受密码保护。请在 Word 中解密后重新打开。") from error
        if "limit" in message:
            raise DocumentError("此 DOC 超过旧版 Word 解码器的大小上限。请另存较小的 DOCX。") from error
        raise DocumentError("无法读取此 Word 97–2003 DOC。请确认文件格式，或另存为 DOCX。") from error
    yield from result.text.splitlines()


def _open_pdf(data: bytes, source: Path, key: str) -> Document:
    try:
        import pymupdf
    except ImportError as error:
        raise DocumentError("缺少 PDF 解码器。请重新安装应用。") from error
    try:
        pdf = pymupdf.open(stream=data, filetype="pdf")
    except (RuntimeError, ValueError) as error:
        raise DocumentError("无法打开此 PDF。文件可能已损坏。") from error
    if pdf.needs_pass:
        pdf.close()
        raise DocumentError("此 PDF 受密码保护。请打开无密码副本。")
    if not len(pdf):
        pdf.close()
        raise DocumentError("此 PDF 中没有页面。")
    return Document(source, key, _PdfPages(pdf), pdf)


def open_document(path: str | Path) -> Document:
    """Open a snapshot without changing the original file."""
    try:
        source = Path(path).expanduser().resolve(strict=True)
        suffix = source.suffix.lower()
        if suffix not in {".pdf", ".doc", ".docx"}:
            raise DocumentError("请选择 PDF、DOC 或 DOCX 文件。")
        data = source.read_bytes()
    except OSError as error:
        raise DocumentError("无法打开该文件。请确认文件仍在原位置，并且有读取权限。") from error
    digest = hashlib.sha256(data).hexdigest()
    identity = f"{os.path.normcase(str(source))}\0{digest}"
    key = hashlib.sha256(identity.encode("utf-8", errors="surrogatepass")).hexdigest()
    if suffix == ".pdf":
        return _open_pdf(data, source, key)
    paragraphs = _read_docx(data) if suffix == ".docx" else _read_doc(data)
    try:
        texts = [clean for paragraph in paragraphs if (clean := paragraph.strip())]
    except RecursionError as error:
        raise DocumentError("此 Word 文档的正文结构过于复杂，无法在应用中显示。") from error
    if not texts:
        raise DocumentError("此 Word 文档中没有可选择的正文。图片中的文字目前无法取词。")
    units = tuple(Unit(f"第 {index} 段", paragraph) for index, paragraph in enumerate(texts, 1))
    return Document(source, key, units)
