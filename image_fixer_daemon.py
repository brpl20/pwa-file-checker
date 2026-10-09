#!/usr/bin/env python3
"""Daemon persistente do IMAGE-FIXER: observa IMAGE_FIXER_DIR e processa jobs
com debounce de 5 minutos. Roda para sempre (systemd --user, Type=simple).
"""
import logging
import signal
import sys
import threading
import time
from pathlib import Path

script_dir = Path(__file__).resolve().parent
sys.path.insert(0, str(script_dir))

from src.config.settings import (  # noqa: E402
    IMAGE_FIXER_DIR,
    IMAGE_FIXER_HEARTBEAT_SECONDS,
    IMAGE_FIXER_RENAMER_SUBDIR,
    validate_paths,
)
from src.utils.image_fixer import status  # noqa: E402
from src.utils.image_fixer.pipeline import process_job  # noqa: E402
from src.utils.image_fixer.state import is_generated_name, needs_processing  # noqa: E402
from src.utils.image_fixer.watcher import start_watching  # noqa: E402

LOG_FILE = script_dir / "image_fixer_daemon.log"
logging.basicConfig(
    filename=str(LOG_FILE),
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logging.getLogger().addHandler(logging.StreamHandler(sys.stdout))
logger = logging.getLogger(__name__)

_running = True

# Jobs sendo processados agora. Os timers do watcher disparam em threads
# proprias e o agente demora ate 600s enquanto o debounce e de 300s -- sem esta
# trava, os arquivos que o proprio agente grava rearmam o debounce e um segundo
# `claude -p --permission-mode bypassPermissions` comeca na mesma pasta enquanto
# o primeiro ainda escreve nela. Cobre tambem a varredura inicial.
_in_progress: set[Path] = set()
_in_progress_lock = threading.Lock()

# Estado mostrado ao usuario no arquivo de status (ver status.py). Muda quando
# um job revela que o Claude esta sem credito/login, e volta a ONLINE quando um
# job chega ao agente sem esse tipo de erro.
_estado = status.ONLINE
_detalhe = ''
_estado_lock = threading.Lock()

# Uma varredura por vez: o heartbeat dispara a de retentativa em thread propria.
_sweep_lock = threading.Lock()


def _set_status(estado: str, detalhe: str = '') -> None:
    global _estado, _detalhe
    with _estado_lock:
        mudou = estado != _estado
        _estado, _detalhe = estado, detalhe
    if mudou:
        logger.info(f"Status do sistema: {estado}")
    status.write_status(estado, detalhe)


def _status_atual() -> tuple[str, str]:
    with _estado_lock:
        return _estado, _detalhe


def _stop(signum, frame):
    global _running
    logger.info("Sinal de parada recebido, encerrando...")
    _running = False


def _on_job_ready(job_dir: Path) -> None:
    with _in_progress_lock:
        if job_dir in _in_progress:
            logger.warning(
                f"Job {job_dir.name} ja esta em processamento, ignorando este disparo")
            return
        _in_progress.add(job_dir)
    logger.info(f"Job pronto para processar: {job_dir.name}")
    try:
        report = process_job(job_dir)
        logger.info(f"Job {job_dir.name}: status={report['status']}")
        conta = report.get('erro_conta')
        if conta:
            agent_result = report.get('agent_result') or {}
            _set_status(conta, report.get('erro') or agent_result.get('erro') or '')
        elif report['status'] in ('ok', 'erro_agente'):
            # O agente rodou e respondeu: o Claude esta disponivel.
            _set_status(status.ONLINE)
    except Exception:
        logger.exception(f"Falha processando job {job_dir.name}")
    finally:
        with _in_progress_lock:
            _in_progress.discard(job_dir)


def _job_candidates() -> list[Path]:
    """Pastas candidatas a job na varredura inicial: filhas diretas de
    IMAGE_FIXER_DIR, exceto a subpasta container (IMAGE_FIXER_RENAMER_SUBDIR),
    cujas *subpastas* entram no lugar dela -- mesma regra de
    watcher.job_root_for."""
    resultado = []
    for entry in sorted(p for p in IMAGE_FIXER_DIR.iterdir() if p.is_dir()):
        if is_generated_name(entry.name):
            continue
        if entry.name == IMAGE_FIXER_RENAMER_SUBDIR:
            resultado.extend(
                p for p in sorted(entry.iterdir())
                if p.is_dir() and not is_generated_name(p.name))
            continue
        resultado.append(entry)
    return resultado


def _sweep_pending_jobs() -> int:
    """Processa na hora os jobs largados enquanto o daemon estava fora.

    Reboot, `systemctl restart` ou crash: a pasta ja esta la e o inotify nunca
    vai gerar evento pra ela, entao sem esta varredura o job fica parado pra
    sempre. Nao entra no debounce -- o daemon acabou de subir, ninguem esta
    copiando arquivo neste instante."""
    if not _sweep_lock.acquire(blocking=False):
        return 0
    try:
        return _sweep_pending_jobs_locked()
    finally:
        _sweep_lock.release()


def _sweep_pending_jobs_locked() -> int:
    try:
        candidatos = _job_candidates()
    except OSError:
        logger.exception(f"Varredura inicial: nao consegui listar {IMAGE_FIXER_DIR}")
        return 0

    pendentes = 0
    for job_dir in candidatos:
        try:
            pendente = needs_processing(job_dir)
        except OSError:
            logger.exception(f"Varredura inicial: nao consegui avaliar {job_dir.name}")
            continue
        if not pendente:
            continue
        pendentes += 1
        logger.info(f"Varredura: {job_dir.name} tem novidade, processando agora")
        _on_job_ready(job_dir)
    return pendentes


def _heartbeat() -> None:
    """Regrava a hora no arquivo de status. Fora do ONLINE, retenta os jobs
    que ficaram para tras por falta de credito/login -- e assim que o sistema
    volta sozinho quando o Claude e liberado. Em thread propria para nao
    travar o loop principal (e o SIGTERM) durante um job de ate 10 minutos."""
    estado, detalhe = _status_atual()
    status.write_status(estado, detalhe)
    if estado == status.ONLINE:
        return

    def _retentar():
        if _sweep_pending_jobs() == 0 and _status_atual()[0] != status.ONLINE:
            # Nada mais pendente: nao ha como saber se o Claude voltou, mas
            # tambem nao ha job travado -- o proximo job confirma.
            _set_status(status.ONLINE)

    threading.Thread(target=_retentar, name='retentativa', daemon=True).start()


def main() -> None:
    validate_paths()
    logger.info("=== IMAGE-FIXER daemon iniciado ===")
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)

    # Observer primeiro: assim nada que chegar durante a varredura se perde.
    observer = start_watching(_on_job_ready)
    _set_status(status.ONLINE)
    threading.Thread(target=_sweep_pending_jobs, name='varredura-inicial',
                     daemon=True).start()
    proximo_heartbeat = time.monotonic() + IMAGE_FIXER_HEARTBEAT_SECONDS
    try:
        while _running:
            time.sleep(1)
            if time.monotonic() >= proximo_heartbeat:
                proximo_heartbeat = time.monotonic() + IMAGE_FIXER_HEARTBEAT_SECONDS
                _heartbeat()
    finally:
        observer.stop()
        observer.join()
        status.write_status(status.OFFLINE)
        logger.info("=== IMAGE-FIXER daemon encerrado ===")


if __name__ == "__main__":
    main()
