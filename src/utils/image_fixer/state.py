"""Marcador de idempotencia por job -- so reprocessa se algo mudou desde a
ultima rodada."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Iterable

from src.config.settings import (
    IMAGE_FIXER_REPORT_FILE,
    IMAGE_FIXER_SCANS_DIR,
    IMAGE_FIXER_STATE_FILE,
    IMAGE_FIXER_STATUS_PREFIX,
)

# Nomes fixos que o pipeline cria em toda pasta de job.
OWNED_NAMES = {IMAGE_FIXER_STATE_FILE, IMAGE_FIXER_REPORT_FILE, IMAGE_FIXER_SCANS_DIR}

# Saidas de PDF: o nome depende do arquivo de origem ('contrato.pdf' vira
# 'contrato-comprimido.pdf' e 'contrato-comprimido-parte1-de-3.pdf'), entao aqui
# nao da pra usar um conjunto fixo -- e padrao, nao nome.
_GENERATED_PDF_RE = re.compile(r'-(comprimido|parte\d+-de-\d+)\.pdf$', re.IGNORECASE)


def is_generated_name(name: str) -> bool:
    """True se `name` (um componente de caminho) for coisa que o proprio
    pipeline gerou, e nao entrada de verdade do job.

    Fonte unica de verdade de "isso e meu, nao e input": usada por
    `source_files()` aqui, por `watcher.is_owned_path()`/`watcher.job_root_for()`
    e pelo `pipeline` na hora de escolher quais PDFs comprimir. Sem isso o
    pipeline reprocessa a propria saida (doc-comprimido-comprimido.pdf...) e o
    watcher acorda sozinho a cada arquivo que ele mesmo grava.
    """
    return (name in OWNED_NAMES
            or name.startswith(IMAGE_FIXER_STATUS_PREFIX)
            or bool(_GENERATED_PDF_RE.search(name)))


def is_generated_path(parts: Iterable[str]) -> bool:
    """True se qualquer componente do caminho relativo for gerado pelo pipeline."""
    return any(is_generated_name(parte) for parte in parts)


def state_path_for(job_dir: Path) -> Path:
    return job_dir / IMAGE_FIXER_STATE_FILE


def source_files(job_dir: Path) -> list[Path]:
    """Arquivos que contam como entrada do job -- tudo que o pipeline nao gerou."""
    resultado = []
    for path in job_dir.rglob('*'):
        if not path.is_file():
            continue
        if is_generated_path(path.relative_to(job_dir).parts):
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
