"""Decode bounded multipart requests and bind files to the published assignment."""

from collections import defaultdict
from contextlib import asynccontextmanager
from hashlib import sha256
from pathlib import PurePath

from fastapi import HTTPException, Request
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import FormData, UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser

from qtrade_agent.employees.invoice import invoice_amount, reconcile
from qtrade_agent.employees.models import InvalidEmployee, Payload, Profile
from qtrade_agent.persistence.requests import fingerprint

from .documents import MAX_BYTES, extract

MAX_FILES = 10
MAX_INPUT_BYTES = 256 * 1024


@asynccontextmanager
async def upload_form(request: Request):
    async def limited_stream():
        size = 0
        async for chunk in request.stream():
            size += len(chunk)
            if size > MAX_FILES * MAX_BYTES + 2 * MAX_INPUT_BYTES:
                raise HTTPException(413, "附件请求过大")
            yield chunk

    parser = MultiPartParser(
        request.headers,
        limited_stream(),
        max_files=MAX_FILES,
        max_fields=3,
        max_part_size=MAX_INPUT_BYTES,
    )
    try:
        form = await parser.parse()
    except MultiPartException:
        raise HTTPException(422, "请检查 multipart 请求，每次最多上传 10 份附件。") from None
    try:
        yield form
    finally:
        await form.close()


def parameters(form: FormData, *, testing: bool) -> dict[str, str]:
    required = {"input", "system", "version"} if testing else {"input"}
    values = {}
    for key, part in form.multi_items():
        if isinstance(part, str):
            if key not in required or key in values:
                raise InvalidEmployee("表单包含重复或未知参数")
            values[key] = part
    if values.keys() != required:
        raise InvalidEmployee("缺少表单参数：" + "、".join(sorted(required - values.keys())))
    return values


async def upload_fingerprint(form: FormData, data: Payload) -> str:
    """Identify a multipart submission independently of its boundary and OCR results."""
    files = []
    for key, part in form.multi_items():
        if isinstance(part, UploadFile):
            if part.size and part.size > MAX_BYTES:
                raise HTTPException(413, "每份附件不能超过 4 MB")
            digest = sha256(await part.read()).hexdigest()
            await part.seek(0)
            files.append((key, part.filename, digest))
    return fingerprint([data, files])


async def bind_attachments(form: FormData, profile: Profile, data: Payload) -> dict[str, str]:
    fields = profile.for_input(data).attachment_fields()
    grouped: dict[str, list[UploadFile]] = defaultdict(list)
    for key, part in form.multi_items():
        if not isinstance(part, UploadFile):
            continue
        if key == "files" and len(fields) == 1:
            name = next(iter(fields))
        elif key.startswith("files.") and key[6:] in fields:
            name = key[6:]
        else:
            raise InvalidEmployee("该事项不支持此附件，请检查文件字段名。")
        if not part.filename or not part.size:
            raise InvalidEmployee("附件不能为空")
        if part.size > MAX_BYTES:
            raise HTTPException(413, "每份附件不能超过 4 MB")
        grouped[name].append(part)
    if not grouped:
        raise InvalidEmployee("请上传附件，纯文本调用请使用 JSON。")
    if sum(fields[name] != "document" for name in grouped) > 1:
        raise InvalidEmployee("请将本次报销的全部票据上传到同一个发票字段。")
    facts = {}
    for name, files in grouped.items():
        kind = fields[name]
        if kind == "document" and len(files) != 1:
            raise InvalidEmployee(f"「{name}」只能上传一份文件")
        amounts = []
        for index, file in enumerate(files, 1):
            ext = PurePath(file.filename or "").suffix[1:].lower()
            try:
                text, _ = await run_in_threadpool(extract, await file.read(), ext)
            except HTTPException as exc:
                raise InvalidEmployee(f"「{name}」第 {index} 份附件：{exc.detail}") from None
            if kind == "document":
                data[name] = text
            else:
                amount = invoice_amount(text)
                if amount is None:
                    raise InvalidEmployee(f"第 {index} 张发票未识别到唯一价税合计，请核对原件。")
                amounts.append(amount)
        if amounts:
            facts = reconcile(data, name, kind, amounts)
    return facts
