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


def build_instructions(job_dir: Path, prompt_text: str, preprocess_summary: str,
                        is_renamer: bool = False) -> str:
    aviso_renamer = (
        "Este e um job de RENOMEACAO EM LOTE: as instrucoes do usuario abaixo sao um "
        "padrao fixo de nome de arquivo, nao uma lista de tarefas livres. Aplique esse "
        "padrao a TODOS os arquivos de entrada da pasta, um por um, sem pular nenhum. "
        "Leia o conteudo de cada arquivo para extrair os dados que o padrao pede. Se a "
        "competencia (mes/ano) nao estiver clara no conteudo do documento, rode `stat` "
        "no arquivo e use a data de insercao dele na pasta como pista.\n\n"
        if is_renamer else ""
    )
    return (
        "Voce esta restrito a esta pasta e so pode organizar arquivos dentro dela.\n"
        "Ignore .image-fixer-state.json, _RELATORIO-IMAGE-FIXER.md e a pasta "
        ".image-fixer-scans -- sao gerados pelo pipeline.\n\n"
        f"{aviso_renamer}"
        f"Instrucoes do usuario para este job:\n{prompt_text}\n\n"
        f"Pre-processamento ja feito nesta pasta:\n{preprocess_summary}\n\n"
        "Execute o que as instrucoes pedirem (renomear, ordenar, juntar PDFs, "
        "descartar versao que ficou ruim etc.). Ao final, responda em JSON "
        "com um resumo curto do que voce fez."
    )


def payload_error(payload) -> str | None:
    """Le o proprio veredito do `claude -p --output-format json`.

    O payload real tem `is_error` (bool) e `subtype` ('success' quando a rodada
    concluiu, 'error_max_turns'/'error_during_execution'... quando nao). Sair
    com codigo 0 e JSON valido NAO significa que o agente fez o trabalho --
    checado contra a saida real do CLI. Devolve None quando esta tudo certo,
    ou uma mensagem de erro util."""
    if not isinstance(payload, dict):
        return None
    subtype = payload.get('subtype')
    if not payload.get('is_error') and subtype in (None, 'success'):
        return None

    detalhes = []
    errors = payload.get('errors')
    if isinstance(errors, (list, tuple)):
        detalhes.extend(str(e) for e in errors if e)
    elif errors:
        detalhes.append(str(errors))
    for chave in ('error', 'api_error_status', 'result'):
        valor = payload.get(chave)
        if isinstance(valor, str) and valor.strip():
            detalhes.append(valor.strip())
    rotulo = subtype or payload.get('terminal_reason') or 'is_error=true'
    texto = '; '.join(dict.fromkeys(detalhes))
    return f"{rotulo}: {texto}" if texto else str(rotulo)


def result_summary(agent_result: dict) -> str:
    """Resumo em texto que o agente devolveu (campo `result` do payload) --
    e isso que um humano quer ler no relatorio do job."""
    payload = agent_result.get('resultado')
    if isinstance(payload, str):
        return payload.strip()
    if isinstance(payload, dict):
        texto = payload.get('result')
        if isinstance(texto, str):
            return texto.strip()
    return ''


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

    try:
        payload = json.loads(result.stdout)
    except (json.JSONDecodeError, TypeError):
        payload = None

    if result.returncode != 0:
        # Mesmo saindo != 0 o CLI costuma imprimir o JSON com o motivo; ele diz
        # mais que o stderr (que vem vazio, p.ex., em error_max_turns).
        erro = (payload_error(payload) or (result.stderr or '').strip()
                or f"claude -p saiu com codigo {result.returncode}")
        logger.error(f"claude -p falhou em {job_dir}: {erro}")
        resposta = {'sucesso': False, 'erro': erro}
        if payload is not None:
            resposta['resultado'] = payload
        return resposta

    if payload is None:
        logger.error(f"claude -p devolveu saida nao-JSON em {job_dir}")
        return {'sucesso': False, 'erro': 'saida invalida', 'bruto': result.stdout}

    erro = payload_error(payload)
    if erro:
        logger.error(f"claude -p terminou com erro em {job_dir}: {erro}")
        return {'sucesso': False, 'erro': erro, 'resultado': payload}

    return {'sucesso': True, 'resultado': payload}
