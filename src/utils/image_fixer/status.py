"""Aviso de status para quem usa o IMAGE-FIXER pelo OneDrive.

Quem larga um job na pasta nao ve o log nem o journal desta maquina. Entao o
daemon mantem um unico arquivo na raiz de IMAGE_FIXER_DIR cujo *nome* ja diz o
estado (da pra ver sem abrir) e cujo conteudo explica o que fazer:

    _STATUS DO SISTEMA - ONLINE.txt
    _STATUS DO SISTEMA - OFFLINE.txt
    _STATUS DO SISTEMA - SEM CREDITOS DO CLAUDE.txt
    _STATUS DO SISTEMA - ERRO NO CLAUDE.txt

Se a maquina cair sem desligar direito, o nome fica ONLINE -- por isso o
conteudo traz a hora da ultima verificacao, regravada a cada heartbeat.
"""
from __future__ import annotations

import logging
import re
from datetime import datetime
from pathlib import Path

from src.config.settings import (
    IMAGE_FIXER_DIR,
    IMAGE_FIXER_HEARTBEAT_SECONDS,
    IMAGE_FIXER_STATUS_PREFIX,
)

logger = logging.getLogger(__name__)

ONLINE = 'ONLINE'
OFFLINE = 'OFFLINE'
SEM_CREDITOS = 'SEM CREDITOS DO CLAUDE'
ERRO_CLAUDE = 'ERRO NO CLAUDE'

# Textos que o `claude -p` devolve quando o problema e de conta, nao do job.
# Comparados em minusculas contra o erro inteiro (JSON, stderr, mensagem).
# Codigos HTTP so contam colados em error/status -- nome de arquivo com 429 nao.
_CREDITOS_RE = re.compile(
    r'credit balance|usage limit|limit reached|hit your limit|out of (extra )?usage'
    r'|quota|billing|insufficient|rate[ _-]?limit'
    r'|(error|status)\W{0,3}429\b')
_CLAUDE_RE = re.compile(
    r'/login|not logged in|invalid api key|authentication|unauthori[sz]ed'
    r'|oauth token|overloaded|(error|status)\W{0,3}(401|5\d\d)\b'
    r"|no such file or directory: .claude.")


def classificar_erro(texto: str | None) -> str | None:
    """SEM_CREDITOS, ERRO_CLAUDE ou None (erro do proprio job)."""
    if not texto:
        return None
    baixo = texto.lower()
    if _CREDITOS_RE.search(baixo):
        return SEM_CREDITOS
    if _CLAUDE_RE.search(baixo):
        return ERRO_CLAUDE
    return None


def is_status_name(name: str) -> bool:
    return name.startswith(IMAGE_FIXER_STATUS_PREFIX)


def _explicacao(estado: str) -> str:
    minutos = max(IMAGE_FIXER_HEARTBEAT_SECONDS // 60, 1)
    if estado == ONLINE:
        return (
            "O sistema esta LIGADO e observando esta pasta.\n"
            "Coloque o job numa subpasta (com o arquivo prompt.txt) e aguarde: "
            "ele comeca uns 5 minutos depois do ultimo arquivo copiado.\n\n"
            f"ATENCAO: esta hora e regravada a cada {minutos} minutos. Se ela "
            "estiver bem mais antiga que isso, o computador do sistema caiu ou "
            "foi desligado -- avise o Bruno.")
    if estado == OFFLINE:
        return (
            "O sistema esta DESLIGADO. Jobs colocados aqui NAO serao processados "
            "agora; eles serao feitos automaticamente quando o sistema voltar.")
    if estado == SEM_CREDITOS:
        return (
            "Os CREDITOS / LIMITE DE USO DO CLAUDE ACABARAM. O sistema esta "
            "ligado, mas nao consegue processar jobs ate os creditos voltarem "
            "(ou o limite renovar).\n"
            "Avise o Bruno. Depois que voltar, abra e salve qualquer arquivo da "
            "pasta do job (ou copie o arquivo de novo) para reprocessar.")
    return (
        "O sistema esta ligado, mas o CLAUDE NAO ESTA RESPONDENDO (login "
        "expirado, programa nao encontrado ou erro do servico). Jobs nao serao "
        "processados ate isso ser resolvido. Avise o Bruno.")


def write_status(estado: str, detalhe: str = '', base_dir: Path | None = None) -> Path | None:
    """Grava o arquivo de status e apaga os de outros estados. Nunca levanta:
    falhar aqui nao pode derrubar o daemon."""
    base = base_dir or IMAGE_FIXER_DIR
    alvo = base / f"{IMAGE_FIXER_STATUS_PREFIX} - {estado}.txt"
    agora = datetime.now().strftime('%d/%m/%Y %H:%M')
    linhas = [
        f"STATUS: {estado}",
        f"Ultima verificacao: {agora}",
        "",
        _explicacao(estado),
    ]
    if detalhe:
        linhas += ["", "Detalhe tecnico:", detalhe.strip()[:1500]]
    try:
        for antigo in base.glob(f"{IMAGE_FIXER_STATUS_PREFIX}*"):
            if antigo != alvo:
                antigo.unlink(missing_ok=True)
        alvo.write_text("\r\n".join(linhas) + "\r\n", encoding='utf-8')
        return alvo
    except OSError:
        logger.exception(f"Nao consegui gravar o status {estado} em {base}")
        return None
