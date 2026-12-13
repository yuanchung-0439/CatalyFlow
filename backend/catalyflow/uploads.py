from catalyflow.safety.pii import mask_pii

SUPPORTED_EXTENSIONS = (".pdf", ".docx", ".pptx", ".xlsx", ".md", ".txt", ".png", ".jpg", ".jpeg")


def supported_filename(name: str) -> bool:
    return name.lower().endswith(SUPPORTED_EXTENSIONS)


def stored_filename(name: str) -> str:
    """存到磁碟的檔名：主檔名遮罩個資，路徑會寫進執行紀錄。"""
    stem, dot, extension = name.rpartition(".")
    return f"{mask_pii(stem)}.{extension}" if dot else mask_pii(name)
