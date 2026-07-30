"""Marcador de idempotencia por job -- so reprocessa se algo mudou desde a
ultima rodada."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Iterable

from src.config.settings import (
    IMAGE_FIXER_REPORT_FILE,
    IMAGE_FIXER_SCANS_DIR,
    IMAGE_FIXER_STATE_FILE,
)

OWNED_NAMES = {IMAGE_FIXER_STATE_FILE, IMAGE_FIXER_REPORT_FILE, IMAGE_FIXER_SCANS_DIR}


def state_path_for(job_dir: Path) -> Path:
    return job_dir / IMAGE_FIXER_STATE_FILE


def source_files(job_dir: Path) -> list[Path]:
    """Arquivos que contam como entrada do job -- tudo que o pipeline nao gerou."""
    resultado = []
    for path in job_dir.rglob('*'):
        if not path.is_file():
            continue
        if OWNED_NAMES & set(path.relative_to(job_dir).parts):
            continue
        resultado.append(path)
    return resultado


def _latest_mtime(paths: Iterable[Path]) -> float:
    mtimes = [p.stat().st_mtime for p in paths]
    return max(mtimes) if mtimes else 0.0


def needs_processing(job_dir: Path) -> bool:
    """True se houver arquivo de entrada mais novo que a ultima rodada registrada."""
    arquivos = source_files(job_dir)
    if not arquivos:
        return False
    estado = state_path_for(job_dir)
    if not estado.exists():
        return True
    try:
        ultima = json.loads(estado.read_text(encoding='utf-8'))['last_processed_mtime']
    except (json.JSONDecodeError, KeyError, OSError):
        return True
    return _latest_mtime(arquivos) > ultima


def mark_processed(job_dir: Path) -> None:
    arquivos = source_files(job_dir)
    state_path_for(job_dir).write_text(
        json.dumps({'last_processed_mtime': _latest_mtime(arquivos)}),
        encoding='utf-8',
    )
