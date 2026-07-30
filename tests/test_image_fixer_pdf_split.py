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


def test_split_pdf_garante_numero_exato_de_partes(tmp_path, monkeypatch):
    """Verifica que o algoritmo divmod produz exatamente n_parts, não menos.
    Regride: era possível computar n_parts=3 mas só produzir 2 chunks."""
    pdf = tmp_path / "quatro.pdf"
    _pdf_com_paginas(pdf, 4)

    # Monkeypatch _MAX_BYTES para forçar n_parts=3 com 4 páginas
    # size do PDF vai ser ~4KB, então definir _MAX_BYTES = size // 3 + 1 força ceil(size/_MAX_BYTES)=3
    import src.utils.image_fixer.pdf_split as pdf_split_module
    size = pdf.stat().st_size
    monkeypatch.setattr(pdf_split_module, "_MAX_BYTES", size // 3 + 1)

    partes = split_pdf(pdf)

    # Deve produzir exatamente 3 partes, não 2
    assert len(partes) == 3
    assert pdf.exists()
    total_paginas = sum(len(PdfReader(str(p)).pages) for p in partes)
    assert total_paginas == 4
    assert partes[0].name == "quatro-parte1-de-3.pdf"
    assert partes[1].name == "quatro-parte2-de-3.pdf"
    assert partes[2].name == "quatro-parte3-de-3.pdf"
