"""產生測試用的 PDF（只含英文文字，不依賴外部套件）。"""


def _pdf(stream: bytes) -> bytes:
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    size = len(objects) + 1
    out += f"trailer\n<< /Size {size} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


def tiny_pdf(text: str) -> bytes:
    """單行文字的最小 PDF。"""
    return _pdf(f"BT /F1 18 Tf 72 720 Td ({text}) Tj ET".encode())


def text_pdf(lines: list[str]) -> bytes:
    """多行文字的 PDF，每行一列。"""
    body = " ".join(f"({line}) Tj 0 -22 Td" for line in lines)
    return _pdf(f"BT /F1 12 Tf 60 740 Td {body} ET".encode())
