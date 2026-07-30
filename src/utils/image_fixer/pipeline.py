"""Orquestra um job do IMAGE-FIXER: pre-processamento -> agente -> relatorio
-> webhook. Idempotente via src.utils.image_fixer.state."""
from __future__ import annotations

import json
import logging
import os
import subprocess
import tempfile
from pathlib import Path

from src.config.settings import IMAGE_FIXER_PDF_MAX_MB, IMAGE_FIXER_REPORT_FILE
from src.utils.image_fixer import state
from src.utils.image_fixer.agent import build_instructions, find_prompt_file, run_agent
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


def process_job(job_dir: Path) -> dict:
    if not state.needs_processing(job_dir):
        logger.info(f"{job_dir.name}: nada novo, pulando")
        return {'job': job_dir.name, 'status': 'pulado'}

    prompt_file = find_prompt_file(job_dir)
    if prompt_file is None:
        logger.warning(f"{job_dir.name}: sem arquivo PROMPT, pulando")
        return {'job': job_dir.name, 'status': 'sem_prompt'}

    scan_results = scan_images(job_dir)

    pdf_results = []
    for pdf_path in sorted(job_dir.glob('*.pdf')):
        info = compress_pdf(pdf_path)
        if info['saida'] and not info['comprimido']:
            partes = split_pdf(Path(info['saida']))
            info['partes'] = [str(p) for p in partes]
        pdf_results.append(info)

    prompt_text = prompt_file.read_text(encoding='utf-8')
    summary = _preprocess_summary(scan_results, pdf_results)
    instructions = build_instructions(job_dir, prompt_text, summary)
    agent_result = run_agent(job_dir, instructions)

    report = {
        'job': job_dir.name,
        'status': 'ok' if agent_result['sucesso'] else 'erro_agente',
        'scan_results': scan_results,
        'pdf_results': pdf_results,
        'agent_result': agent_result,
    }
    _write_report(job_dir, report)
    _post_webhook(report)
    state.mark_processed(job_dir)
    return report


def _write_report(job_dir: Path, report: dict) -> None:
    linhas = [f"# IMAGE-FIXER — {report['job']}", "", f"Status: {report['status']}", ""]
    for r in report['scan_results']:
        linhas.append(f"- imagem {Path(r['arquivo']).name}: nivel={r['nivel']}")
    for r in report['pdf_results']:
        extra = f", partes={len(r['partes'])}" if 'partes' in r else ""
        linhas.append(f"- pdf {Path(r['arquivo']).name}: comprimido={r['comprimido']}{extra}")
    if report['agent_result']['sucesso']:
        linhas.append("\nAgente concluiu com sucesso.")
    else:
        linhas.append(f"\nAgente falhou: {report['agent_result'].get('erro')}")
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
