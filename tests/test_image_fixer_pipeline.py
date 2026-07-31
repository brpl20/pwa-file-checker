import os
import shutil
import subprocess as sp
from pathlib import Path

import pytest
from pypdf import PdfWriter

from src.config.settings import IMAGE_FIXER_RENAMER_SUBDIR, IMAGE_FIXER_REPORT_FILE
from src.utils.image_fixer import pdf_compress, pdf_split, pipeline


def test_process_job_pula_se_nao_precisa_processar(tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline.state, "needs_processing", lambda job_dir: False)
    resultado = pipeline.process_job(tmp_path)
    assert resultado == {"job": tmp_path.name, "status": "pulado"}


def test_process_job_pula_se_sem_prompt(tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline.state, "needs_processing", lambda job_dir: True)
    monkeypatch.setattr(pipeline, "find_prompt_file", lambda job_dir: None)
    resultado = pipeline.process_job(tmp_path)
    assert resultado == {"job": tmp_path.name, "status": "sem_prompt"}


def test_process_job_fluxo_completo_grava_relatorio_e_marca_estado(tmp_path, monkeypatch):
    prompt = tmp_path / "PROMPT.txt"
    prompt.write_text("junte tudo")

    monkeypatch.setattr(pipeline.state, "needs_processing", lambda job_dir: True)
    monkeypatch.setattr(pipeline, "find_prompt_file", lambda job_dir: prompt)
    monkeypatch.setattr(pipeline, "scan_images", lambda job_dir: [])
    monkeypatch.setattr(
        pipeline, "run_agent",
        lambda job_dir, instrucoes: {"sucesso": True, "resultado": {}})
    monkeypatch.setattr(pipeline, "_post_webhook", lambda report: True)
    marcados = []
    monkeypatch.setattr(
        pipeline.state, "mark_processed", lambda job_dir: marcados.append(job_dir))

    resultado = pipeline.process_job(tmp_path)

    assert resultado["status"] == "ok"
    assert marcados == [tmp_path]
    assert (tmp_path / IMAGE_FIXER_REPORT_FILE).exists()


def test_process_job_repassa_is_renamer_true_quando_pai_e_o_container(tmp_path, monkeypatch):
    job_dir = tmp_path / IMAGE_FIXER_RENAMER_SUBDIR / "NOTAS FISCAIS"
    job_dir.mkdir(parents=True)
    (job_dir / "PROMPT.txt").write_text("2026.07.NF (numero).(tomador)")

    capturado = {}
    monkeypatch.setattr(pipeline.state, "needs_processing", lambda job_dir: True)
    monkeypatch.setattr(pipeline, "scan_images", lambda job_dir: [])

    def fake_build_instructions(job_dir, prompt_text, summary, is_renamer=False):
        capturado["is_renamer"] = is_renamer
        return "instrucoes"

    monkeypatch.setattr(pipeline, "build_instructions", fake_build_instructions)
    monkeypatch.setattr(
        pipeline, "run_agent",
        lambda job_dir, instrucoes: {"sucesso": True, "resultado": {}})
    monkeypatch.setattr(pipeline, "_post_webhook", lambda report: True)
    monkeypatch.setattr(pipeline.state, "mark_processed", lambda job_dir: None)

    pipeline.process_job(job_dir)

    assert capturado["is_renamer"] is True


def test_process_job_repassa_is_renamer_false_para_job_de_raiz(tmp_path, monkeypatch):
    (tmp_path / "PROMPT.txt").write_text("organize os documentos")

    capturado = {}
    monkeypatch.setattr(pipeline.state, "needs_processing", lambda job_dir: True)
    monkeypatch.setattr(pipeline, "scan_images", lambda job_dir: [])

    def fake_build_instructions(job_dir, prompt_text, summary, is_renamer=False):
        capturado["is_renamer"] = is_renamer
        return "instrucoes"

    monkeypatch.setattr(pipeline, "build_instructions", fake_build_instructions)
    monkeypatch.setattr(
        pipeline, "run_agent",
        lambda job_dir, instrucoes: {"sucesso": True, "resultado": {}})
    monkeypatch.setattr(pipeline, "_post_webhook", lambda report: True)
    monkeypatch.setattr(pipeline.state, "mark_processed", lambda job_dir: None)

    pipeline.process_job(tmp_path)

    assert capturado["is_renamer"] is False


def test_process_job_sem_pdfs_nao_chama_compressao(tmp_path, monkeypatch):
    prompt = tmp_path / "PROMPT.txt"
    prompt.write_text("ok")
    monkeypatch.setattr(pipeline.state, "needs_processing", lambda job_dir: True)
    monkeypatch.setattr(pipeline, "find_prompt_file", lambda job_dir: prompt)
    monkeypatch.setattr(pipeline, "scan_images", lambda job_dir: [])
    chamadas = []
    monkeypatch.setattr(pipeline, "compress_pdf", lambda p: chamadas.append(p))
    monkeypatch.setattr(
        pipeline, "run_agent",
        lambda job_dir, instrucoes: {"sucesso": True, "resultado": {}})
    monkeypatch.setattr(pipeline, "_post_webhook", lambda report: True)
    monkeypatch.setattr(pipeline.state, "mark_processed", lambda job_dir: None)

    pipeline.process_job(tmp_path)

    assert chamadas == []


def test_process_job_pdf_nao_comprimido_e_dividido(tmp_path, monkeypatch):
    prompt = tmp_path / "PROMPT.txt"
    prompt.write_text("ok")
    (tmp_path / "doc.pdf").write_bytes(b"%PDF-1.4 fake")

    monkeypatch.setattr(pipeline.state, "needs_processing", lambda job_dir: True)
    monkeypatch.setattr(pipeline, "find_prompt_file", lambda job_dir: prompt)
    monkeypatch.setattr(pipeline, "scan_images", lambda job_dir: [])
    monkeypatch.setattr(
        pipeline, "compress_pdf",
        lambda p: {"arquivo": str(p), "saida": str(p) + "-comprimido.pdf",
                   "tamanho_final_mb": 9.0, "comprimido": False})
    partes_chamadas = []
    monkeypatch.setattr(
        pipeline, "split_pdf",
        lambda p: partes_chamadas.append(p) or [p])
    monkeypatch.setattr(
        pipeline, "run_agent",
        lambda job_dir, instrucoes: {"sucesso": True, "resultado": {}})
    monkeypatch.setattr(pipeline, "_post_webhook", lambda report: True)
    monkeypatch.setattr(pipeline.state, "mark_processed", lambda job_dir: None)

    resultado = pipeline.process_job(tmp_path)

    assert len(partes_chamadas) == 1
    assert resultado["pdf_results"][0]["partes"] == [str(partes_chamadas[0])]


def test_post_webhook_retorna_true_em_2xx(monkeypatch):
    def fake_run(cmd, **kwargs):
        return sp.CompletedProcess(cmd, 0, stdout="corpo200", stderr="")

    monkeypatch.setattr(pipeline.subprocess, "run", fake_run)
    ok = pipeline._post_webhook(
        {"job": "x", "status": "ok", "scan_results": [], "pdf_results": [],
         "agent_result": {"sucesso": True}})
    assert ok is True


def test_post_webhook_retorna_false_em_erro(monkeypatch):
    def fake_run(cmd, **kwargs):
        return sp.CompletedProcess(cmd, 0, stdout="corpo500", stderr="")

    monkeypatch.setattr(pipeline.subprocess, "run", fake_run)
    ok = pipeline._post_webhook(
        {"job": "x", "status": "ok", "scan_results": [], "pdf_results": [],
         "agent_result": {"sucesso": True}})
    assert ok is False


def test_post_webhook_apaga_arquivo_temporario(monkeypatch):
    caminhos_tmp = []

    def fake_run(cmd, **kwargs):
        tmp_path = cmd[cmd.index("-d") + 1].removeprefix("@")
        caminhos_tmp.append(tmp_path)
        return sp.CompletedProcess(cmd, 0, stdout="corpo200", stderr="")

    monkeypatch.setattr(pipeline.subprocess, "run", fake_run)
    pipeline._post_webhook(
        {"job": "x", "status": "ok", "scan_results": [], "pdf_results": [],
         "agent_result": {"sucesso": True}})

    assert len(caminhos_tmp) == 1
    assert not os.path.exists(caminhos_tmp[0])


def test_input_pdfs_ignora_as_saidas_do_proprio_pipeline(tmp_path):
    for nome in ("contrato.pdf", "contrato-comprimido.pdf",
                 "contrato-comprimido-parte1-de-2.pdf", "procuracao.pdf"):
        (tmp_path / nome).write_bytes(b"%PDF-1.4 fake")

    assert [p.name for p in pipeline.input_pdfs(tmp_path)] == [
        "contrato.pdf", "procuracao.pdf"]


def test_process_job_aceita_prompt_que_nao_e_utf8(tmp_path, monkeypatch):
    """PROMPT salvo no Windows/OneDrive vem em cp1252 -- nao pode derrubar o job
    (era o gatilho mais provavel do loop de reprocessamento)."""
    prompt = tmp_path / "PROMPT.txt"
    prompt.write_bytes("junte as certidões da inventariante".encode("cp1252"))
    instrucoes_recebidas = []

    monkeypatch.setattr(pipeline.state, "needs_processing", lambda job_dir: True)
    monkeypatch.setattr(pipeline, "scan_images", lambda job_dir: [])
    monkeypatch.setattr(
        pipeline, "run_agent",
        lambda job_dir, instrucoes: instrucoes_recebidas.append(instrucoes) or {
            "sucesso": True, "resultado": {}})
    monkeypatch.setattr(pipeline, "_post_webhook", lambda report: True)
    monkeypatch.setattr(pipeline.state, "mark_processed", lambda job_dir: None)

    resultado = pipeline.process_job(tmp_path)

    assert resultado["status"] == "ok"
    assert "certidões" in instrucoes_recebidas[0]


def test_process_job_marca_estado_mesmo_quando_quebra_no_meio(tmp_path, monkeypatch):
    """Job quebrado tem que terminar registrado: senao ele volta a cada ciclo do
    watcher, reinvocando o agente e multiplicando arquivos a noite toda."""
    (tmp_path / "PROMPT.txt").write_text("ok")

    def explode(job_dir):
        raise RuntimeError("scanify morreu")

    enviados = []
    marcados = []
    agente_chamado = []
    monkeypatch.setattr(pipeline.state, "needs_processing", lambda job_dir: True)
    monkeypatch.setattr(pipeline, "scan_images", explode)
    monkeypatch.setattr(
        pipeline, "run_agent",
        lambda job_dir, instrucoes: agente_chamado.append(job_dir))
    monkeypatch.setattr(
        pipeline, "_post_webhook", lambda report: enviados.append(report) or True)
    monkeypatch.setattr(
        pipeline.state, "mark_processed", lambda job_dir: marcados.append(job_dir))

    resultado = pipeline.process_job(tmp_path)

    assert resultado["status"] == "erro_pipeline"
    assert "scanify morreu" in resultado["erro"]
    assert marcados == [tmp_path]
    assert agente_chamado == []
    # a falha nao pode sumir: precisa aparecer no webhook e no relatorio local
    assert [r["status"] for r in enviados] == ["erro_pipeline"]
    assert "scanify morreu" in (tmp_path / IMAGE_FIXER_REPORT_FILE).read_text()


def test_process_job_marca_estado_quando_o_agente_falha(tmp_path, monkeypatch):
    (tmp_path / "PROMPT.txt").write_text("ok")
    marcados = []
    monkeypatch.setattr(pipeline.state, "needs_processing", lambda job_dir: True)
    monkeypatch.setattr(pipeline, "scan_images", lambda job_dir: [])
    monkeypatch.setattr(
        pipeline, "run_agent",
        lambda job_dir, instrucoes: {"sucesso": False, "erro": "error_max_turns: deu ruim"})
    monkeypatch.setattr(pipeline, "_post_webhook", lambda report: True)
    monkeypatch.setattr(
        pipeline.state, "mark_processed", lambda job_dir: marcados.append(job_dir))

    resultado = pipeline.process_job(tmp_path)

    assert resultado["status"] == "erro_agente"
    assert marcados == [tmp_path]
    assert "error_max_turns" in (tmp_path / IMAGE_FIXER_REPORT_FILE).read_text()


def test_relatorio_inclui_o_resumo_do_que_o_agente_fez(tmp_path, monkeypatch):
    (tmp_path / "PROMPT.txt").write_text("ok")
    monkeypatch.setattr(pipeline.state, "needs_processing", lambda job_dir: True)
    monkeypatch.setattr(pipeline, "scan_images", lambda job_dir: [])
    monkeypatch.setattr(
        pipeline, "run_agent",
        lambda job_dir, instrucoes: {
            "sucesso": True,
            "resultado": {"is_error": False, "subtype": "success",
                          "result": "Renomeei 3 fotos e juntei os PDFs em final.pdf."}})
    monkeypatch.setattr(pipeline, "_post_webhook", lambda report: True)
    monkeypatch.setattr(pipeline.state, "mark_processed", lambda job_dir: None)

    pipeline.process_job(tmp_path)

    texto = (tmp_path / IMAGE_FIXER_REPORT_FILE).read_text()
    assert "Renomeei 3 fotos e juntei os PDFs em final.pdf." in texto


def _pdf_com_paginas(caminho, n):
    writer = PdfWriter()
    for _ in range(n):
        writer.add_blank_page(width=595, height=842)
    with open(caminho, "wb") as fh:
        writer.write(fh)


@pytest.mark.skipif(shutil.which("gs") is None, reason="ghostscript nao instalado")
def test_duas_rodadas_nao_tratam_a_saida_do_pipeline_como_entrada(tmp_path, monkeypatch):
    """Integracao: scanify, ghostscript, pypdf e o estado rodam de verdade --
    so o agente e o webhook sao dublados.

    O limite de tamanho e reduzido (nao mockado) para ~1KB: assim o ghostscript
    roda pra valer e mesmo assim nao consegue deixar o PDF abaixo do limite, que
    e justamente o caso que gera '-comprimido.pdf' + '-parteN-de-M.pdf'. Com os
    5MB reais seria preciso empurrar dezenas de MB de ruido pelo gs duas vezes
    a cada execucao do teste, sem exercitar nenhuma linha a mais.
    """
    limite_mb = 0.001
    monkeypatch.setattr(pdf_compress, "IMAGE_FIXER_PDF_MAX_MB", limite_mb)
    monkeypatch.setattr(pdf_split, "_MAX_BYTES", int(limite_mb * 1024 * 1024))

    (tmp_path / "PROMPT.txt").write_text("organize os documentos")
    _pdf_com_paginas(tmp_path / "contrato.pdf", 12)

    monkeypatch.setattr(
        pipeline, "run_agent",
        lambda job_dir, instrucoes: {
            "sucesso": True,
            "resultado": {"is_error": False, "subtype": "success", "result": "ok"}})
    monkeypatch.setattr(pipeline, "_post_webhook", lambda report: True)

    primeira = pipeline.process_job(tmp_path)
    elegiveis_1 = set(pipeline.input_pdfs(tmp_path))
    gerados_1 = {p.name for p in tmp_path.glob("*.pdf")} - {"contrato.pdf"}

    assert primeira["status"] == "ok"
    assert gerados_1, "o pre-processamento precisa ter gerado PDFs proprios"
    assert elegiveis_1 == {tmp_path / "contrato.pdf"}

    # Segunda rodada, como quando o usuario solta mais um arquivo na pasta.
    (tmp_path / "anexo.txt").write_text("mais um documento")
    segunda = pipeline.process_job(tmp_path)
    elegiveis_2 = set(pipeline.input_pdfs(tmp_path))

    assert segunda["status"] == "ok"
    assert elegiveis_2 == elegiveis_1
    assert [Path(r["arquivo"]).name for r in segunda["pdf_results"]] == ["contrato.pdf"]
    assert not list(tmp_path.glob("*-comprimido-comprimido.pdf"))
    assert not list(tmp_path.glob("*-parte*-de-*-comprimido.pdf"))
