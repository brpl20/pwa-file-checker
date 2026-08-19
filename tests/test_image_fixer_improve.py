"""Agente que transforma o que um job aprendeu em proposta de melhoria do
scanify: worktree isolado -> branch -> testes -> PR draft."""
import json
import subprocess
from pathlib import Path

import pytest

from src.utils.image_fixer.improve import (
    disparar_melhoria,
    extrair_melhoria,
    nome_da_branch,
    run_improvement,
)


def _resultado(texto):
    return {"sucesso": True, "resultado": {"is_error": False, "subtype": "success",
                                           "result": texto}}


# --- extrair_melhoria: le o campo que build_instructions pediu ao agente ---

def test_extrair_melhoria_le_o_campo_do_bloco_json_cercado():
    texto = ('Concluido.\n\n```json\n'
             '{"resumo": "ok", "melhoria_scanify": "nivel baixo deixou sombra na margem"}\n'
             '```')
    assert extrair_melhoria(_resultado(texto)) == "nivel baixo deixou sombra na margem"


def test_extrair_melhoria_aceita_json_puro_sem_cerca():
    texto = '{"melhoria_scanify": "detectar borda escura de mesa"}'
    assert extrair_melhoria(_resultado(texto)) == "detectar borda escura de mesa"


def test_extrair_melhoria_none_quando_o_agente_nao_sugeriu_nada():
    assert extrair_melhoria(_resultado('```json\n{"resumo": "ok"}\n```')) is None


def test_extrair_melhoria_none_quando_a_resposta_nao_tem_json():
    assert extrair_melhoria(_resultado("fiz tudo, sem observacoes")) is None


def test_extrair_melhoria_ignora_campo_em_branco():
    assert extrair_melhoria(_resultado('{"melhoria_scanify": "   "}')) is None


def test_extrair_melhoria_none_quando_o_job_falhou():
    assert extrair_melhoria({"sucesso": False, "erro": "timeout"}) is None


# --- nome_da_branch: nome de job vem de pasta do OneDrive, com o que vier ---

def test_nome_da_branch_normaliza_o_nome_do_job():
    assert nome_da_branch("LUIS H", "20260819") == "scanify/auto-luis-h-20260819"


def test_nome_da_branch_descarta_caracteres_que_o_git_recusa():
    assert nome_da_branch("Nova pasta (2)!", "20260819") == "scanify/auto-nova-pasta-2-20260819"


def test_nome_da_branch_nao_fica_vazio_com_nome_todo_estranho():
    assert nome_da_branch("!!!", "20260819") == "scanify/auto-job-20260819"


# --- run_improvement: orquestracao ---

class FakeGit:
    """Grava cada comando e devolve o que o teste mandar."""

    def __init__(self, falhas=(), status_porcelain=" M src/utils/scanify/enhance.py\n"):
        self.chamadas = []
        self.falhas = set(falhas)
        self.status_porcelain = status_porcelain

    def __call__(self, cmd, **kwargs):
        self.chamadas.append((cmd, kwargs))
        rotulo = self._rotulo(cmd)
        if rotulo == "status":
            return subprocess.CompletedProcess(cmd, 0, stdout=self.status_porcelain, stderr="")
        if rotulo == "claude":
            return subprocess.CompletedProcess(
                cmd, 0, stdout=json.dumps({"is_error": False, "subtype": "success",
                                           "result": "melhorei o enhance"}), stderr="")
        codigo = 1 if rotulo in self.falhas else 0
        return subprocess.CompletedProcess(cmd, codigo, stdout="", stderr="falhou" if codigo else "")

    @staticmethod
    def _rotulo(cmd):
        if cmd[0] == "claude":
            return "claude"
        if cmd[0] == "gh":
            return "gh"
        if "pytest" in cmd:
            return "pytest"
        for parte in cmd:
            if parte in ("worktree", "status", "add", "commit", "push"):
                return parte
        return cmd[0]

    @property
    def comandos(self):
        return [(cmd, kw.get("cwd")) for cmd, kw in self.chamadas]

    def rotulos(self):
        return [self._rotulo(cmd) for cmd, _ in self.chamadas]


@pytest.fixture
def repo(tmp_path):
    (tmp_path / "src" / "utils" / "scanify").mkdir(parents=True)
    return tmp_path


def _run(repo, fake, **kwargs):
    return run_improvement("LUIS H", "sombra na margem", repo_dir=repo,
                           data="20260819", runner=fake, **kwargs)


def test_run_improvement_cria_worktree_com_branch_propria(repo):
    fake = FakeGit()
    _run(repo, fake)
    worktree_cmd = next(cmd for cmd, _ in fake.comandos if "worktree" in cmd)
    assert "add" in worktree_cmd
    assert "scanify/auto-luis-h-20260819" in worktree_cmd


def test_run_improvement_so_gerencia_worktree_no_checkout_principal(repo):
    """O daemon roda em paralelo ao usuario editando o repo. `git worktree
    add/remove` precisa rodar la e nao encosta no working tree dele; qualquer
    outra coisa (checkout, commit, o agente) atropelaria o que estiver aberto."""
    fake = FakeGit()
    _run(repo, fake)
    no_principal = [cmd for cmd, cwd in fake.comandos
                    if cwd is not None and Path(cwd) == repo]
    assert no_principal, "nada rodou no repo principal -- o worktree saiu de onde?"
    for cmd in no_principal:
        assert cmd[:2] == ["git", "worktree"], \
            f"comando que nao e worktree rodou no repo principal: {cmd}"


def test_run_improvement_abre_pr_draft_quando_os_testes_passam(repo):
    fake = FakeGit()
    resultado = _run(repo, fake)
    assert "push" in fake.rotulos()
    assert "gh" in fake.rotulos()
    assert resultado["status"] == "pr_aberto"


def test_run_improvement_nao_faz_push_quando_os_testes_falham(repo):
    fake = FakeGit(falhas={"pytest"})
    resultado = _run(repo, fake)
    assert "push" not in fake.rotulos()
    assert "gh" not in fake.rotulos()
    assert resultado["status"] == "so_branch"


def test_run_improvement_commita_mesmo_quando_os_testes_falham(repo):
    """A branch local tem que existir para o usuario poder olhar o que o agente
    tentou -- e o valor da rodada mesmo quando ela nao vira PR."""
    fake = FakeGit(falhas={"pytest"})
    _run(repo, fake)
    assert "commit" in fake.rotulos()


def test_run_improvement_para_quando_o_agente_nao_mudou_nada(repo):
    fake = FakeGit(status_porcelain="")
    resultado = _run(repo, fake)
    assert resultado["status"] == "sem_mudanca"
    assert "commit" not in fake.rotulos()


def test_run_improvement_roda_os_testes_do_scanify(repo):
    fake = FakeGit()
    _run(repo, fake)
    pytest_cmd = next(cmd for cmd, _ in fake.comandos if "pytest" in cmd)
    assert any("scanify" in parte for parte in pytest_cmd)


def test_run_improvement_remove_o_worktree_no_fim(repo):
    fake = FakeGit()
    _run(repo, fake)
    remocoes = [cmd for cmd, _ in fake.comandos
                if "worktree" in cmd and "remove" in cmd]
    assert remocoes, "worktree ficou para tras"


def test_run_improvement_remove_o_worktree_mesmo_se_o_agente_explodir(repo):
    fake = FakeGit(falhas={"claude"})
    _run(repo, fake)
    remocoes = [cmd for cmd, _ in fake.comandos
                if "worktree" in cmd and "remove" in cmd]
    assert remocoes, "worktree vazou quando o agente falhou"


def test_run_improvement_passa_a_melhoria_para_o_agente(repo):
    fake = FakeGit()
    _run(repo, fake)
    claude_cmd = next(cmd for cmd, _ in fake.comandos if cmd[0] == "claude")
    assert any("sombra na margem" in parte for parte in claude_cmd)


def test_run_improvement_nao_impoe_teto_de_tempo_ao_agente(repo):
    """Decisao do usuario: o teto de 10 minutos e so do processamento das
    imagens; a melhoria e paralela e pode levar o tempo que precisar."""
    fake = FakeGit()
    _run(repo, fake)
    kwargs = next(kw for cmd, kw in fake.chamadas if cmd[0] == "claude")
    assert kwargs.get("timeout") is None


# --- disparar_melhoria: paralelo de verdade, nao bloqueia o job ---

def test_disparar_melhoria_solta_processo_destacado(monkeypatch, tmp_path):
    capturado = {}

    def fake_popen(cmd, **kwargs):
        capturado["cmd"] = cmd
        capturado["kwargs"] = kwargs
        return object()

    monkeypatch.setattr("src.utils.image_fixer.improve.subprocess.Popen", fake_popen)
    disparar_melhoria("LUIS H", "sombra na margem")

    assert capturado["kwargs"].get("start_new_session") is True, \
        "sem sessao nova o agente de melhoria morre junto com o daemon"
    assert any("improve" in parte for parte in capturado["cmd"])


def test_disparar_melhoria_roda_da_raiz_do_repo(monkeypatch):
    """O comando e `python -m src.utils.image_fixer.improve`: de qualquer outro
    cwd esse modulo nao existe e o processo morre calado no DEVNULL."""
    capturado = {}
    monkeypatch.setattr("src.utils.image_fixer.improve.subprocess.Popen",
                        lambda cmd, **kw: capturado.update(kwargs=kw) or object())
    disparar_melhoria("LUIS H", "sombra na margem")

    cwd = Path(capturado["kwargs"]["cwd"])
    assert (cwd / "src" / "utils" / "image_fixer" / "improve.py").exists(), \
        f"cwd {cwd} nao e a raiz do repo"
