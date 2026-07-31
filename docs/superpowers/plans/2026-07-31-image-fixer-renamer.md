# IMAGE-FIXER — suporte a `000-RENAMER` Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Fazer o IMAGE-FIXER reconhecer `IMAGE-FIXER (0000)/000-RENAMER/` como uma pasta container cujas subpastas (não ela mesma) são jobs, e dar ao agente headless uma instrução diferente para esses jobs — aplicar um padrão fixo de renomeação a todos os arquivos, usando a data de inserção do arquivo (via `stat`) como pista de competência quando o conteúdo do documento não deixar isso claro.

**Architecture:** Reaproveita o pipeline existente (`watcher` → `pipeline.process_job` → `agent.run_agent` → relatório/webhook/estado) sem tocar nas etapas internas. Muda só a descoberta de "qual pasta é um job" (`watcher.job_root_for` e `image_fixer_daemon._sweep_pending_jobs` ganham um caso especial pra a subpasta container) e o texto de instrução montado para o agente (`agent.build_instructions` ganha um parâmetro `is_renamer`, calculado em `pipeline.process_job` a partir do path do job).

**Tech Stack:** Python 3, mesmos módulos já existentes em `src/utils/image_fixer/` — nenhuma dependência nova.

## Global Constraints

- Nome da subpasta container: `000-RENAMER` (constante `IMAGE_FIXER_RENAMER_SUBDIR` em `src/config/settings.py`), comparação exata (case-sensitive, sem normalização).
- Fora de `000-RENAMER`, o comportamento de descoberta de job já existente (subpasta direta de `IMAGE_FIXER_DIR` = job) não muda em nada.
- Um evento/arquivo direto dentro de `000-RENAMER/` (sem estar numa subpasta dela) não mapeia pra nenhum job — é ignorado, igual hoje já se ignora evento direto na raiz de `IMAGE_FIXER_DIR`.
- Nenhuma extração/parsing de data em Python: a leitura do PDF e a decisão de qual data usar continuam 100% a cargo do agente Claude Code headless (que já roda com `Bash` liberado).
- Nenhuma mudança em pré-processamento, relatório, webhook ou estado — só descoberta de job e instrução do agente.

---

### Task 1: Constante do container + roteamento de job no watcher

**Files:**
- Modify: `src/config/settings.py` (perto da linha 60, junto das outras constantes `IMAGE_FIXER_*`)
- Modify: `src/utils/image_fixer/watcher.py:1-30` (import e `job_root_for`)
- Test: `tests/test_image_fixer_watcher.py`

**Interfaces:**
- Produces: `IMAGE_FIXER_RENAMER_SUBDIR: str` (`'000-RENAMER'`) em `src/config/settings.py`, consumida por `watcher.py` (esta task), `image_fixer_daemon.py` (Task 2) e `pipeline.py` (Task 4).
- Produces: `watcher.job_root_for(event_path: str) -> Path | None` com a nova regra do container — mesma assinatura de hoje, comportamento estendido.

- [ ] **Step 1: Escrever os testes que falham**

Adicionar em `tests/test_image_fixer_watcher.py`, depois do import existente `from src.config.settings import IMAGE_FIXER_SCANS_DIR, IMAGE_FIXER_STATE_FILE` (troque para incluir a nova constante):

```python
from src.config.settings import (
    IMAGE_FIXER_RENAMER_SUBDIR,
    IMAGE_FIXER_SCANS_DIR,
    IMAGE_FIXER_STATE_FILE,
)
```

E adicionar estes três testes (perto dos outros `test_job_root_for_*`):

```python
def test_job_root_for_mapeia_subpasta_do_container_renamer(monkeypatch, tmp_path):
    monkeypatch.setattr(watcher, "IMAGE_FIXER_DIR", tmp_path)
    evento = str(tmp_path / IMAGE_FIXER_RENAMER_SUBDIR / "NOTAS FISCAIS" / "nfse.pdf")
    assert watcher.job_root_for(evento) == (
        tmp_path / IMAGE_FIXER_RENAMER_SUBDIR / "NOTAS FISCAIS")


def test_job_root_for_none_para_arquivo_solto_direto_no_container(monkeypatch, tmp_path):
    monkeypatch.setattr(watcher, "IMAGE_FIXER_DIR", tmp_path)
    evento = str(tmp_path / IMAGE_FIXER_RENAMER_SUBDIR / "nfse.pdf")
    assert watcher.job_root_for(evento) is None


def test_job_root_for_none_para_subpasta_gerada_dentro_do_container(monkeypatch, tmp_path):
    monkeypatch.setattr(watcher, "IMAGE_FIXER_DIR", tmp_path)
    evento = str(
        tmp_path / IMAGE_FIXER_RENAMER_SUBDIR / IMAGE_FIXER_SCANS_DIR / "foto.jpg")
    assert watcher.job_root_for(evento) is None
```

- [ ] **Step 2: Rodar os testes para confirmar que falham**

Run: `.venv/bin/pytest tests/test_image_fixer_watcher.py -k container_renamer -v`
Expected: FAIL — `ImportError: cannot import name 'IMAGE_FIXER_RENAMER_SUBDIR'` (a constante ainda não existe).

- [ ] **Step 3: Adicionar a constante em `src/config/settings.py`**

Na seção `# === IMAGE-FIXER (listener + pipeline) ===`, logo depois da linha `IMAGE_FIXER_IMAGE_EXTENSIONS = [...]`:

```python
IMAGE_FIXER_RENAMER_SUBDIR = '000-RENAMER'
```

- [ ] **Step 4: Atualizar `job_root_for` em `src/utils/image_fixer/watcher.py`**

Trocar o import:

```python
from src.config.settings import IMAGE_FIXER_DEBOUNCE_SECONDS, IMAGE_FIXER_DIR
```

por:

```python
from src.config.settings import (
    IMAGE_FIXER_DEBOUNCE_SECONDS,
    IMAGE_FIXER_DIR,
    IMAGE_FIXER_RENAMER_SUBDIR,
)
```

E substituir a função `job_root_for` inteira por:

```python
def job_root_for(event_path: str) -> Path | None:
    """Mapeia o caminho de um evento para a subpasta de job. Filho direto de
    IMAGE_FIXER_DIR, exceto quando o filho direto e a subpasta container
    (IMAGE_FIXER_RENAMER_SUBDIR): ai o job e a subpasta *dela* (um nivel a
    mais), pois 000-RENAMER em si nunca e um job. None se o evento for na
    propria IMAGE_FIXER_DIR, fora dela, num nome de topo que o pipeline
    possui, ou direto dentro do container sem estar numa subpasta."""
    path = Path(event_path)
    try:
        rel = path.relative_to(IMAGE_FIXER_DIR)
    except ValueError:
        return None
    if not rel.parts:
        return None
    if is_generated_name(rel.parts[0]):
        return None
    if rel.parts[0] == IMAGE_FIXER_RENAMER_SUBDIR:
        if len(rel.parts) < 2 or is_generated_name(rel.parts[1]):
            return None
        return IMAGE_FIXER_DIR / rel.parts[0] / rel.parts[1]
    return IMAGE_FIXER_DIR / rel.parts[0]
```

- [ ] **Step 5: Rodar os testes para confirmar que passam**

Run: `.venv/bin/pytest tests/test_image_fixer_watcher.py -v`
Expected: PASS em todos, incluindo os 3 novos e os já existentes (`test_job_root_for_mapeia_caminho_aninhado_para_filho_direto`, etc. continuam passando sem mudança).

- [ ] **Step 6: Commit**

```bash
git add src/config/settings.py src/utils/image_fixer/watcher.py tests/test_image_fixer_watcher.py
git commit -m "feat(image-fixer): roteia jobs dentro do container 000-RENAMER"
```

---

### Task 2: Varredura inicial do daemon enxerga o container

**Files:**
- Modify: `image_fixer_daemon.py:1-88` (import e `_sweep_pending_jobs`)
- Test: `tests/test_image_fixer_daemon.py`

**Interfaces:**
- Consumes: `IMAGE_FIXER_RENAMER_SUBDIR: str` (Task 1), `state.is_generated_name(name: str) -> bool` (já existe).
- Produces: `daemon._job_candidates() -> list[Path]` — nova função auxiliar; `daemon._sweep_pending_jobs()` mantém a mesma assinatura de hoje (sem argumentos, sem retorno).

- [ ] **Step 1: Escrever o teste que falha**

Adicionar em `tests/test_image_fixer_daemon.py`, no import:

```python
from src.config.settings import IMAGE_FIXER_RENAMER_SUBDIR
```

E este teste, perto de `test_sweep_processa_jobs_pendentes_deixados_com_o_daemon_fora`:

```python
def test_sweep_processa_jobs_pendentes_dentro_do_container_renamer(monkeypatch, tmp_path):
    container = tmp_path / IMAGE_FIXER_RENAMER_SUBDIR
    pendente = container / "NOTAS FISCAIS"
    pendente.mkdir(parents=True)
    (pendente / "nfse.pdf").write_bytes(b"x")
    em_dia = container / "OUTRO JOB"
    em_dia.mkdir(parents=True)
    (em_dia / "nfse.pdf").write_bytes(b"x")
    state.mark_processed(em_dia)

    monkeypatch.setattr(daemon, "IMAGE_FIXER_DIR", tmp_path)
    processados = []
    monkeypatch.setattr(daemon, "_on_job_ready", processados.append)

    daemon._sweep_pending_jobs()

    assert processados == [pendente]
```

- [ ] **Step 2: Rodar o teste para confirmar que falha**

Run: `.venv/bin/pytest tests/test_image_fixer_daemon.py -k container_renamer -v`
Expected: FAIL — `processados` vem vazio (ou contém `container` inteiro), porque `000-RENAMER` hoje é tratado como um job único sem `prompt`/arquivos soltos, e `needs_processing` sobre ela mistura os dois jobs de dentro.

- [ ] **Step 3: Atualizar o import em `image_fixer_daemon.py`**

Trocar:

```python
from src.config.settings import IMAGE_FIXER_DIR, validate_paths  # noqa: E402
```

por:

```python
from src.config.settings import (  # noqa: E402
    IMAGE_FIXER_DIR,
    IMAGE_FIXER_RENAMER_SUBDIR,
    validate_paths,
)
```

- [ ] **Step 4: Extrair `_job_candidates()` e usá-la em `_sweep_pending_jobs`**

Substituir a função `_sweep_pending_jobs` inteira por:

```python
def _job_candidates() -> list[Path]:
    """Pastas candidatas a job na varredura inicial: filhas diretas de
    IMAGE_FIXER_DIR, exceto a subpasta container (IMAGE_FIXER_RENAMER_SUBDIR),
    cujas *subpastas* entram no lugar dela -- mesma regra de
    watcher.job_root_for."""
    resultado = []
    for entry in sorted(p for p in IMAGE_FIXER_DIR.iterdir() if p.is_dir()):
        if is_generated_name(entry.name):
            continue
        if entry.name == IMAGE_FIXER_RENAMER_SUBDIR:
            resultado.extend(
                p for p in sorted(entry.iterdir())
                if p.is_dir() and not is_generated_name(p.name))
            continue
        resultado.append(entry)
    return resultado


def _sweep_pending_jobs() -> None:
    """Processa na hora os jobs largados enquanto o daemon estava fora.

    Reboot, `systemctl restart` ou crash: a pasta ja esta la e o inotify nunca
    vai gerar evento pra ela, entao sem esta varredura o job fica parado pra
    sempre. Nao entra no debounce -- o daemon acabou de subir, ninguem esta
    copiando arquivo neste instante."""
    try:
        candidatos = _job_candidates()
    except OSError:
        logger.exception(f"Varredura inicial: nao consegui listar {IMAGE_FIXER_DIR}")
        return

    for job_dir in candidatos:
        try:
            pendente = needs_processing(job_dir)
        except OSError:
            logger.exception(f"Varredura inicial: nao consegui avaliar {job_dir.name}")
            continue
        if not pendente:
            continue
        logger.info(f"Varredura inicial: {job_dir.name} tem novidade, processando agora")
        _on_job_ready(job_dir)
```

- [ ] **Step 5: Rodar os testes para confirmar que passam**

Run: `.venv/bin/pytest tests/test_image_fixer_daemon.py -v`
Expected: PASS em todos, incluindo `test_sweep_processa_jobs_pendentes_deixados_com_o_daemon_fora` (comportamento de raiz sem mudança), `test_sweep_nao_quebra_se_a_pasta_base_nao_existe` e o novo teste do container.

- [ ] **Step 6: Commit**

```bash
git add image_fixer_daemon.py tests/test_image_fixer_daemon.py
git commit -m "feat(image-fixer): varredura inicial enxerga subpastas do container 000-RENAMER"
```

---

### Task 3: Instrução do agente muda para jobs de renomeação em lote

**Files:**
- Modify: `src/utils/image_fixer/agent.py:26-36` (`build_instructions`)
- Test: `tests/test_image_fixer_agent.py`

**Interfaces:**
- Produces: `agent.build_instructions(job_dir: Path, prompt_text: str, preprocess_summary: str, is_renamer: bool = False) -> str` — mesma assinatura de hoje mais o novo parâmetro opcional (chamadas existentes sem o argumento continuam funcionando).

- [ ] **Step 1: Escrever os testes que falham**

Adicionar em `tests/test_image_fixer_agent.py`, perto de `test_build_instructions_inclui_prompt_e_resumo`:

```python
def test_build_instructions_renamer_menciona_lote_e_stat():
    texto = build_instructions(
        Path("/job"), "2026.07.NF (numero).(tomador)", "(nada)", is_renamer=True)
    assert "RENOMEACAO EM LOTE" in texto
    assert "stat" in texto


def test_build_instructions_sem_renamer_nao_menciona_lote():
    texto = build_instructions(
        Path("/job"), "junte tudo em ordem", "(nada)")
    assert "RENOMEACAO EM LOTE" not in texto
```

- [ ] **Step 2: Rodar os testes para confirmar que falham**

Run: `.venv/bin/pytest tests/test_image_fixer_agent.py -k renamer -v`
Expected: FAIL — `TypeError: build_instructions() got an unexpected keyword argument 'is_renamer'`.

- [ ] **Step 3: Atualizar `build_instructions` em `src/utils/image_fixer/agent.py`**

Substituir a função inteira por:

```python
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
```

- [ ] **Step 4: Rodar os testes para confirmar que passam**

Run: `.venv/bin/pytest tests/test_image_fixer_agent.py -v`
Expected: PASS em todos, incluindo `test_build_instructions_inclui_prompt_e_resumo` (chamada sem `is_renamer` continua funcionando, default `False`) e os dois novos.

- [ ] **Step 5: Commit**

```bash
git add src/utils/image_fixer/agent.py tests/test_image_fixer_agent.py
git commit -m "feat(image-fixer): instrucao do agente muda para jobs de renomeacao em lote"
```

---

### Task 4: Pipeline detecta o modo renamer a partir do path do job

**Files:**
- Modify: `src/utils/image_fixer/pipeline.py:12,100` (import e chamada de `build_instructions`)
- Test: `tests/test_image_fixer_pipeline.py`

**Interfaces:**
- Consumes: `IMAGE_FIXER_RENAMER_SUBDIR: str` (Task 1), `agent.build_instructions(..., is_renamer: bool = False)` (Task 3).
- Produces: nenhuma interface nova exposta — `process_job(job_dir: Path) -> dict` mantém a mesma assinatura e formato de retorno de hoje.

- [ ] **Step 1: Escrever os testes que falham**

Adicionar em `tests/test_image_fixer_pipeline.py`, no import:

```python
from src.config.settings import IMAGE_FIXER_RENAMER_SUBDIR, IMAGE_FIXER_REPORT_FILE
```

E estes dois testes, perto de `test_process_job_fluxo_completo_grava_relatorio_e_marca_estado`:

```python
def test_process_job_repassa_is_renamer_true_quando_pai_e_o_container(tmp_path, monkeypatch):
    job_dir = tmp_path / IMAGE_FIXER_RENAMER_SUBDIR / "NOTAS FISCAIS"
    job_dir.mkdir(parents=True)
    (job_dir / "PROMPT.txt").write_text("2026.07.NF (numero).(tomador)")

    capturado = {}
    monkeypatch.setattr(pipeline.state, "needs_processing", lambda job_dir: True)
    monkeypatch.setattr(pipeline, "scan_images", lambda job_dir: [])

    def fake_build_instructions(job_dir, prompt_text, summary, is_renamer=False):
        capturado["is_renamer"] = is_renamer
        return "instrucoes"

    monkeypatch.setattr(pipeline, "build_instructions", fake_build_instructions)
    monkeypatch.setattr(
        pipeline, "run_agent",
        lambda job_dir, instrucoes: {"sucesso": True, "resultado": {}})
    monkeypatch.setattr(pipeline, "_post_webhook", lambda report: True)
    monkeypatch.setattr(pipeline.state, "mark_processed", lambda job_dir: None)

    pipeline.process_job(job_dir)

    assert capturado["is_renamer"] is True


def test_process_job_repassa_is_renamer_false_para_job_de_raiz(tmp_path, monkeypatch):
    (tmp_path / "PROMPT.txt").write_text("organize os documentos")

    capturado = {}
    monkeypatch.setattr(pipeline.state, "needs_processing", lambda job_dir: True)
    monkeypatch.setattr(pipeline, "scan_images", lambda job_dir: [])

    def fake_build_instructions(job_dir, prompt_text, summary, is_renamer=False):
        capturado["is_renamer"] = is_renamer
        return "instrucoes"

    monkeypatch.setattr(pipeline, "build_instructions", fake_build_instructions)
    monkeypatch.setattr(
        pipeline, "run_agent",
        lambda job_dir, instrucoes: {"sucesso": True, "resultado": {}})
    monkeypatch.setattr(pipeline, "_post_webhook", lambda report: True)
    monkeypatch.setattr(pipeline.state, "mark_processed", lambda job_dir: None)

    pipeline.process_job(tmp_path)

    assert capturado["is_renamer"] is False
```

- [ ] **Step 2: Rodar os testes para confirmar que falham**

Run: `.venv/bin/pytest tests/test_image_fixer_pipeline.py -k is_renamer -v`
Expected: FAIL — `capturado["is_renamer"]` vem `False` no primeiro teste (o path do job ainda não é consultado).

- [ ] **Step 3: Atualizar o import em `src/utils/image_fixer/pipeline.py`**

Trocar:

```python
from src.config.settings import IMAGE_FIXER_PDF_MAX_MB, IMAGE_FIXER_REPORT_FILE
```

por:

```python
from src.config.settings import (
    IMAGE_FIXER_PDF_MAX_MB,
    IMAGE_FIXER_RENAMER_SUBDIR,
    IMAGE_FIXER_REPORT_FILE,
)
```

- [ ] **Step 4: Calcular `is_renamer` e repassar em `process_job`**

Dentro de `process_job`, trocar:

```python
        prompt_text = _read_prompt(prompt_file)
        summary = _preprocess_summary(report['scan_results'], report['pdf_results'])
        instructions = build_instructions(job_dir, prompt_text, summary)
        agent_result = run_agent(job_dir, instructions)
```

por:

```python
        prompt_text = _read_prompt(prompt_file)
        summary = _preprocess_summary(report['scan_results'], report['pdf_results'])
        is_renamer = job_dir.parent.name == IMAGE_FIXER_RENAMER_SUBDIR
        instructions = build_instructions(job_dir, prompt_text, summary, is_renamer=is_renamer)
        agent_result = run_agent(job_dir, instructions)
```

- [ ] **Step 5: Rodar os testes para confirmar que passam**

Run: `.venv/bin/pytest tests/test_image_fixer_pipeline.py -v`
Expected: PASS em todos, incluindo os dois novos e o restante da suíte (nenhum outro teste depende da assinatura de `build_instructions`).

- [ ] **Step 6: Rodar a suíte inteira do IMAGE-FIXER**

Run: `.venv/bin/pytest tests/test_image_fixer_watcher.py tests/test_image_fixer_daemon.py tests/test_image_fixer_agent.py tests/test_image_fixer_pipeline.py tests/test_image_fixer_state.py tests/test_image_fixer_preprocess.py tests/test_image_fixer_pdf_compress.py tests/test_image_fixer_pdf_split.py -v`
Expected: PASS em tudo — confirma que as quatro tasks não quebraram nada do pipeline existente.

- [ ] **Step 7: Commit**

```bash
git add src/utils/image_fixer/pipeline.py tests/test_image_fixer_pipeline.py
git commit -m "feat(image-fixer): process_job detecta modo renamer pelo path do job"
```

---

## Depois da implementação

Reiniciar o serviço pra pegar o código novo:

```bash
systemctl --user restart pwa-image-fixer.service
```

O job real que já está esperando em `IMAGE-FIXER (0000)/000-RENAMER/NOTAS FISCAIS/` (com `prompt.txt` e os PDFs `NFSE_*.pdf`) será pego pela varredura inicial do próximo start do daemon, sem precisar tocar em nenhum arquivo pra rearmar o watcher.
