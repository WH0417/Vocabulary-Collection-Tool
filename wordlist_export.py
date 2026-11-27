"""Render a two-column vocabulary list using self-contained file formats."""

from __future__ import annotations

import csv
import html
from itertools import chain
from pathlib import Path
import re
import unicodedata
from xml.etree import ElementTree as ET
from zipfile import ZIP_DEFLATED, ZipFile

import pymupdf


CSV_HEADERS = ("词形", "释义")
WordRows = list[tuple[str, str]]
_LEADING_WHITESPACE = " \t\r\n\v\f\ufeff\u200b\u200c\u200d"
_LINE_BREAK = re.compile(r"\r\n?|\n")
_INVALID_XML = re.compile(r"[^\x09\x0A\x0D\x20-\uD7FF\uE000-\uFFFD\U00010000-\U0010FFFF]")
_HEADER_FILL = "E6EFF9"
_ALTERNATE_FILL = "F6F8FB"
_GRID_COLOR = "D1DAE6"
_INK_COLOR = "1B2E49"


def _spreadsheet_text(value: str) -> str:
    folded = unicodedata.normalize("NFKC", value).lstrip(_LEADING_WHITESPACE)
    if value.startswith(("\t", "\r", "\n")) or folded.startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def write_csv(path: Path, rows: WordRows) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(CSV_HEADERS)
        writer.writerows((_spreadsheet_text(term), _spreadsheet_text(meaning)) for term, meaning in rows)


def _markdown_cell(value: str) -> str:
    escaped = html.escape(value, quote=False)
    escaped = re.sub(r"([\\|\x60*_\[\]~!$])", r"\\\1", escaped)
    return _LINE_BREAK.sub("<br>", escaped)


def write_markdown(path: Path, rows: WordRows) -> None:
    with path.open("w", encoding="utf-8", newline="\n") as stream:
        stream.write(f"| {CSV_HEADERS[0]} | {CSV_HEADERS[1]} |\n| :--- | :--- |\n")
        for term, meaning in rows:
            stream.write(f"| {_markdown_cell(term)} | {_markdown_cell(meaning)} |\n")


_WORD_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_CONTENT_TYPES = """<?xml version="1.0" encoding="UTF-8"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="xml" ContentType="application/xml"/>
  <Override PartName="/word/document.xml"
    ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
</Types>"""
_WORD_RELATIONSHIPS = """<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Target="word/document.xml"
    Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument"/>
</Relationships>"""
_WORD_PAGE_WIDTH = 11906
_WORD_PAGE_HEIGHT = 16838
_WORD_MARGIN = 1040
_WORD_TABLE_WIDTH = _WORD_PAGE_WIDTH - 2 * _WORD_MARGIN
_WORD_TERM_WIDTH = _WORD_TABLE_WIDTH * 3 // 10
_WORD_COLUMNS = (_WORD_TERM_WIDTH, _WORD_TABLE_WIDTH - _WORD_TERM_WIDTH)


def _word(parent: ET.Element, tag: str, **attributes: str) -> ET.Element:
    return ET.SubElement(parent, f"w:{tag}", {f"w:{key}": value for key, value in attributes.items()})


def _word_cell(row: ET.Element, text: str, width: int, shade: str, header: bool) -> None:
    cell = _word(row, "tc")
    properties = _word(cell, "tcPr")
    _word(properties, "tcW", w=str(width), type="dxa")
    _word(properties, "shd", val="clear", color="auto", fill=shade)
    _word(properties, "vAlign", val="top")
    paragraph = _word(cell, "p")
    paragraph_properties = _word(paragraph, "pPr")
    _word(paragraph_properties, "spacing", before="0", after="0", line="290", lineRule="auto")
    run = _word(paragraph, "r")
    run_properties = _word(run, "rPr")
    _word(run_properties, "rFonts", ascii="Calibri", hAnsi="Calibri", eastAsia="Microsoft YaHei")
    if header:
        _word(run_properties, "b")
    _word(run_properties, "color", val=_INK_COLOR)
    _word(run_properties, "sz", val="22")
    _word(run_properties, "szCs", val="22")
    for line_number, line in enumerate(_LINE_BREAK.split(_INVALID_XML.sub("", text))):
        if line_number:
            _word(run, "br")
        for part_number, part in enumerate(line.split("\t")):
            if part_number:
                _word(run, "tab")
            ET.SubElement(run, "w:t", {"xml:space": "preserve"}).text = part


def write_word(path: Path, rows: WordRows) -> None:
    document = ET.Element("w:document", {"xmlns:w": _WORD_NS})
    body = _word(document, "body")
    table = _word(body, "tbl")
    properties = _word(table, "tblPr")
    _word(properties, "tblW", w=str(_WORD_TABLE_WIDTH), type="dxa")
    borders = _word(properties, "tblBorders")
    for side in ("top", "left", "bottom", "right", "insideH", "insideV"):
        _word(borders, side, val="single", sz="4", color=_GRID_COLOR)
    _word(properties, "tblLayout", type="fixed")
    margins = _word(properties, "tblCellMar")
    for side, size in (("top", "150"), ("left", "200"), ("bottom", "150"), ("right", "200")):
        _word(margins, side, w=size, type="dxa")
    grid = _word(table, "tblGrid")
    for width in _WORD_COLUMNS:
        _word(grid, "gridCol", w=str(width))
    for index, values in enumerate(chain((CSV_HEADERS,), rows)):
        row = _word(table, "tr")
        row_properties = _word(row, "trPr")
        # Word starts an oversized row on a fresh page and flows it onto later pages.
        _word(row_properties, "cantSplit")
        if index == 0:
            _word(row_properties, "tblHeader")
        shade = _HEADER_FILL if index == 0 else ("FFFFFF" if index % 2 else _ALTERNATE_FILL)
        for text, width in zip(values, _WORD_COLUMNS):
            _word_cell(row, text, width, shade, index == 0)
    section = _word(body, "sectPr")
    _word(section, "pgSz", w=str(_WORD_PAGE_WIDTH), h=str(_WORD_PAGE_HEIGHT))
    margin = str(_WORD_MARGIN)
    _word(section, "pgMar", top=margin, right=margin, bottom=margin, left=margin,
          header="560", footer="560", gutter="0")
    with ZipFile(path, "w", ZIP_DEFLATED) as package:
        package.writestr("[Content_Types].xml", _CONTENT_TYPES)
        package.writestr("_rels/.rels", _WORD_RELATIONSHIPS)
        package.writestr("word/document.xml", ET.tostring(document, encoding="utf-8", xml_declaration=True))


_PDF_MARGIN = 52
_PDF_X_PADDING = 10
_PDF_Y_PADDING = 8
_PDF_FONT_SIZE = 11
_PDF_LINE_HEIGHT = 16


def _pdf_color(hex_color: str) -> tuple[float, ...]:
    return tuple(int(hex_color[index:index + 2], 16) / 255 for index in (0, 2, 4))


def _pdf_lines(text: str, width: float, font: pymupdf.Font) -> list[str]:
    lines = []
    for original in _LINE_BREAK.split(_INVALID_XML.sub("", text)):
        line = original.expandtabs(4)
        if not line:
            lines.append("")
            continue
        lengths = font.char_lengths(line, fontsize=_PDF_FONT_SIZE)
        start = 0
        while start < len(line):
            end = start
            used = 0
            while end < len(line) and used + lengths[end] <= width:
                used += lengths[end]
                end += 1
            if end == start:
                end += 1
            if end < len(line) and line[end - 1:end + 1].isascii() and line[end - 1:end + 1].isalnum():
                space = line.rfind(" ", start + 1, end)
                if space > start:
                    end = space + 1
            lines.append(line[start:end])
            start = end
    return lines


def _pdf_row(
    page: pymupdf.Page, writer: pymupdf.TextWriter, font: pymupdf.Font, y: float,
    columns: tuple[float, float, float], cells: tuple[list[str], list[str]], shade: str,
) -> float:
    left, middle, right = columns
    height = 2 * _PDF_Y_PADDING + max(map(len, cells)) * _PDF_LINE_HEIGHT
    bottom = y + height
    border = _pdf_color(_GRID_COLOR)
    page.draw_rect(pymupdf.Rect(left, y, right, bottom), color=border, fill=_pdf_color(shade), width=0.5)
    page.draw_line((middle, y), (middle, bottom), color=border, width=0.5)
    for x, lines in zip((left, middle), cells):
        for index, line in enumerate(lines):
            if line:
                baseline = y + _PDF_Y_PADDING + 12 + index * _PDF_LINE_HEIGHT
                writer.append((x + _PDF_X_PADDING, baseline), line, font=font, fontsize=_PDF_FONT_SIZE)
    return bottom


def _new_pdf_page(
    document: pymupdf.Document, font: pymupdf.Font,
) -> tuple[pymupdf.Page, pymupdf.TextWriter, tuple[float, float, float], float]:
    width, height = pymupdf.paper_size("a4")
    page = document.new_page(width=width, height=height)
    writer = pymupdf.TextWriter(page.rect)
    table_width = width - 2 * _PDF_MARGIN
    columns = (_PDF_MARGIN, _PDF_MARGIN + 0.30 * table_width, width - _PDF_MARGIN)
    y = _pdf_row(page, writer, font, _PDF_MARGIN, columns, ([CSV_HEADERS[0]], [CSV_HEADERS[1]]), _HEADER_FILL)
    return page, writer, columns, y


def write_pdf(path: Path, rows: WordRows) -> None:
    font = pymupdf.Font("china-s")
    ink = _pdf_color(_INK_COLOR)
    with pymupdf.open() as document:
        page, writer, columns, y = _new_pdf_page(document, font)
        left, middle, right = columns
        bottom = page.rect.height - _PDF_MARGIN
        full_page_lines = int((bottom - y - 2 * _PDF_Y_PADDING) // _PDF_LINE_HEIGHT)
        for index, (term, meaning) in enumerate(rows):
            words = _pdf_lines(term, middle - left - 2 * _PDF_X_PADDING, font)
            definitions = _pdf_lines(meaning, right - middle - 2 * _PDF_X_PADDING, font)
            line_count = max(len(words), len(definitions))
            shade = "FFFFFF" if index % 2 == 0 else _ALTERNATE_FILL
            start = 0
            while start < line_count:
                available = int((bottom - y - 2 * _PDF_Y_PADDING) // _PDF_LINE_HEIGHT)
                if available < 1 or (available < line_count <= full_page_lines):
                    writer.write_text(page, color=ink)
                    page, writer, columns, y = _new_pdf_page(document, font)
                    available = full_page_lines
                end = min(line_count, start + available)
                y = _pdf_row(page, writer, font, y, columns, (words[start:end], definitions[start:end]), shade)
                start = end
        writer.write_text(page, color=ink)
        document.subset_fonts()
        document.save(path, garbage=4, deflate=True)


WORDLIST_WRITERS = {
    ".csv": write_csv,
    ".md": write_markdown,
    ".pdf": write_pdf,
    ".docx": write_word,
}
