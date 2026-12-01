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


def check_pdf_glued_words(temporary):
    path = temporary / "glued.pdf"
    joined = "Inrecentyears theabilityto thisisanexample intheclassroom something time-tested Honeymark."
    with pymupdf.open() as source:
        for rotation in (0, 90):
            page = source.new_page(width=595, height=842)
            page.insert_text((65, 105), joined)
            page.insert_text((65, 150), "Zorx", fontsize=12)
            after_zorx = 65 + pymupdf.get_text_length("Zorx", fontsize=12)
            # The deliberate gap is below MuPDF's automatic space threshold at this size.
            page.insert_text((after_zorx + 1.4, 150), "quend", fontsize=12)
            if rotation:
                page.set_cropbox(pymupdf.Rect(20, 10, 570, 810))
                page.set_rotation(rotation)
        source.save(path)
    original = path.read_bytes()
    doc = open_document(path)
    try:
        for index, unit in enumerate(doc.units):
            assert unit.text == joined + "\nZorxquend"
            assert unit.readable_text() == (
                "In recent years the ability to this is an example in the classroom "
                "something time-tested Honeymark.\nZorx quend"
            )
            assert [unit.text[word.start:word.end] for word in unit.words] == [
                "In", "recent", "years", "the", "ability", "to", "this", "is", "an", "example",
                "in", "the", "classroom", "something", "time-tested", "Honeymark", "Zorx", "quend",
            ]
            ability_start = unit.text.index("ability")
            the_start = ability_start - len("the")
            to_edge = ability_start + len("ability")
            assert unit.readable_text(the_start, to_edge + 2) == "the ability to"
            assert unit.readable_text(ability_start, to_edge) == "ability"
            assert unit.readable_text(the_start, ability_start) == "the"
            assert unit.readable_text(to_edge, to_edge) == ""
            something_start = unit.text.index("something")
            assert not any(something_start < offset < something_start + len("something")
                           for offset in unit.inferred_spaces)
            assert sorted(set(unit.inferred_spaces)) == list(unit.inferred_spaces)
            first, second = unit.words[-2:]
            assert first.end == second.start and first.box[index + 2] < second.box[index]
        reopened = open_document(path)
        try:
            assert reopened.key == doc.key
            assert reopened.units[0].inferred_spaces == doc.units[0].inferred_spaces
        finally:
            reopened.close()
    finally:
        doc.close()
    assert path.read_bytes() == original


def check_word(temporary):
    path = temporary / "阅读测试.docx"
    write_docx(path)
    original = path.read_bytes()
    first = open_document(path)
    assert not first.is_pdf
    assert [unit.label for unit in first.units] == ["第 1 段", "第 2 段"]
    assert [unit.text for unit in first.units] == ["Context matters.", "Practice\tagain."]
    assert first.units[1].readable_text() == "Practice\tagain."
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
        check_pdf_glued_words(temporary)
        check_word(temporary)
        broken = temporary / "broken.pdf"
        broken.write_text("not a PDF", encoding="utf-8")
        expect_error(broken, "无法打开")
    print("PASS: PDF word coordinates and repaired spacing, scanned/encrypted/corrupt PDF, DOCX table, Word 97 DOC, stable versioning.")
