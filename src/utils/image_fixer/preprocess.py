"""Efeito de scanner nas imagens de um job -- roda antes do agente, e barato
e nao precisa de julgamento."""
from __future__ import annotations

import logging
from pathlib import Path

from src.config.settings import IMAGE_FIXER_IMAGE_EXTENSIONS, IMAGE_FIXER_SCANS_DIR
from src.utils.scanify import process as scanify_process

logger = logging.getLogger(__name__)


def scan_images(job_dir: Path) -> list[dict]:
    """Roda o scanify em toda imagem diretamente dentro de job_dir (nao entra
    em subpastas -- inclusive ignora .image-fixer-scans/ por nao ser arquivo
    no nivel de job_dir). Devolve a lista de dicts que o scanify retorna."""
    out_dir = job_dir / IMAGE_FIXER_SCANS_DIR
    out_dir.mkdir(exist_ok=True)
    resultados = []
    for path in sorted(job_dir.iterdir()):
        if not path.is_file():
            continue
        if path.suffix.lower() not in IMAGE_FIXER_IMAGE_EXTENSIONS:
            continue
        info = scanify_process(str(path), str(out_dir))
        resultados.append(info)
        if info['nivel'] == 'erro':
            logger.warning(f"scanify falhou em {path.name}: {info.get('mensagem')}")
        else:
            logger.info(f"scanify: {path.name} -> {info['saida']} (nivel={info['nivel']})")
    return resultados
