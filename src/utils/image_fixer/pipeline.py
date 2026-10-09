"""Orquestra um job do IMAGE-FIXER: pre-processamento -> agente -> relatorio
-> webhook. Idempotente via src.utils.image_fixer.state."""
from __future__ import annotations

import json
import logging
import os
import subprocess
import tempfile
from pathlib import Path

from src.config.settings import (
    IMAGE_FIXER_PDF_MAX_MB,
    IMAGE_FIXER_RENAMER_SUBDIR,
    IMAGE_FIXER_REPORT_FILE,
)
from src.utils.image_fixer import state, status
from src.utils.image_fixer.agent import (
    build_instructions,
    descrever_erro,
    find_prompt_file,
    result_summary,
    run_agent,
)
from src.utils.image_fixer.improve import disparar_melhoria, extrair_melhoria
from src.utils.image_fixer.pdf_compress import compress_pdf
from src.utils.image_fixer.pdf_split import split_pdf
from src.utils.image_fixer.preprocess import scan_images

logger = logging.getLogger(__name__)

N8N_WEBHOOK_URL = "https://n8n.srv921079.hstgr.cloud/webhook/b657fab8-c7ff-4a0c-90cc-0b49ce9a7411"


def _preprocess_summary(scan_results: list[dict], pdf_results: list[dict]) -> str:
    linhas = []
    for r in scan_results:
        linhas.append(f"- imagem {Path(r['arquivo']).name}: nivel={r['nivel']}, "
                       f"saida={r.get('saida')}")
    for r in pdf_results:
        if r['comprimido']:
            linhas.append(f"- pdf {Path(r['arquivo']).name}: comprimido para "
                           f"{r['tamanho_final_mb']}MB em {r['saida']}")
        elif r.get('partes'):
            linhas.append(f"- pdf {Path(r['arquivo']).name}: nao coube em "
                           f"{IMAGE_FIXER_PDF_MAX_MB}MB mesmo comprimido, "
                           f"dividido em {len(r['partes'])} partes")
    return "\n".join(linhas) if linhas else "(nada precisou de pre-processamento)"


def input_pdfs(job_dir: Path) -> list[Path]:
    """PDFs que contam como entrada do job.

    Exclui o que o proprio pipeline gerou (-comprimido.pdf, -parteN-de-M.pdf):
    sem isso, uma segunda passada na pasta comprimiria a saida da passada
    anterior e produziria doc-comprimido-comprimido.pdf a cada rodada."""
    return [p for p in sorted(job_dir.glob('*.pdf'))
            if not state.is_generated_name(p.name)]


def _read_prompt(prompt_file: Path) -> str:
    """PROMPT vindo de Windows/OneDrive costuma estar em cp1252, nao UTF-8 --
    e um job inteiro nao pode morrer por causa de um acento."""
    try:
        return prompt_file.read_text(encoding='utf-8')
    except UnicodeDecodeError:
        logger.warning(f"{prompt_file.name}: nao e UTF-8, lendo como cp1252")
        return prompt_file.read_text(encoding='cp1252', errors='replace')


def process_job(job_dir: Path) -> dict:
    if not state.needs_processing(job_dir):
        logger.info(f"{job_dir.name}: nada novo, pulando")
        return {'job': job_dir.name, 'status': 'pulado'}

    prompt_file = find_prompt_file(job_dir)
    if prompt_file is None:
        logger.warning(f"{job_dir.name}: sem arquivo PROMPT, pulando")
        return {'job': job_dir.name, 'status': 'sem_prompt'}

    # Passadas as portas de saida acima, o job SEMPRE termina registrado (ver o
    # finally): um job que quebra no meio nao pode ficar eternamente elegivel e
    # ser reprocessado a cada ciclo do watcher -- isso multiplica arquivos e
    # reinvoca o agente sozinho. A falha fica visivel no relatorio, no webhook e
    # no log; mexer num arquivo da pasta depois do conserto re-enfileira o job.
    report = {
        'job': job_dir.name,
        'status': 'erro_pipeline',
        'scan_results': [],
        'pdf_results': [],
        'agent_result': {'sucesso': False,
                         'erro': 'pipeline interrompido antes de chamar o agente'},
    }
    try:
        report['scan_results'] = scan_images(job_dir)

        for pdf_path in input_pdfs(job_dir):
            info = compress_pdf(pdf_path)
            if info['saida'] and not info['comprimido']:
                partes = split_pdf(Path(info['saida']))
                info['partes'] = [str(p) for p in partes]
            report['pdf_results'].append(info)

        prompt_text = _read_prompt(prompt_file)
        summary = _preprocess_summary(report['scan_results'], report['pdf_results'])
        is_renamer = job_dir.parent.name == IMAGE_FIXER_RENAMER_SUBDIR
        instructions = build_instructions(job_dir, prompt_text, summary, is_renamer=is_renamer)
        agent_result = run_agent(job_dir, instructions)
        report['agent_result'] = agent_result
        report['status'] = 'ok' if agent_result['sucesso'] else 'erro_agente'
    except Exception as e:
        logger.exception(f"{job_dir.name}: pipeline falhou antes de concluir")
        report['status'] = 'erro_pipeline'
        report['erro'] = f"{type(e).__name__}: {e}"
    finally:
        report['erro_conta'] = erro_de_conta(report)
        _finalizar(job_dir, report)
    return report


def erro_de_conta(report: dict) -> str | None:
    """status.SEM_CREDITOS / status.ERRO_CLAUDE quando a falha e da conta do
    Claude (creditos, login, CLI ausente) e nao do job; None caso contrario."""
    agent_result = report.get('agent_result') or {}
    textos = [report.get('erro'), agent_result.get('erro'),
              agent_result.get('saida_parcial'), agent_result.get('bruto')]
    if report.get('status') == 'ok':
        return None
    for texto in textos:
        estado = status.classificar_erro(texto if isinstance(texto, str) else None)
        if estado:
            return estado
    return None


def _propor_melhoria(job_dir: Path, report: dict) -> None:
    """Se o agente disse que o scanify ficou aquem, manda a licao virar PR.

    Sai na hora: a melhoria roda destacada e sem teto de tempo, enquanto o teto
    de IMAGE_FIXER_AGENT_TIMEOUT_SECONDS vale so para o job do cliente."""
    melhoria = extrair_melhoria(report.get('agent_result') or {})
    if melhoria:
        disparar_melhoria(job_dir.name, melhoria)


def _finalizar(job_dir: Path, report: dict) -> None:
    """Relatorio + webhook + estado + melhoria, cada um isolado: uma falha aqui
    nao pode impedir a marcacao do job (senao ele volta a rodar pra sempre).

    Excecao: falha de conta do Claude (sem creditos, login) NAO marca o job --
    o problema nao e dele, e o daemon o refaz sozinho quando o Claude voltar."""
    etapas = [
        ('gravar o relatorio', lambda: _write_report(job_dir, report)),
        ('postar no webhook', lambda: _post_webhook(report)),
    ]
    if not report.get('erro_conta'):
        etapas += [
            ('marcar o estado', lambda: state.mark_processed(job_dir)),
            ('propor a melhoria do scanify', lambda: _propor_melhoria(job_dir, report)),
        ]
    for etapa, acao in etapas:
        try:
            acao()
        except Exception:
            logger.exception(f"{job_dir.name}: falha ao {etapa}")


def _secao_de_falha(agent_result: dict, refaz_sozinho: bool = False) -> list[str]:
    """Falha do agente contada por inteiro: o motivo em portugues, ate onde o
    trabalho chegou e a ressalva de que o que sobrou na pasta pode nao ser o
    que foi pedido. Antes disso o relatorio dizia so 'Agente falhou: timeout',
    e descobrir o resto exigia ir catar mtime em .work/ na mao."""
    linhas = [f"\nAgente falhou: {descrever_erro(agent_result)}."]

    progresso = agent_result.get('progresso')
    if progresso:
        linhas.append("\nO agente chegou a mexer nestes arquivos antes de parar:")
        linhas.extend(f"- {caminho}" for caminho in progresso)
        linhas.append(
            "\nEles ficaram no estado em que estavam na hora do corte, entao o "
            "resultado pode nao estar como voce pediu -- confira antes de usar.")
    elif progresso is not None:
        linhas.append(
            "\nO agente nao chegou a alterar nenhum arquivo da pasta: os "
            "originais estao intactos.")

    parcial = (agent_result.get('saida_parcial') or '').strip()
    if parcial:
        linhas.extend(["\nUltima saida do agente antes de parar:", "```",
                       parcial, "```"])

    if not refaz_sozinho:
        linhas.append(
            "\nToque em algum arquivo da pasta para reprocessar o job.")
    return linhas


def _write_report(job_dir: Path, report: dict) -> None:
    agent_result = report.get('agent_result') or {}
    linhas = [f"# IMAGE-FIXER — {report['job']}", "", f"Status: {report['status']}", ""]
    if report.get('erro_conta'):
        linhas += [
            f"**SISTEMA INDISPONIVEL: {report['erro_conta']}.** Este job NAO foi "
            "feito por um problema na conta do Claude, nao nos seus arquivos. "
            "Nao precisa fazer nada: o sistema tenta de novo sozinho a cada "
            "poucos minutos e o job sai assim que o Claude voltar. Se demorar, "
            "avise o Bruno.", ""]
    for r in report['scan_results']:
        linhas.append(f"- imagem {Path(r['arquivo']).name}: nivel={r['nivel']}")
    for r in report['pdf_results']:
        extra = f", partes={len(r['partes'])}" if 'partes' in r else ""
        linhas.append(f"- pdf {Path(r['arquivo']).name}: comprimido={r['comprimido']}{extra}")
    if report.get('erro') and not report.get('erro_conta'):
        linhas.append(f"\nO pipeline falhou nesta rodada: {report['erro']}")
        linhas.append("Corrija a causa e toque em algum arquivo da pasta para "
                      "reprocessar o job.")
    if agent_result.get('sucesso'):
        linhas.append("\nAgente concluiu com sucesso.")
    else:
        linhas.extend(_secao_de_falha(agent_result, bool(report.get('erro_conta'))))
    resumo = result_summary(agent_result)
    if resumo:
        linhas.extend(["", "## O que o agente relatou", "", resumo])
    (job_dir / IMAGE_FIXER_REPORT_FILE).write_text("\n".join(linhas), encoding='utf-8')


def _post_webhook(report: dict) -> bool:
    """POST do resumo pro N8N -- mesmo padrao de cron_runner.py/audio_daily_runner.py."""
    try:
        with tempfile.NamedTemporaryFile(mode='w', suffix='.json', delete=False) as f:
            json.dump(report, f, ensure_ascii=False, default=str)
            tmp_path = f.name
        result = subprocess.run(
            ['curl', '-s', '-w', '%{http_code}', '-X', 'POST',
             '-H', 'Content-Type: application/json',
             '-d', f'@{tmp_path}', '--max-time', '30', N8N_WEBHOOK_URL],
            capture_output=True, text=True, timeout=35,
        )
        os.unlink(tmp_path)
        status_code = result.stdout[-3:] if len(result.stdout) >= 3 else '000'
        if result.returncode == 0 and status_code.startswith('2'):
            logger.info(f"Webhook POST ok: HTTP {status_code}")
            return True
        logger.error(f"Webhook POST falhou: HTTP {status_code}, stderr={result.stderr}")
        return False
    except Exception as e:
        logger.error(f"Webhook POST falhou: {e}")
        return False
