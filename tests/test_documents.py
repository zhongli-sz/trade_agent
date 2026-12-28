from io import BytesIO

import pytest
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from qtrade_agent.service.documents import extract


def resume_pdf(*, scanned_page=False, encrypted=False):
    pdf = PdfWriter()
    page = pdf.add_blank_page(width=600, height=800)
    font = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }
    )
    page[NameObject("/Resources")][NameObject("/Font")] = DictionaryObject(
        {NameObject("/F1"): font}
    )
    stream = DecodedStreamObject()
    stream.set_data(b"BT /F1 12 Tf 50 740 Td (Python, SQL and Redis) Tj ET")
    page[NameObject("/Contents")] = stream
    if scanned_page:
        page = pdf.add_blank_page(width=600, height=800)
        stream = DecodedStreamObject()
        stream.set_data(b"0 0 20 20 re f")
        page[NameObject("/Contents")] = stream
    if encrypted:
        pdf.encrypt("sample")
    data = BytesIO()
    pdf.write(data)
    return data.getvalue()


def test_mixed_pdf_only_recognizes_pages_without_text(monkeypatch):
    calls = []

    def recognize(data, index):
        calls.append(index)
        return "项目经历"

    monkeypatch.setattr("qtrade_agent.service.documents.recognize", recognize)
    assert extract(resume_pdf(scanned_page=True), "pdf") == (
        "Python, SQL and Redis\n项目经历",
        True,
    )
    assert calls == [1]


def test_local_ocr_images_and_scans():
    pytest.importorskip("rapidocr_onnxruntime")
    from PIL import Image, ImageDraw, ImageFont

    image = Image.new("RGB", (900, 180), "white")
    ImageDraw.Draw(image).text(
        (50, 48), "Python Redis", fill="black", font=ImageFont.load_default(size=60)
    )
    for fmt in ("JPEG", "PNG", "PDF"):
        data = BytesIO()
        image.save(data, fmt)
        body, ocr = extract(data.getvalue(), fmt.lower())
        assert ocr and "python" in body.lower()


def test_pdf_text_and_encryption():
    from fastapi import HTTPException

    assert extract(resume_pdf(), "pdf") == ("Python, SQL and Redis", False)
    with pytest.raises(HTTPException) as error:
        extract(resume_pdf(encrypted=True), "pdf")
    assert error.value.status_code == 422
