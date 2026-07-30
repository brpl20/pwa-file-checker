import os
import subprocess as sp

from src.config.settings import IMAGE_FIXER_REPORT_FILE
from src.utils.image_fixer import pipeline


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
