from pathlib import Path

from src.config.settings import IMAGE_FIXER_PDF_MAX_MB
from src.utils.image_fixer.pdf_compress import compress_pdf, compressed_path_for

_UM_MB = 1024 * 1024


def test_pdf_abaixo_do_limite_nao_e_tocado(tmp_path):
    pdf = tmp_path / "pequeno.pdf"
    pdf.write_bytes(b"0" * _UM_MB)

    info = compress_pdf(pdf)

    assert info["comprimido"] is False
    assert info["saida"] is None
    assert not compressed_path_for(pdf).exists()


def test_pdf_acima_do_limite_comprime_no_primeiro_nivel(tmp_path):
    pdf = tmp_path / "grande.pdf"
    pdf.write_bytes(b"0" * (IMAGE_FIXER_PDF_MAX_MB + 1) * _UM_MB)
    chamadas = []

    def gs_fake(src, dst, dpi):
        chamadas.append(dpi)
        dst.write_bytes(b"0" * _UM_MB)  # 1MB, abaixo do limite

    info = compress_pdf(pdf, run_gs=gs_fake)

    assert chamadas == [72]
    assert info["comprimido"] is True
    assert info["saida"] == str(compressed_path_for(pdf))
    assert pdf.stat().st_size == (IMAGE_FIXER_PDF_MAX_MB + 1) * _UM_MB  # original intacto


def test_pdf_escala_para_o_segundo_nivel_se_o_primeiro_nao_bastar(tmp_path):
    pdf = tmp_path / "grande.pdf"
    pdf.write_bytes(b"0" * (IMAGE_FIXER_PDF_MAX_MB + 1) * _UM_MB)
    chamadas = []

    def gs_fake(src, dst, dpi):
        chamadas.append(dpi)
        tamanho = (IMAGE_FIXER_PDF_MAX_MB + 1) * _UM_MB if dpi == 72 else _UM_MB
        dst.write_bytes(b"0" * tamanho)

    info = compress_pdf(pdf, run_gs=gs_fake)

    assert chamadas == [72, 50]
    assert info["comprimido"] is True


def test_pdf_nao_cabe_nem_no_nivel_mais_agressivo(tmp_path):
    pdf = tmp_path / "grande.pdf"
    pdf.write_bytes(b"0" * (IMAGE_FIXER_PDF_MAX_MB + 1) * _UM_MB)

    def gs_fake(src, dst, dpi):
        dst.write_bytes(b"0" * (IMAGE_FIXER_PDF_MAX_MB + 1) * _UM_MB)  # continua grande

    info = compress_pdf(pdf, run_gs=gs_fake)

    assert info["comprimido"] is False
    assert info["saida"] == str(compressed_path_for(pdf))  # melhor tentativa preservada


def test_ghostscript_falhando_nao_derruba_o_pipeline(tmp_path):
    import subprocess

    pdf = tmp_path / "grande.pdf"
    pdf.write_bytes(b"0" * (IMAGE_FIXER_PDF_MAX_MB + 1) * _UM_MB)

    def gs_fake(src, dst, dpi):
        raise subprocess.CalledProcessError(1, "gs", stderr="deu ruim")

    info = compress_pdf(pdf, run_gs=gs_fake)

    assert info["comprimido"] is False


def test_ghostscript_timeout_nao_derruba_o_pipeline(tmp_path):
    import subprocess

    pdf = tmp_path / "grande.pdf"
    pdf.write_bytes(b"0" * (IMAGE_FIXER_PDF_MAX_MB + 1) * _UM_MB)

    def gs_fake(src, dst, dpi):
        raise subprocess.TimeoutExpired("gs", 120)

    info = compress_pdf(pdf, run_gs=gs_fake)

    assert info["comprimido"] is False


def test_ghostscript_nao_encontrado_nao_derruba_o_pipeline(tmp_path):
    pdf = tmp_path / "grande.pdf"
    pdf.write_bytes(b"0" * (IMAGE_FIXER_PDF_MAX_MB + 1) * _UM_MB)

    def gs_fake(src, dst, dpi):
        raise FileNotFoundError("gs not found")

    info = compress_pdf(pdf, run_gs=gs_fake)

    assert info["comprimido"] is False
