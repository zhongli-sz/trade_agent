"""Parse a document without persisting the uploaded file."""

from io import BytesIO
from zipfile import ZipFile

from fastapi import HTTPException, Request
from starlette.concurrency import run_in_threadpool

from qtrade_agent.employees.knowledge import MAX_BODY_CHARS

MAX_INPUT_CHARS = 16_000
MAX_BYTES = 4 * 1024 * 1024


def extract(data: bytes, ext: str, limit: int = MAX_INPUT_CHARS) -> str:
    try:
        if ext == "pdf":
            from pypdf import PdfReader

            pdf = PdfReader(BytesIO(data))
            if pdf.is_encrypted or len(pdf.pages) > 20:
                raise ValueError
            text = "\n".join(page.extract_text() for page in pdf.pages)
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
    except Exception:  # noqa: BLE001 - parsers report many format-specific errors.
        raise HTTPException(
            422, "无法解析文件，请使用未加密的 PDF（最多 20 页）、DOCX 或 UTF-8 文本。"
        ) from None
    text = text.strip()
    if not text or "\x00" in text or len(text) > limit:
        raise HTTPException(422, f"请提供可提取文字的文件，最多 {limit} 字。扫描件请粘贴正文。")
    return text


async def parse_document(request: Request, ext: str):
    return await _parse(request, ext, MAX_INPUT_CHARS)


async def parse_knowledge(request: Request, ext: str):
    return await _parse(request, ext, MAX_BODY_CHARS)


async def _parse(request: Request, ext: str, limit: int):
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > MAX_BYTES:
            raise HTTPException(413, "文件不能超过 4 MB")
        data.extend(chunk)
    return {"text": await run_in_threadpool(extract, bytes(data), ext.lower(), limit)}
