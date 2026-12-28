import json
from io import BytesIO
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from qtrade_agent import Decision, ModelResponse, ModelSpec
from qtrade_agent.employees.invoice import invoice_amount
from qtrade_agent.service import create_app
from qtrade_agent.service.documents import extract


@pytest.mark.parametrize(
    ("body", "amount"),
    [
        ("发票号码：12345678 金额 200 税额 26 价税合计（小写）￥226.00", "226.00"),
        ("价 税 合 计（大写）壹仟元整\n（小写）\n￥ １，０００．００", "1000.00"),
        ("含税金额：人民币 36.1 元", "36.10"),
        ("价税合计\n(小写)\n¥ 123", "123.00"),
        ("税额 10.00 不含税金额 100.00", None),
        ("发票号码 12345678 合计 135.00", None),
        ("价税合计 123.456", None),
        ("价税合计 ¥-50.00", None),
        ("价税合计 1,23.00", None),
        ("价税合计 123 .00", None),
        ("价税合计 12.00\n价税合计 12.00", None),
    ],
)
def test_invoice_amount(body, amount):
    assert invoice_amount(body) == amount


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


ROOT = "/v1/digital-employees"
REPO = Path(__file__).parents[1]


def publish(client, spec):
    key = client.post(ROOT, json=spec).raise_for_status().json()["id"]
    path = f"{ROOT}/{key}"
    release = (
        client.post(path + "/publish", json={"revision": 1}).raise_for_status().json()["release"]
    )
    token = client.post(path + "/systems", json={"system": "OA"}).raise_for_status().json()["token"]
    return path, {"Authorization": "Bearer " + token}, release


def template(filename, key):
    content = (REPO / f"console/src/studio/{filename}.json").read_text()
    return next(item["draft"] for item in json.loads(content) if item["id"] == key)


def sample(spec):
    return {row["name"]: row["value"] for row in spec["inputs"]}


def tickets(*amounts):
    return [
        ("files", (f"{i}.txt", f"税额 1.00 价税合计（小写）￥{v}".encode()))
        for i, v in enumerate(amounts)
    ]


@pytest.fixture
def client(tmp_path):
    with TestClient(
        create_app(tmp_path, {}, api_key="operator"), headers={"Authorization": "Bearer operator"}
    ) as http:
        yield http


def test_single_call_invoice_coverage_on_published_legacy_finance(tmp_path):
    spec = template("prompts", "finance")
    # Previously published profiles have no attachment widgets.
    for field in spec["inputs"]:
        if field["name"] == "申报金额":
            field.pop("widget")
    seen = []

    class Provider:
        async def generate(self, request):
            seen.append(json.loads(request.messages[1]["content"]))
            return ModelResponse(
                decision=Decision(
                    answer=json.dumps(
                        {
                            k: "APPROVE" if k == "decision" else "已核对"
                            for k in request.response_schema["required"]
                        }
                    )
                )
            )

    app = create_app(
        tmp_path, {}, api_key="operator", employee_models={"codex": (ModelSpec(), Provider())}
    )
    with TestClient(app, headers={"Authorization": "Bearer operator"}) as client:
        client.post(
            ROOT + "/knowledge?key=employee-handbook",
            json={"title": "制度", "body": (REPO / "examples/employee_handbook.md").read_text()},
        ).raise_for_status()
        path, auth, release = publish(client, spec)
        assert release["attachment_fields"]["差旅住宿报销"] == {"申报金额": "invoice_total"}
        assert release["attachment_fields"]["工资核算"] == {}
        for endpoint in ("/invoke", "/test"):
            fields = {"input": json.dumps({**sample(spec), "申报金额": "450.01"})}
            if endpoint == "/test":
                fields.update(version="1", system="OA")
            response = client.post(
                path + endpoint,
                data=fields,
                files=tickets("200.00", "250"),
                headers=auth if endpoint == "/invoke" else {},
            )
            result = response.raise_for_status().json()
            assert result["facts"]["发票合计"] == "450.00"
            assert result["facts"]["票据差额"] == "0.01"
            assert result["facts"]["申报差额"] == "-49.99"
            assert result["result"]["decision"] == "RETURN"
            assert "发票不足 0.01 元" in result["result"]["reason"]
            assert result["result"]["reference"] == "TR-1001"
        assert not seen
        assert [r["mode"] for r in client.get(path + "/calls").json()] == ["test", "invoke"]
        result = (
            client.post(
                path + "/invoke",
                data={"input": json.dumps({**sample(spec), "申报金额": "420"})},
                files=tickets("450"),
                headers=auth,
            )
            .raise_for_status()
            .json()
        )
        assert result["facts"]["票据差额"] == "-30.00"
        assert seen[-1]["输入"]["申报金额"] == "420"
        assert seen[-1]["精确计算"]["发票合计"] == "450.00"
        office = spec["assignments"][0]
        fields = {"input": json.dumps({"事项": office["name"], **sample(office)})}
        result = (
            client.post(path + "/invoke", data=fields, files=tickets("160", "200"), headers=auth)
            .raise_for_status()
            .json()
        )
        assert result["facts"]["票据差额"] == "0.00"
        assert seen[-1]["输入"]["发票金额明细"] == "160.00, 200.00"
        assert result["result"]["decision"] == "APPROVE"
        fields = {"input": json.dumps({"事项": "工资核算", **sample(spec["assignments"][-1])})}
        assert (
            client.post(
                path + "/invoke", data=fields, files=tickets("30"), headers=auth
            ).status_code
            == 422
        )


def test_single_call_resume_pdf_replaces_sample(client):
    spec = template("templates", "resume-review")
    path, auth, _ = publish(client, spec)
    data = sample(spec)
    del data["简历摘要"]
    result = (
        client.post(
            path + "/invoke",
            data={"input": json.dumps(data)},
            files={"files": ("cv.pdf", resume_pdf())},
            headers=auth,
        )
        .raise_for_status()
        .json()
    )
    assert result["result"]["匹配依据"] == "Python、SQL、Redis"
    assert "Python, SQL and Redis" not in json.dumps(result)


def test_multipart_rejects_invalid_calls_before_run(client):
    spec = template("templates", "expense-review")
    path, auth, _ = publish(client, spec)
    data = {"input": json.dumps(sample(spec))}
    url = path + "/invoke"
    assert client.post(url, data=data, files=tickets("1")).status_code == 403
    assert (
        client.post(
            path + "/test", data={**data, "system": "OA", "version": "2"}, files=tickets("1")
        ).status_code
        == 409
    )
    for fields, files, status in [
        (data, tickets("100", "不明"), 422),
        (data, tickets(*range(11)), 422),
        (data, {"files": ("a.txt", b"x" * (4194304 + 1))}, 413),
        (data, {"files.报销金额": ("a.txt", "价税合计 10")}, 422),
        ({"input": "not-json"}, tickets("1"), 422),
        ({"input": json.dumps({**sample(spec), "报销金额": "3,4"})}, tickets("1"), 422),
        ({"input": json.dumps({**sample(spec), "票据差额": "0"})}, tickets("1"), 422),
    ]:
        assert client.post(url, data=fields, files=files, headers=auth).status_code == status
    assert client.get(path + "/calls").json() == []


def test_attachment_key_includes_raw_content(client, monkeypatch):
    spec = template("templates", "resume-review")
    path, auth, _ = publish(client, spec)
    fields = {"input": json.dumps(sample(spec))}
    raw = resume_pdf()

    def post(content):
        return client.post(
            path + "/invoke",
            data=fields,
            files={"files": ("cv.pdf", content)},
            headers={**auth, "Idempotency-Key": "doc"},
        )

    first = post(raw).raise_for_status().json()
    monkeypatch.setattr(
        "qtrade_agent.service.attachments.extract", lambda *_: pytest.fail("duplicate OCR")
    )
    assert post(raw).raise_for_status().json() == first
    # Same extracted text, different bytes.
    assert post(raw + b"\n").status_code == 409
