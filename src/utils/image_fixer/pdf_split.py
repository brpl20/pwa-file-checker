"""Divide um PDF em partes quando a compressao sozinha nao basta. Nao apaga
o original."""
from __future__ import annotations

import logging
from pathlib import Path

from pypdf import PdfReader, PdfWriter

from src.config.settings import IMAGE_FIXER_PDF_MAX_MB

logger = logging.getLogger(__name__)

_MAX_BYTES = IMAGE_FIXER_PDF_MAX_MB * 1024 * 1024


def split_pdf(pdf_path: Path) -> list[Path]:
    """Divide pdf_path em partes de paginas contiguas. Sempre pelo menos 2
    partes quando ha mais de 1 pagina -- esta funcao so e chamada quando a
    compressao ja provou que nao basta."""
    reader = PdfReader(str(pdf_path))
    total_pages = len(reader.pages)
    if total_pages <= 1:
        logger.warning(f"{pdf_path.name}: 1 pagina so, nao da pra dividir mais")
        return [pdf_path]

    size = pdf_path.stat().st_size
    n_parts = min(total_pages, max(2, -(-size // _MAX_BYTES)))
    pages_per_part = -(-total_pages // n_parts)
    chunks = [reader.pages[i:i + pages_per_part]
              for i in range(0, total_pages, pages_per_part)]

    partes = []
    for idx, chunk in enumerate(chunks, start=1):
        writer = PdfWriter()
        for page in chunk:
            writer.add_page(page)
        dst = pdf_path.with_name(f"{pdf_path.stem}-parte{idx}-de-{len(chunks)}.pdf")
        with open(dst, 'wb') as fh:
            writer.write(fh)
        partes.append(dst)

    logger.info(f"{pdf_path.name}: dividido em {len(partes)} parte(s)")
    return partes
