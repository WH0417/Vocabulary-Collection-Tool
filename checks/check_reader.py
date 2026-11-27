"""Run reader regression checks with python -B checks/check_reader.py.

The genuine Word 97-SR2 sample is Apache POI's test-data/document/simple.doc.
Source: https://github.com/apache/poi/blob/trunk/test-data/document/simple.doc
See POI-LICENSE.txt and POI-NOTICE.txt for its license and attribution.
"""

import io
import sys
import tempfile
from pathlib import Path
from zipfile import ZipFile

import pymupdf
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from reader import DocumentError, open_document


def write_docx(path, first="Context matters."):
    with ZipFile(path, "w") as archive:
        archive.writestr(
            "[Content_Types].xml",
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument'
            '.wordprocessingml.document.main+xml"/></Types>',
        )
        archive.writestr(
            "_rels/.rels",
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Target="word/document.xml" Type="http://schemas.openxmlformats.org/'
            'officeDocument/2006/relationships/officeDocument"/></Relationships>',
        )
        archive.writestr(
            "word/document.xml",
            f'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            f'<w:body><w:p><w:r><w:t>{first}</w:t></w:r><w:del><w:r><w:delText>deleted</w:delText>'
            '</w:r></w:del></w:p><w:p/><w:tbl><w:tr><w:tc><w:p><w:r><w:t>Practice</w:t>'
            '<w:tab/><w:t>again.</w:t></w:r></w:p></w:tc></w:tr></w:tbl></w:body></w:document>',
        )


def expect_error(path, fragment):
    try:
        open_document(path)
    except DocumentError as error:
        assert fragment in str(error), str(error)
        return
    raise AssertionError(f"Expected a document error for {path.name}")


def check_pdf(temporary):
    path = temporary / "英语原页.pdf"
    encrypted = temporary / "encrypted.pdf"
    with pymupdf.open() as source:
        portrait = source.new_page(width=360, height=480)
        portrait.insert_text((60, 80), "Read for ability/effort. 12Practice time-tested Don't.")
        rotated = source.new_page(width=360, height=480)
        rotated.insert_text((85, 130), "Rotated Ability/Effort.")
        rotated.set_cropbox(pymupdf.Rect(25, 30, 330, 440))
        rotated.set_rotation(90)
        image_only = source.new_page(width=360, height=480)
        raster = Image.new("RGB", (5, 5), "blue")
        buffer = io.BytesIO()
        raster.save(buffer, format="PNG")
        image_only.insert_image(pymupdf.Rect(20, 20, 160, 100), stream=buffer.getvalue())
        source.save(path)
        source.save(encrypted, encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="exam", owner_pw="owner")

    original = path.read_bytes()
    doc = open_document(path)
    try:
        assert doc.is_pdf and len(doc.units) == 3
        assert doc.units[0].text == "Read for ability/effort. 12Practice time-tested Don't."
        assert doc.units[1].text == "Rotated Ability/Effort."
        assert doc.units[2].text == "" and doc.units[2].words == ()
        assert doc.units[1].width > doc.units[1].height
        assert [doc.units[0].text[word.start:word.end] for word in doc.units[0].words] == [
            "Read", "for", "ability", "effort", "Practice", "time-tested", "Don't"
        ]
        for index, expected in [(0, ("ability", "effort")), (1, ("Ability", "Effort"))]:
            unit = doc.units[index]
            pair = [word for word in unit.words if unit.text[word.start:word.end] in expected]
            assert [unit.text[word.start:word.end] for word in pair] == list(expected)
            # The slash separates the boxes along the actual baseline, even after 90° rotation.
            assert pair[0].box[index + 2] < pair[1].box[index], pair
            with Image.open(io.BytesIO(doc.render_page(index, 720))) as page:
                scale_x, scale_y = page.width / unit.width, page.height / unit.height
                for word in pair:
                    x0, y0, x1, y1 = word.box
                    assert 0 <= x0 < x1 <= unit.width and 0 <= y0 < y1 <= unit.height, word.box
                    word_pixels = page.crop(
                        (round(x0 * scale_x), round(y0 * scale_y), round(x1 * scale_x), round(y1 * scale_y))
                    )
                    assert word_pixels.convert("L").getextrema()[0] < 50, "Word bounds missed rendered text"
        assert doc.render_page(2, 640).startswith(b"\x89PNG")
    finally:
        doc.close()
    assert path.read_bytes() == original
    expect_error(encrypted, "密码保护")


def check_word(temporary):
    path = temporary / "阅读测试.docx"
    write_docx(path)
    original = path.read_bytes()
    first = open_document(path)
    assert not first.is_pdf
    assert [unit.label for unit in first.units] == ["第 1 段", "第 2 段"]
    assert [unit.text for unit in first.units] == ["Context matters.", "Practice\tagain."]
    assert open_document(path).key == first.key
    assert path.read_bytes() == original
    write_docx(path, "New version.")
    assert open_document(path).key != first.key

    legacy = Path(__file__).with_name("poi-simple.doc")
    original = legacy.read_bytes()
    doc = open_document(legacy)
    assert [unit.text for unit in doc.units] == ["This is a simple file created with Word 97-SR2."]
    assert legacy.read_bytes() == original


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="readword-") as directory:
        temporary = Path(directory)
        check_pdf(temporary)
        check_word(temporary)
        broken = temporary / "broken.pdf"
        broken.write_text("not a PDF", encoding="utf-8")
        expect_error(broken, "无法打开")
    print("PASS: PDF word and compound coordinates, scanned page, encrypted/corrupt PDF, DOCX table, Word 97 DOC, stable versioning.")
