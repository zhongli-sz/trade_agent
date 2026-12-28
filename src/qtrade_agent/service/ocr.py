"""Local OCR for uploaded images and PDF pages without a text layer."""

from contextlib import closing
from functools import cache
from io import BytesIO
from threading import Lock

from fastapi import HTTPException

# PDFium is not thread safe. Share one model and bound concurrent inference, too.
_lock = Lock()


@cache
def _engine():
    from rapidocr_onnxruntime import RapidOCR

    return RapidOCR(intra_op_num_threads=2, inter_op_num_threads=1)


def recognize(data: bytes, page_index: int | None = None) -> str:
    try:
        with _lock:
            from PIL import Image, ImageOps

            if page_index is None:
                with Image.open(BytesIO(data), formats=("JPEG", "PNG")) as source:
                    if source.width * source.height > 16_000_000 or getattr(
                        source, "is_animated", False
                    ):
                        raise HTTPException(422, "请使用不超过 1600 万像素的单张图片。")
                    image = ImageOps.exif_transpose(source).convert("RGB")
            else:
                import pypdfium2 as pdfium

                with closing(pdfium.PdfDocument(data)) as doc, closing(doc[page_index]) as page:
                    scale = min(2.5, 2000 / max(page.get_size()))
                    with closing(page.render(scale=scale)) as bitmap:
                        image = bitmap.to_pil().copy()
            if max(image.size) > 6 * min(image.size):
                raise HTTPException(422, "图片过长，请分段上传。")
            lines, _ = _engine()(image)
    except ImportError:
        raise HTTPException(422, "服务未启用本地 OCR，请使用文字版 PDF 或粘贴正文。") from None
    except HTTPException:
        raise
    except Exception:  # noqa: BLE001 - normalize native PDF, image and inference errors.
        raise HTTPException(422, "无法识别图片，请换用清晰的 JPG、PNG 或文字版 PDF。") from None
    return "\n".join(line[1] for line in lines or [])
