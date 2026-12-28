"""Parse a document without persisting the uploaded file."""

from io import BytesIO
from typing import Literal
from zipfile import ZipFile

from fastapi import HTTPException, Request, Response
from starlette.concurrency import run_in_threadpool

from qtrade_agent.employees.invoice import invoice_amount
from qtrade_agent.employees.knowledge import MAX_BODY_CHARS

from .ocr import recognize

MAX_INPUT_CHARS = 16_000
MAX_BYTES = 4 * 1024 * 1024


def extract(
    data: bytes, ext: str, limit: int = MAX_INPUT_CHARS, *, allow_ocr: bool = True
) -> tuple[str, bool]:
    ocr = False
    try:
        if ext == "pdf":
            from pypdf import PdfReader

            if not data.startswith(b"%PDF-"):
                raise ValueError
            pdf = PdfReader(BytesIO(data))
            if pdf.is_encrypted or len(pdf.pages) > 20:
                raise ValueError
            pages = []
            for index, page in enumerate(pdf.pages):
                body = page.extract_text()
                if allow_ocr and not body.strip() and "/Contents" in page:
                    ocr = True
                    body = recognize(data, index)
                    if not body.strip():
                        raise HTTPException(422, f"第 {index + 1} 页未识别到文字，请检查原件。")
                pages.append(body)
            text = "\n".join(pages)
        elif allow_ocr and ext in ("jpg", "jpeg", "png"):
            ocr = True
            text = recognize(data)
        elif ext == "docx":
            from docx import Document
            from docx.table import Table

            with ZipFile(BytesIO(data)) as archive:
                if sum(z.file_size for z in archive.infolist()) > 24 * 1024 * 1024:
                    raise ValueError
            blocks = []
            for block in Document(BytesIO(data)).iter_inner_content():
                if isinstance(block, Table):
                    blocks.extend(" ".join(c.text for c in row.cells) for row in block.rows)
                else:
                    blocks.append(block.text)
            text = "\n".join(blocks)
        elif ext in ("txt", "md"):
            text = data.decode("utf-8-sig")
        else:
            raise ValueError
    except HTTPException:
        raise
    except Exception:  # noqa: BLE001 - parsers report many format-specific errors.
        raise HTTPException(
            422, "无法解析文件，请使用未加密的 PDF（最多 20 页）、DOCX 或 UTF-8 文本。"
        ) from None
    text = text.strip()
    if len(text) > limit:
        raise HTTPException(422, f"文件正文最多 {limit} 字，请精简后重试。")
    if not text or "\x00" in text:
        raise HTTPException(422, "未能提取有效文字，请检查文件或直接粘贴正文。")
    return text, ocr


async def parse_document(
    request: Request,
    response: Response,
    ext: str,
    mode: Literal["document", "invoice"] = "document",
):
    response.headers["Cache-Control"] = "no-store"
    result = await _parse(request, ext, MAX_INPUT_CHARS, allow_ocr=True)
    if mode == "invoice":
        result["amount"] = invoice_amount(result["text"])
    return result


async def parse_knowledge(request: Request, ext: str):
    return await _parse(request, ext, MAX_BODY_CHARS, allow_ocr=False)


async def _parse(request: Request, ext: str, limit: int, *, allow_ocr: bool):
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > MAX_BYTES:
            raise HTTPException(413, "文件不能超过 4 MB")
        data.extend(chunk)
    text, ocr = await run_in_threadpool(
        extract, bytes(data), ext.lower(), limit, allow_ocr=allow_ocr
    )
    return {"text": text, "ocr": True} if ocr else {"text": text}
