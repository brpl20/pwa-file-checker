"""Transforma o que um job aprendeu em proposta de melhoria do scanify.

Roda em paralelo ao pipeline e sem teto de tempo: o teto de
IMAGE_FIXER_AGENT_TIMEOUT_SECONDS e so do agente que processa as imagens do
cliente, que nao pode ficar esperando por isto.

O trabalho acontece sempre num `git worktree` descartavel, nunca no checkout
principal -- o daemon roda concorrente com o usuario editando o repo, e um
`git checkout` no diretorio dele atropelaria o que estivesse aberto.
"""
from __future__ import annotations

import json
import logging
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from src.utils.image_fixer.agent import result_summary

logger = logging.getLogger(__name__)

REPO_DIR = Path(__file__).resolve().parents[3]
BRANCH_PREFIX = 'scanify/auto-'
SCANIFY_PKG = 'src/utils/scanify'
SCANIFY_TESTS = 'tests/test_scanify_*.py'

_BLOCO_JSON = re.compile(r'\{.*\}', re.DOTALL)


def extrair_melhoria(agent_result: dict) -> str | None:
    """Le o campo `melhoria_scanify` que build_instructions pediu ao agente.

    O agente responde texto livre com um bloco JSON no meio (as vezes cercado
    por ```json, as vezes cru), entao aqui pega o maior bloco entre chaves e
    tenta parsear."""
    if not agent_result.get('sucesso'):
        return None
    texto = result_summary(agent_result)
    match = _BLOCO_JSON.search(texto)
    if not match:
        return None
    try:
        dados = json.loads(match.group(0))
    except json.JSONDecodeError:
        return None
    if not isinstance(dados, dict):
        return None
    melhoria = dados.get('melhoria_scanify')
    if isinstance(melhoria, str) and melhoria.strip():
        return melhoria.strip()
    return None


def nome_da_branch(job_name: str, data: str) -> str:
    """Nome de job vem de pasta do OneDrive -- acento, espaco, parenteses. O
    git recusa boa parte disso, entao sobra so o que e seguro."""
    slug = re.sub(r'[^a-z0-9]+', '-', job_name.lower()).strip('-')
    return f"{BRANCH_PREFIX}{slug or 'job'}-{data}"


def _instrucoes(job_name: str, melhoria: str) -> str:
    return (
        f"O job '{job_name}' do IMAGE-FIXER passou pelo scanify e o resultado "
        f"nao foi suficiente. O agente que processou o job relatou:\n\n"
        f"{melhoria}\n\n"
        f"Melhore o pacote {SCANIFY_PKG} para que um proximo job parecido ja "
        "saia bom do pre-processamento. Voce esta num worktree descartavel, "
        "numa branch propria -- pode editar a vontade.\n\n"
        "Regras:\n"
        f"- Mexa so em {SCANIFY_PKG} e nos testes dele em tests/.\n"
        "- Escreva o teste que falha ANTES da mudanca (o repo e TDD).\n"
        "- Nao afrouxe nem apague teste existente para fazer passar: o scanify "
        "roda em todos os jobs, uma regressao aqui quebra todos eles.\n"
        "- Mudanca pequena e focada no que foi relatado. Nao reescreva o pacote.\n\n"
        "Ao final responda em JSON com o que mudou e por que."
    )


def _corpo_do_pr(job_name: str, melhoria: str) -> str:
    return (
        f"Proposta automatica vinda do job **{job_name}** do IMAGE-FIXER.\n\n"
        f"## O que o agente do job relatou\n\n{melhoria}\n\n"
        "## Antes de aceitar\n\n"
        "Gerada por agente sem revisao humana. O scanify roda em **todos** os "
        "jobs, entao vale conferir que a mudanca nao piora os casos que ja "
        "estavam bons.\n\n"
        "Draft de proposito: revise, ajuste e marque como pronto se prestar."
    )


def run_improvement(job_name: str, melhoria: str, *, repo_dir: Path = REPO_DIR,
                    data: str, runner=subprocess.run) -> dict:
    """Worktree -> agente -> testes -> commit -> (push + PR draft).

    Nunca faz push sem os testes do scanify passando, mas commita de qualquer
    jeito: a branch local e o registro do que o agente tentou, mesmo quando a
    tentativa nao presta."""
    branch = nome_da_branch(job_name, data)
    worktree = Path(tempfile.mkdtemp(prefix='scanify-melhoria-'))
    resultado = {'job': job_name, 'branch': branch, 'status': 'erro'}

    def git(*args, cwd):
        return runner(['git', *args], cwd=str(cwd), capture_output=True, text=True)

    if git('worktree', 'add', '-b', branch, str(worktree), 'HEAD',
           cwd=repo_dir).returncode != 0:
        logger.error(f"melhoria {job_name}: nao consegui criar o worktree")
        return resultado

    try:
        agente = runner(
            ['claude', '-p', _instrucoes(job_name, melhoria),
             '--add-dir', str(worktree),
             '--tools', 'Read,Write,Edit,Bash',
             '--permission-mode', 'bypassPermissions',
             '--output-format', 'json'],
            cwd=str(worktree), capture_output=True, text=True,
        )
        if agente.returncode != 0:
            logger.error(f"melhoria {job_name}: o agente falhou")
            return resultado

        if not git('status', '--porcelain', cwd=worktree).stdout.strip():
            logger.info(f"melhoria {job_name}: o agente nao mudou nada")
            resultado['status'] = 'sem_mudanca'
            return resultado

        testes_ok = runner(
            [sys.executable, '-m', 'pytest', SCANIFY_TESTS, '-q'],
            cwd=str(worktree), capture_output=True, text=True,
        ).returncode == 0

        git('add', '-A', cwd=worktree)
        git('commit', '-m',
            f"scanify: melhoria proposta a partir do job {job_name}",
            cwd=worktree)

        if not testes_ok:
            logger.warning(
                f"melhoria {job_name}: testes do scanify falharam, "
                f"fica so na branch local {branch}")
            resultado['status'] = 'so_branch'
            return resultado

        if git('push', '-u', 'origin', branch, cwd=worktree).returncode != 0:
            logger.error(f"melhoria {job_name}: push falhou")
            resultado['status'] = 'so_branch'
            return resultado

        pr = runner(
            ['gh', 'pr', 'create', '--draft', '--head', branch,
             '--title', f"scanify: melhoria vinda do job {job_name}",
             '--body', _corpo_do_pr(job_name, melhoria)],
            cwd=str(worktree), capture_output=True, text=True,
        )
        if pr.returncode != 0:
            resultado['status'] = 'so_branch'
            return resultado
        resultado['status'] = 'pr_aberto'
        resultado['pr'] = (pr.stdout or '').strip()
        logger.info(f"melhoria {job_name}: PR draft aberto ({resultado['pr']})")
        return resultado
    finally:
        # --force porque o agente pode ter deixado arquivo nao rastreado; sem
        # isto o worktree vaza e o `git worktree list` vira um cemiterio.
        git('worktree', 'remove', '--force', str(worktree), cwd=repo_dir)


def disparar_melhoria(job_name: str, melhoria: str) -> None:
    """Solta a melhoria num processo destacado e volta na hora.

    start_new_session tira o filho do grupo de processos do daemon: a melhoria
    nao tem teto de tempo e nao pode morrer junto num restart do daemon."""
    try:
        subprocess.Popen(
            [sys.executable, '-m', 'src.utils.image_fixer.improve',
             job_name, melhoria],
            cwd=str(REPO_DIR),
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        logger.info(f"melhoria do scanify disparada em paralelo para {job_name}")
    except Exception:
        logger.exception(f"nao consegui disparar a melhoria do job {job_name}")


def main(argv: list[str]) -> int:
    from datetime import datetime
    if len(argv) < 2:
        return 2
    logging.basicConfig(level=logging.INFO)
    resultado = run_improvement(argv[0], argv[1],
                                data=datetime.now().strftime('%Y%m%d'))
    return 0 if resultado['status'] in ('pr_aberto', 'so_branch', 'sem_mudanca') else 1


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1:]))
