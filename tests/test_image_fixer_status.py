from src.utils.image_fixer import pipeline, state, status


def test_classifica_falta_de_credito():
    assert status.classificar_erro(
        "error_during_execution: Credit balance is too low") == status.SEM_CREDITOS
    assert status.classificar_erro(
        "You've hit your limit · resets 5pm") == status.SEM_CREDITOS
    assert status.classificar_erro("API Error: 429 rate_limit_error") == status.SEM_CREDITOS


def test_classifica_login_e_cli_ausente():
    assert status.classificar_erro(
        "Invalid API key · Please run /login") == status.ERRO_CLAUDE
    assert status.classificar_erro(
        "FileNotFoundError: [Errno 2] No such file or directory: 'claude'") == status.ERRO_CLAUDE


def test_erro_do_proprio_job_nao_e_de_conta():
    assert status.classificar_erro("timeout") is None
    assert status.classificar_erro("nao achei NFSE_429_630046391.pdf") is None
    assert status.classificar_erro(None) is None


def test_write_status_troca_o_arquivo_anterior(tmp_path):
    status.write_status(status.ONLINE, base_dir=tmp_path)
    alvo = status.write_status(status.SEM_CREDITOS, "credit balance", base_dir=tmp_path)
    arquivos = [p.name for p in tmp_path.iterdir()]
    assert arquivos == [alvo.name]
    assert "SEM CREDITOS" in alvo.name
    texto = alvo.read_text(encoding="utf-8")
    assert "Ultima verificacao" in texto and "credit balance" in texto


def test_arquivo_de_status_nao_vira_job():
    assert state.is_generated_name("_STATUS DO SISTEMA - ONLINE.txt")


def test_erro_de_conta_nao_marca_o_job(tmp_path, monkeypatch):
    job = tmp_path / "NF"
    job.mkdir()
    (job / "prompt.txt").write_text("renomeie")
    (job / "a.pdf").write_bytes(b"x")
    monkeypatch.setattr(pipeline, "scan_images", lambda job_dir: [])
    monkeypatch.setattr(pipeline, "input_pdfs", lambda job_dir: [])
    monkeypatch.setattr(pipeline, "_post_webhook", lambda report: True)
    monkeypatch.setattr(pipeline, "run_agent", lambda job_dir, instr: {
        "sucesso": False, "erro": "error_during_execution: Credit balance is too low"})

    report = pipeline.process_job(job)

    assert report["erro_conta"] == status.SEM_CREDITOS
    assert state.needs_processing(job)  # continua pendente para a retentativa
    relatorio = (job / "_RELATORIO-IMAGE-FIXER.md").read_text(encoding="utf-8")
    assert "SISTEMA INDISPONIVEL" in relatorio
    assert "Toque em algum arquivo" not in relatorio


def test_erro_comum_do_agente_marca_o_job(tmp_path, monkeypatch):
    job = tmp_path / "NF"
    job.mkdir()
    (job / "prompt.txt").write_text("renomeie")
    monkeypatch.setattr(pipeline, "scan_images", lambda job_dir: [])
    monkeypatch.setattr(pipeline, "input_pdfs", lambda job_dir: [])
    monkeypatch.setattr(pipeline, "_post_webhook", lambda report: True)
    monkeypatch.setattr(pipeline, "run_agent", lambda job_dir, instr: {
        "sucesso": False, "erro": "timeout", "progresso": []})

    report = pipeline.process_job(job)

    assert report["erro_conta"] is None
    assert not state.needs_processing(job)
