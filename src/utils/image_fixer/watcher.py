"""Observer + debounce por job: so processa depois de N segundos sem novidade."""
from __future__ import annotations

import logging
import threading
from pathlib import Path

from watchdog.events import FileSystemEventHandler
from watchdog.observers import Observer

from src.config.settings import (
    IMAGE_FIXER_DEBOUNCE_SECONDS,
    IMAGE_FIXER_DIR,
    IMAGE_FIXER_RENAMER_SUBDIR,
)
from src.utils.image_fixer.state import is_generated_name, is_generated_path

logger = logging.getLogger(__name__)


def job_root_for(event_path: str) -> Path | None:
    """Mapeia o caminho de um evento para a subpasta de job. Filho direto de
    IMAGE_FIXER_DIR, exceto quando o filho direto e a subpasta container
    (IMAGE_FIXER_RENAMER_SUBDIR): ai o job e a subpasta *dela* (um nivel a
    mais), pois 000-RENAMER em si nunca e um job. None se o evento for na
    propria IMAGE_FIXER_DIR, fora dela, num nome de topo que o pipeline
    possui, ou direto dentro do container sem estar numa subpasta."""
    path = Path(event_path)
    try:
        rel = path.relative_to(IMAGE_FIXER_DIR)
    except ValueError:
        return None
    if not rel.parts:
        return None
    if is_generated_name(rel.parts[0]):
        return None
    if rel.parts[0] == IMAGE_FIXER_RENAMER_SUBDIR:
        if len(rel.parts) < 2 or is_generated_name(rel.parts[1]):
            return None
        job_dir = IMAGE_FIXER_DIR / rel.parts[0] / rel.parts[1]
        # Com so 2 partes o segundo componente pode ser um arquivo solto direto
        # no container (ignorar) ou a propria subpasta de job sendo criada
        # (valido) -- o path sozinho nao diferencia, so o disco. Com 3+ partes
        # nao ha ambiguidade: o evento ja esta dentro de uma subpasta de job.
        if len(rel.parts) == 2 and not job_dir.is_dir():
            return None
        return job_dir
    return IMAGE_FIXER_DIR / rel.parts[0]


def is_owned_path(event_path: str) -> bool:
    """True se o evento veio de arquivo/pasta que o proprio pipeline gera --
    inclusive os PDFs de saida (-comprimido.pdf, -parteN-de-M.pdf). Sem isso o
    debounce se reinicia a cada gravacao do proprio pipeline."""
    path = Path(event_path)
    try:
        rel = path.relative_to(IMAGE_FIXER_DIR)
    except ValueError:
        return False
    return is_generated_path(rel.parts)


class DebouncedJobHandler(FileSystemEventHandler):
    """Reinicia um temporizador por job a cada evento; dispara on_ready(job_dir)
    quando um job fica debounce_seconds sem novidade."""

    def __init__(self, on_ready, debounce_seconds: float = IMAGE_FIXER_DEBOUNCE_SECONDS):
        self._on_ready = on_ready
        self._debounce_seconds = debounce_seconds
        self._timers: dict[Path, threading.Timer] = {}
        self._lock = threading.Lock()

    def _handle(self, event_path: str) -> None:
        if is_owned_path(event_path):
            return
        job_dir = job_root_for(event_path)
        if job_dir is None:
            return
        with self._lock:
            existente = self._timers.get(job_dir)
            if existente is not None:
                existente.cancel()
            timer = threading.Timer(self._debounce_seconds, self._fire, args=(job_dir,))
            timer.daemon = True
            self._timers[job_dir] = timer
            timer.start()

    def _fire(self, job_dir: Path) -> None:
        # threading.Timer.run() executa a funcao dentro da propria thread do
        # Timer, entao current_thread() aqui e o Timer que acabou de disparar.
        # Um novo evento pode ter chegado entre o Timer vencer o wait() e
        # esta funcao conseguir o lock, substituindo a entrada do dict por um
        # timer mais novo (reiniciando o debounce). So removemos/disparamos
        # se ainda formos o timer vigente para este job; senao e um disparo
        # obsoleto e quem deve notificar e o timer mais novo.
        with self._lock:
            if self._timers.get(job_dir) is not threading.current_thread():
                return
            self._timers.pop(job_dir, None)
        self._on_ready(job_dir)

    def on_created(self, event):
        self._handle(event.src_path)

    def on_modified(self, event):
        self._handle(event.src_path)

    def on_moved(self, event):
        self._handle(event.dest_path)


def start_watching(on_ready) -> Observer:
    """Sobe o observer recursivo em IMAGE_FIXER_DIR. Quem chamar deve chamar
    .stop() e .join() no Observer devolvido ao encerrar."""
    IMAGE_FIXER_DIR.mkdir(parents=True, exist_ok=True)
    handler = DebouncedJobHandler(on_ready)
    observer = Observer()
    observer.schedule(handler, str(IMAGE_FIXER_DIR), recursive=True)
    observer.start()
    logger.info(f"Observando {IMAGE_FIXER_DIR} (debounce={IMAGE_FIXER_DEBOUNCE_SECONDS}s)")
    return observer
