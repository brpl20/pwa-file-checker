import threading

import image_fixer_daemon as daemon
from src.config.settings import IMAGE_FIXER_RENAMER_SUBDIR
from src.utils.image_fixer import state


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


def test_on_job_ready_ignora_disparo_para_job_ja_em_processamento(monkeypatch, tmp_path):
    """O agente pode demorar mais que o debounce e os proprios arquivos que ele
    grava rearmam o timer -- dois `claude -p` na mesma pasta ao mesmo tempo nao
    pode acontecer."""
    liberado = threading.Event()
    comecou = threading.Event()
    chamadas = []

    def process_job_lento(job_dir):
        chamadas.append(job_dir)
        comecou.set()
        liberado.wait(timeout=5)
        return {"job": job_dir.name, "status": "ok"}

    monkeypatch.setattr(daemon, "process_job", process_job_lento)
    primeira = threading.Thread(target=daemon._on_job_ready, args=(tmp_path,))
    primeira.start()
    assert comecou.wait(timeout=5)

    daemon._on_job_ready(tmp_path)  # segundo disparo enquanto o primeiro roda

    liberado.set()
    primeira.join(timeout=5)
    assert chamadas == [tmp_path]


def test_on_job_ready_libera_o_job_mesmo_se_o_pipeline_explode(monkeypatch, tmp_path):
    chamadas = []

    def explode(job_dir):
        chamadas.append(job_dir)
        raise RuntimeError("falhou feio")

    monkeypatch.setattr(daemon, "process_job", explode)
    daemon._on_job_ready(tmp_path)
    daemon._on_job_ready(tmp_path)  # nao pode ficar travado pelo disparo anterior

    assert chamadas == [tmp_path, tmp_path]
    assert daemon._in_progress == set()


def test_sweep_processa_jobs_pendentes_deixados_com_o_daemon_fora(monkeypatch, tmp_path):
    pendente = tmp_path / "job-pendente"
    pendente.mkdir()
    (pendente / "foto.jpg").write_bytes(b"x")
    em_dia = tmp_path / "job-em-dia"
    em_dia.mkdir()
    (em_dia / "foto.jpg").write_bytes(b"x")
    state.mark_processed(em_dia)
    (tmp_path / "solto.txt").write_text("nao e job")

    monkeypatch.setattr(daemon, "IMAGE_FIXER_DIR", tmp_path)
    processados = []
    monkeypatch.setattr(daemon, "_on_job_ready", processados.append)

    daemon._sweep_pending_jobs()

    assert processados == [pendente]


def test_sweep_processa_jobs_pendentes_dentro_do_container_renamer(monkeypatch, tmp_path):
    container = tmp_path / IMAGE_FIXER_RENAMER_SUBDIR
    pendente = container / "NOTAS FISCAIS"
    pendente.mkdir(parents=True)
    (pendente / "nfse.pdf").write_bytes(b"x")
    em_dia = container / "OUTRO JOB"
    em_dia.mkdir(parents=True)
    (em_dia / "nfse.pdf").write_bytes(b"x")
    state.mark_processed(em_dia)

    monkeypatch.setattr(daemon, "IMAGE_FIXER_DIR", tmp_path)
    processados = []
    monkeypatch.setattr(daemon, "_on_job_ready", processados.append)

    daemon._sweep_pending_jobs()

    assert processados == [pendente]


def test_sweep_nao_quebra_se_a_pasta_base_nao_existe(monkeypatch, tmp_path):
    monkeypatch.setattr(daemon, "IMAGE_FIXER_DIR", tmp_path / "nao-existe")
    daemon._sweep_pending_jobs()  # nao deve levantar
