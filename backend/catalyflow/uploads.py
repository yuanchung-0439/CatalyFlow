SUPPORTED_EXTENSIONS = (".pdf", ".docx", ".pptx", ".xlsx", ".md", ".txt", ".png", ".jpg", ".jpeg")


def supported_filename(name: str) -> bool:
    return name.lower().endswith(SUPPORTED_EXTENSIONS)
