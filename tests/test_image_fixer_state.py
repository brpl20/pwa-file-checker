import json
import time

import pytest

from src.utils.image_fixer import state


@pytest.mark.parametrize("nome", [
    state.IMAGE_FIXER_STATE_FILE,
    state.IMAGE_FIXER_REPORT_FILE,
    state.IMAGE_FIXER_SCANS_DIR,
    "contrato-comprimido.pdf",
    "contrato-parte1-de-3.pdf",
    "contrato-comprimido-parte12-de-40.pdf",
    "CONTRATO-COMPRIMIDO.PDF",
])
def test_is_generated_name_reconhece_saidas_do_pipeline(nome):
    assert state.is_generated_name(nome) is True


@pytest.mark.parametrize("nome", [
    "contrato.pdf", "foto.jpg", "PROMPT.txt", "parte1-de-3.txt",
    "comprimido.pdf", "contrato-comprimido.docx",
])
def test_is_generated_name_nao_pega_arquivo_de_entrada(nome):
    assert state.is_generated_name(nome) is False


def test_source_files_ignora_pdfs_gerados_pelo_pipeline(tmp_path):
    """Se a saida de PDF contasse como entrada, o mtime dela mesma manteria o
    job elegivel e cada ciclo recomprimiria a rodada anterior."""
    (tmp_path / "contrato.pdf").write_bytes(b"x")
    (tmp_path / "contrato-comprimido.pdf").write_bytes(b"y")
    (tmp_path / "contrato-comprimido-parte1-de-2.pdf").write_bytes(b"z")

    assert [p.name for p in state.source_files(tmp_path)] == ["contrato.pdf"]


def test_needs_processing_false_apos_marcar_mesmo_com_pdf_gerado_novo(tmp_path):
    (tmp_path / "contrato.pdf").write_bytes(b"x")
    state.mark_processed(tmp_path)
    time.sleep(0.01)
    (tmp_path / "contrato-comprimido.pdf").write_bytes(b"y")

    assert state.needs_processing(tmp_path) is False


def test_source_files_ignora_arquivos_do_proprio_pipeline(tmp_path):
    (tmp_path / "foto.jpg").write_bytes(b"x")
    (tmp_path / state.IMAGE_FIXER_STATE_FILE).write_text("{}")
    (tmp_path / state.IMAGE_FIXER_REPORT_FILE).write_text("relatorio")
    scans = tmp_path / state.IMAGE_FIXER_SCANS_DIR
    scans.mkdir()
    (scans / "foto.jpg").write_bytes(b"y")

    arquivos = state.source_files(tmp_path)

    assert [p.name for p in arquivos] == ["foto.jpg"]


def test_needs_processing_false_para_pasta_vazia(tmp_path):
    assert state.needs_processing(tmp_path) is False


def test_needs_processing_true_sem_estado_salvo(tmp_path):
    (tmp_path / "foto.jpg").write_bytes(b"x")
    assert state.needs_processing(tmp_path) is True


def test_mark_processed_depois_needs_processing_fica_false(tmp_path):
    (tmp_path / "foto.jpg").write_bytes(b"x")
    state.mark_processed(tmp_path)
    assert state.needs_processing(tmp_path) is False


def test_arquivo_novo_depois_de_marcado_volta_a_precisar(tmp_path):
    (tmp_path / "foto.jpg").write_bytes(b"x")
    state.mark_processed(tmp_path)
    time.sleep(0.01)
    (tmp_path / "foto2.jpg").write_bytes(b"y")
    assert state.needs_processing(tmp_path) is True


def test_state_file_grava_json_valido(tmp_path):
    (tmp_path / "foto.jpg").write_bytes(b"x")
    state.mark_processed(tmp_path)
    conteudo = json.loads(state.state_path_for(tmp_path).read_text())
    assert "last_processed_mtime" in conteudo
