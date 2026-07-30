"""Chama o Claude Code headless para organizar um job conforme o PROMPT."""
from __future__ import annotations

import json
import logging
import subprocess
from pathlib import Path

from src.config.settings import IMAGE_FIXER_PROMPT_EXTS, IMAGE_FIXER_PROMPT_STEMS

logger = logging.getLogger(__name__)

_TIMEOUT_SECONDS = 600


def find_prompt_file(job_dir: Path) -> Path | None:
    for path in sorted(job_dir.iterdir()):
        if not path.is_file():
            continue
        stem, ext = path.stem.lower(), path.suffix.lower()
        if stem in IMAGE_FIXER_PROMPT_STEMS and ext in IMAGE_FIXER_PROMPT_EXTS:
            return path
    return None


def build_instructions(job_dir: Path, prompt_text: str, preprocess_summary: str) -> str:
    return (
        "Voce esta restrito a esta pasta e so pode organizar arquivos dentro dela.\n"
        "Ignore .image-fixer-state.json, _RELATORIO-IMAGE-FIXER.md e a pasta "
        ".image-fixer-scans -- sao gerados pelo pipeline.\n\n"
        f"Instrucoes do usuario para este job:\n{prompt_text}\n\n"
        f"Pre-processamento ja feito nesta pasta:\n{preprocess_summary}\n\n"
        "Execute o que as instrucoes pedirem (renomear, ordenar, juntar PDFs, "
        "descartar versao que ficou ruim etc.). Ao final, responda em JSON "
        "com um resumo curto do que voce fez."
    )


def run_agent(job_dir: Path, instructions: str) -> dict:
    """Roda `claude -p` restrito a job_dir. Ver nota de seguranca no plano de
    implementacao (Task 6) sobre --permission-mode bypassPermissions."""
    try:
        result = subprocess.run(
            [
                'claude', '-p', instructions,
                '--add-dir', str(job_dir),
                '--tools', 'Read,Write,Edit,Bash',
                '--permission-mode', 'bypassPermissions',
                '--output-format', 'json',
            ],
            cwd=str(job_dir),
            capture_output=True, text=True, timeout=_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired:
        logger.error(f"claude -p estourou o timeout em {job_dir}")
        return {'sucesso': False, 'erro': 'timeout'}

    if result.returncode != 0:
        logger.error(f"claude -p falhou em {job_dir}: {result.stderr}")
        return {'sucesso': False, 'erro': result.stderr}

    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError:
        logger.error(f"claude -p devolveu saida nao-JSON em {job_dir}")
        return {'sucesso': False, 'erro': 'saida invalida', 'bruto': result.stdout}

    return {'sucesso': True, 'resultado': payload}
