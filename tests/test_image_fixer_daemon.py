import image_fixer_daemon as daemon


def test_on_job_ready_nao_propaga_excecao_do_pipeline(monkeypatch, tmp_path):
    def explode(job_dir):
        raise RuntimeError("falhou feio")

    monkeypatch.setattr(daemon, "process_job", explode)
    daemon._on_job_ready(tmp_path)  # nao deve levantar


def test_on_job_ready_chama_process_job_com_o_job_dir(monkeypatch, tmp_path):
    recebido = []
    monkeypatch.setattr(
        daemon, "process_job",
        lambda job_dir: recebido.append(job_dir) or {"job": job_dir.name, "status": "ok"})
    daemon._on_job_ready(tmp_path)
    assert recebido == [tmp_path]


def test_stop_desliga_a_flag_de_execucao():
    daemon._running = True
    daemon._stop(None, None)
    assert daemon._running is False
