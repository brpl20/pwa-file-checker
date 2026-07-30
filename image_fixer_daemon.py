#!/usr/bin/env python3
"""Daemon persistente do IMAGE-FIXER: observa IMAGE_FIXER_DIR e processa jobs
com debounce de 5 minutos. Roda para sempre (systemd --user, Type=simple).
"""
import logging
import signal
import sys
import time
from pathlib import Path

script_dir = Path(__file__).resolve().parent
sys.path.insert(0, str(script_dir))

from src.config.settings import validate_paths  # noqa: E402
from src.utils.image_fixer.pipeline import process_job  # noqa: E402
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


def _stop(signum, frame):
    global _running
    logger.info("Sinal de parada recebido, encerrando...")
    _running = False


def _on_job_ready(job_dir: Path) -> None:
    logger.info(f"Job pronto para processar: {job_dir.name}")
    try:
        report = process_job(job_dir)
        logger.info(f"Job {job_dir.name}: status={report['status']}")
    except Exception:
        logger.exception(f"Falha processando job {job_dir.name}")


def main() -> None:
    validate_paths()
    logger.info("=== IMAGE-FIXER daemon iniciado ===")
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)

    observer = start_watching(_on_job_ready)
    try:
        while _running:
            time.sleep(1)
    finally:
        observer.stop()
        observer.join()
        logger.info("=== IMAGE-FIXER daemon encerrado ===")


if __name__ == "__main__":
    main()
