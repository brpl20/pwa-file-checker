from pypdf import PdfReader, PdfWriter

from src.utils.image_fixer.pdf_split import split_pdf


def _pdf_com_paginas(caminho, n):
    writer = PdfWriter()
    for _ in range(n):
        writer.add_blank_page(width=200, height=200)
    with open(caminho, "wb") as fh:
        writer.write(fh)


def test_split_pdf_divide_em_pelo_menos_duas_partes(tmp_path):
    pdf = tmp_path / "grande.pdf"
    _pdf_com_paginas(pdf, 10)

    partes = split_pdf(pdf)

    assert len(partes) == 2
    assert pdf.exists()
    total_paginas = sum(len(PdfReader(str(p)).pages) for p in partes)
    assert total_paginas == 10
    assert partes[0].name == "grande-parte1-de-2.pdf"
    assert partes[1].name == "grande-parte2-de-2.pdf"


def test_split_pdf_pagina_unica_nao_divide(tmp_path, caplog):
    pdf = tmp_path / "unica.pdf"
    _pdf_com_paginas(pdf, 1)

    with caplog.at_level("WARNING"):
        partes = split_pdf(pdf)

    assert partes == [pdf]
    assert "1 pagina" in caplog.text
