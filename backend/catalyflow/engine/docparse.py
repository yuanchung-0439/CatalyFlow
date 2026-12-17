"""文件解析：以 docling 把 PDF、Word、圖片等轉成 Markdown 文字。"""

from functools import lru_cache
from pathlib import Path
from typing import Any

PLAIN_TEXT = {".txt", ".md"}


@lru_cache(maxsize=2)
def _converter(ocr: bool) -> Any:
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import PdfPipelineOptions, RapidOcrOptions
    from docling.document_converter import DocumentConverter, ImageFormatOption, PdfFormatOption

    options = PdfPipelineOptions(do_ocr=ocr)
    if ocr:
        options.ocr_options = RapidOcrOptions()  # rapidocr 隨 docling 安裝
    return DocumentConverter(format_options={
        InputFormat.PDF: PdfFormatOption(pipeline_options=options),
        InputFormat.IMAGE: ImageFormatOption(pipeline_options=options),
    })


def parse_document(path: str, ocr: bool) -> str:
    """同步執行，呼叫端要放進執行緒。"""
    file = Path(path)
    if file.suffix.lower() in PLAIN_TEXT:
        return file.read_text(encoding="utf-8", errors="replace")
    return str(_converter(ocr).convert(str(file)).document.export_to_markdown())
