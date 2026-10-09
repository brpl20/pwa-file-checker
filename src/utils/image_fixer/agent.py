"""Chama o Claude Code headless para organizar um job conforme o PROMPT."""
from __future__ import annotations

import json
import logging
import subprocess
from pathlib import Path

from src.config.settings import (
    IMAGE_FIXER_AGENT_TIMEOUT_SECONDS,
    IMAGE_FIXER_PROMPT_EXTS,
    IMAGE_FIXER_PROMPT_STEMS,
    IMAGE_FIXER_SCANS_DIR,
)
from src.utils.image_fixer import state, status

logger = logging.getLogger(__name__)

# Quantos caminhos no maximo entram no diagnostico de timeout: o suficiente pra
# entender onde o agente parou, sem despejar um .work/ inteiro no relatorio.
_MAX_PROGRESSO = 25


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
    minutos = IMAGE_FIXER_AGENT_TIMEOUT_SECONDS // 60
    return (
        "Voce esta restrito a esta pasta e so pode organizar arquivos dentro dela.\n"
        f"A pasta {IMAGE_FIXER_SCANS_DIR} ja tem cada foto tratada pelo scanify do "
        "pipeline: realce de escrita e remocao de sombra em todas e, quando a "
        "deteccao do documento teve confianca, tambem correcao de perspectiva e "
        "corte de borda. Use esses arquivos como ponto de partida -- nao "
        "reimplemente esse tratamento do zero.\n"
        "O nivel de cada imagem diz quanto o scanify conseguiu fazer: alto = "
        "perspectiva corrigida e borda ja cortada; medio = endireitada, com "
        "margem de seguranca sobrando na borda; baixo = a deteccao falhou e a "
        "foto saiu so com o realce, entao enquadramento e borda ainda estao com "
        "voce.\n"
        "Ignore .image-fixer-state.json e _RELATORIO-IMAGE-FIXER.md -- sao "
        "gerados pelo pipeline.\n\n"
        f"{aviso_renamer}"
        f"Instrucoes do usuario para este job:\n{prompt_text}\n\n"
        f"Pre-processamento ja feito nesta pasta:\n{preprocess_summary}\n\n"
        "Execute o que as instrucoes pedirem (renomear, ordenar, juntar PDFs, "
        "descartar versao que ficou ruim etc.).\n\n"
        f"ORCAMENTO: voce tem no maximo {minutos} minutos -- passou disso o "
        "processo e morto e o job fica sem entrega nenhuma. Entregue o melhor "
        "resultado possivel dentro do tempo. Criterio estetico ('sem ficar "
        "superficial', 'bem legivel') nao tem ponto de parada objetivo: faca uma "
        "passada boa e siga em frente, nao fique iterando atras do resultado "
        "perfeito.\n\n"
        "Ao final, responda em JSON com um resumo curto do que voce fez. Se o "
        "tratamento do scanify tiver ficado aquem do que este job precisava, "
        "inclua tambem o campo `melhoria_scanify` descrevendo o que faltou e o "
        "que resolveu na pratica -- ele vira proposta de melhoria do scanify, "
        "para que o proximo job ja comece melhor."
    )


def _texto(saida) -> str:
    """stdout/stderr de TimeoutExpired vem como bytes quando o processo morre
    antes do decode, mesmo com text=True."""
    if isinstance(saida, bytes):
        return saida.decode('utf-8', errors='replace')
    return saida or ''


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


def descrever_erro(agent_result: dict) -> str:
    """Motivo da falha em linguagem de gente, para quem le o relatorio.

    'timeout' sozinho nao diz nada a quem abriu a pasta esperando o documento
    pronto -- diz o que aconteceu e por que parou."""
    erro = agent_result.get('erro') or 'motivo desconhecido'
    conta = status.classificar_erro(erro)
    if conta == status.SEM_CREDITOS:
        return ("os creditos / limite de uso do Claude acabaram, entao o job nao "
                f"pode ser feito agora (detalhe: {erro})")
    if conta == status.ERRO_CLAUDE:
        return ("o Claude nao respondeu (login expirado, programa nao "
                f"encontrado ou erro do servico) -- detalhe: {erro}")
    if erro == 'timeout':
        minutos = IMAGE_FIXER_AGENT_TIMEOUT_SECONDS // 60
        return (f"o trabalho passou do teto de {minutos} minutos e foi "
                f"interrompido no meio")
    if erro == 'saida invalida':
        return "o agente respondeu algo que nao era JSON e nao deu para ler"
    return erro


def instantaneo(job_dir: Path) -> dict[str, float]:
    """mtime de cada arquivo do job, indexado pelo caminho relativo.

    Serve de linha de base para `progresso_desde`. Comparar dois instantaneos
    e exato; comparar mtime contra `time.time()` nao e -- o kernel carimba
    st_mtime com o relogio coarse, que anda alguns milissegundos atras do
    relogio de time.time(), entao arquivos criados logo apos o inicio ficariam
    de fora."""
    atual = {}
    for path in job_dir.rglob('*'):
        try:
            if path.is_file():
                atual[str(path.relative_to(job_dir))] = path.stat().st_mtime
        except OSError:
            continue
    return atual


def progresso_desde(job_dir: Path, antes: dict[str, float]) -> list[str]:
    """O que o agente criou ou alterou desde `antes`, mais novo por ultimo.

    E o unico rastro que sobra quando o agente e morto pelo timeout: com
    --output-format json o CLI so imprime no fim, entao stdout vem vazio. Foi
    exatamente assim que o job LUIS H teve de ser diagnosticado -- na mao,
    olhando os mtimes de .work/. Arquivos do proprio pipeline ficam de fora:
    o relatorio ja lista os scans a parte, aqui interessa o que o agente fez."""
    depois = instantaneo(job_dir)
    tocados = [
        (mtime, rel) for rel, mtime in depois.items()
        if antes.get(rel) != mtime
        and not state.is_generated_path(Path(rel).parts)
    ]
    tocados.sort()
    return [rel for _, rel in tocados[:_MAX_PROGRESSO]]


def run_agent(job_dir: Path, instructions: str) -> dict:
    """Roda `claude -p` restrito a job_dir. Ver nota de seguranca no plano de
    implementacao (Task 6) sobre --permission-mode bypassPermissions."""
    antes = instantaneo(job_dir)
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
            capture_output=True, text=True,
            timeout=IMAGE_FIXER_AGENT_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired as e:
        progresso = progresso_desde(job_dir, antes)
        parcial = '\n'.join(
            parte.strip() for parte in (_texto(e.stdout), _texto(e.stderr))
            if parte.strip())
        logger.error(
            f"claude -p estourou o timeout em {job_dir} "
            f"({len(progresso)} arquivo(s) tocado(s) antes de morrer)")
        return {'sucesso': False, 'erro': 'timeout',
                'progresso': progresso, 'saida_parcial': parcial}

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
