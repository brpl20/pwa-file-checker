import json
import subprocess
from pathlib import Path

import pytest

from src.utils.image_fixer.agent import build_instructions, find_prompt_file, run_agent


@pytest.mark.parametrize("nome", ["PROMPT", "prompt.txt", "Prompt.md"])
def test_find_prompt_file_reconhece_variacoes(tmp_path, nome):
    (tmp_path / nome).write_text("faca algo")
    assert find_prompt_file(tmp_path) == tmp_path / nome


def test_find_prompt_file_none_quando_ausente(tmp_path):
    (tmp_path / "notas.txt").write_text("nao e prompt")
    assert find_prompt_file(tmp_path) is None


def test_build_instructions_inclui_prompt_e_resumo():
    texto = build_instructions(
        Path("/job"), "junte tudo em ordem", "- imagem a.jpg: nivel=alto")
    assert "junte tudo em ordem" in texto
    assert "nivel=alto" in texto


def test_run_agent_parseia_saida_json(monkeypatch, tmp_path):
    def fake_run(cmd, **kwargs):
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps({"ok": True}), stderr="")

    monkeypatch.setattr("src.utils.image_fixer.agent.subprocess.run", fake_run)
    resultado = run_agent(tmp_path, "instrucoes")
    assert resultado == {"sucesso": True, "resultado": {"ok": True}}


def test_run_agent_restringe_add_dir_a_pasta_do_job(monkeypatch, tmp_path):
    capturado = {}

    def fake_run(cmd, **kwargs):
        capturado["cmd"] = cmd
        capturado["cwd"] = kwargs.get("cwd")
        return subprocess.CompletedProcess(cmd, 0, stdout="{}", stderr="")

    monkeypatch.setattr("src.utils.image_fixer.agent.subprocess.run", fake_run)
    run_agent(tmp_path, "instrucoes")

    idx = capturado["cmd"].index("--add-dir")
    assert capturado["cmd"][idx + 1] == str(tmp_path)
    assert capturado["cwd"] == str(tmp_path)


def test_run_agent_marca_falha_em_returncode_nao_zero(monkeypatch, tmp_path):
    def fake_run(cmd, **kwargs):
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="deu ruim")

    monkeypatch.setattr("src.utils.image_fixer.agent.subprocess.run", fake_run)
    resultado = run_agent(tmp_path, "instrucoes")
    assert resultado["sucesso"] is False
    assert "deu ruim" in resultado["erro"]


def test_run_agent_marca_falha_em_timeout(monkeypatch, tmp_path):
    def fake_run(cmd, **kwargs):
        raise subprocess.TimeoutExpired(cmd, 600)

    monkeypatch.setattr("src.utils.image_fixer.agent.subprocess.run", fake_run)
    resultado = run_agent(tmp_path, "instrucoes")
    assert resultado == {"sucesso": False, "erro": "timeout"}


def test_run_agent_marca_falha_em_json_invalido(monkeypatch, tmp_path):
    def fake_run(cmd, **kwargs):
        return subprocess.CompletedProcess(cmd, 0, stdout="isso nao e json", stderr="")

    monkeypatch.setattr("src.utils.image_fixer.agent.subprocess.run", fake_run)
    resultado = run_agent(tmp_path, "instrucoes")
    assert resultado["sucesso"] is False
    assert resultado["erro"] == "saida invalida"
