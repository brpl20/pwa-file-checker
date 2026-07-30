import threading
import time

from src.utils.image_fixer import watcher


def test_job_root_for_mapeia_caminho_aninhado_para_filho_direto(monkeypatch, tmp_path):
    monkeypatch.setattr(watcher, "IMAGE_FIXER_DIR", tmp_path)
    evento = str(tmp_path / "job-x" / "sub" / "arquivo.jpg")
    assert watcher.job_root_for(evento) == tmp_path / "job-x"


def test_job_root_for_none_fora_da_base(monkeypatch, tmp_path):
    monkeypatch.setattr(watcher, "IMAGE_FIXER_DIR", tmp_path)
    assert watcher.job_root_for("/outro/lugar/arquivo.jpg") is None


def test_job_root_for_none_para_nome_de_topo_proprio_do_pipeline(monkeypatch, tmp_path):
    monkeypatch.setattr(watcher, "IMAGE_FIXER_DIR", tmp_path)
    monkeypatch.setattr(watcher, "_OWNED_NAMES", {".image-fixer-scans"})
    evento = str(tmp_path / ".image-fixer-scans" / "foto.jpg")
    assert watcher.job_root_for(evento) is None


def test_is_owned_path_true_para_arquivo_de_estado(monkeypatch, tmp_path):
    monkeypatch.setattr(watcher, "IMAGE_FIXER_DIR", tmp_path)
    monkeypatch.setattr(watcher, "_OWNED_NAMES", {".image-fixer-state.json"})
    evento = str(tmp_path / "job-x" / ".image-fixer-state.json")
    assert watcher.is_owned_path(evento) is True


def test_is_owned_path_false_para_arquivo_normal(monkeypatch, tmp_path):
    monkeypatch.setattr(watcher, "IMAGE_FIXER_DIR", tmp_path)
    monkeypatch.setattr(watcher, "_OWNED_NAMES", {".image-fixer-state.json"})
    evento = str(tmp_path / "job-x" / "foto.jpg")
    assert watcher.is_owned_path(evento) is False


def test_debounced_handler_dispara_apos_periodo_de_silencio(monkeypatch, tmp_path):
    monkeypatch.setattr(watcher, "IMAGE_FIXER_DIR", tmp_path)
    monkeypatch.setattr(watcher, "_OWNED_NAMES", set())
    chamado = threading.Event()
    jobs_recebidos = []

    def on_ready(job_dir):
        jobs_recebidos.append(job_dir)
        chamado.set()

    handler = watcher.DebouncedJobHandler(on_ready, debounce_seconds=0.05)
    handler._handle(str(tmp_path / "job-x" / "foto.jpg"))

    assert chamado.wait(timeout=1.0)
    assert jobs_recebidos == [tmp_path / "job-x"]


def test_debounced_handler_reinicia_o_timer_a_cada_evento(monkeypatch, tmp_path):
    monkeypatch.setattr(watcher, "IMAGE_FIXER_DIR", tmp_path)
    monkeypatch.setattr(watcher, "_OWNED_NAMES", set())
    chamadas = []

    handler = watcher.DebouncedJobHandler(chamadas.append, debounce_seconds=0.1)
    handler._handle(str(tmp_path / "job-x" / "a.jpg"))
    time.sleep(0.06)
    handler._handle(str(tmp_path / "job-x" / "b.jpg"))  # reinicia antes dos 0.1s originais vencerem
    time.sleep(0.06)
    assert chamadas == []  # ainda nao passou 0.1s desde o segundo evento

    time.sleep(0.1)
    assert chamadas == [tmp_path / "job-x"]


def test_debounced_handler_ignora_disparo_obsoleto_de_timer_substituido(monkeypatch, tmp_path):
    """Se um timer mais novo ja assumiu o job no dict, um _fire() de um timer
    antigo (que perdeu a corrida contra cancel(), ver comentario em _fire) nao
    pode nem chamar on_ready nem remover a entrada do timer vigente."""
    monkeypatch.setattr(watcher, "IMAGE_FIXER_DIR", tmp_path)
    monkeypatch.setattr(watcher, "_OWNED_NAMES", set())
    chamadas = []

    handler = watcher.DebouncedJobHandler(chamadas.append, debounce_seconds=10)
    job_dir = tmp_path / "job-x"
    timer_novo = object()  # representa um timer mais novo, ja no lugar do antigo
    handler._timers[job_dir] = timer_novo

    handler._fire(job_dir)  # chamado fora de uma thread Timer real: disparo obsoleto

    assert chamadas == []
    assert handler._timers[job_dir] is timer_novo
