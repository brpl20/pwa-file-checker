# IMAGE-FIXER — suporte a `000-RENAMER` (design)

**Data:** 2026-07-31
**Status:** aprovado, pronto para plano de implementação
**Depende de:** [`2026-07-29-image-fixer-design.md`](2026-07-29-image-fixer-design.md) (arquitetura base)

## Problema

O IMAGE-FIXER já processa jobs de organização livre (uma subpasta direta de
`IMAGE-FIXER (0000)/`, com um `prompt.txt` em linguagem natural). Agora existe um caso de uso
diferente: renomear em lote notas fiscais de serviço (NFSE) seguindo um **padrão fixo de nome**
(ex.: `2026.07.NF (nº da nota).(nome do tomador de serviços)`), não uma instrução livre de
organização. O usuário já criou `IMAGE-FIXER (0000)/000-RENAMER/NOTAS FISCAIS/` com os PDFs e um
`prompt.txt` descrevendo o padrão. O pipeline atual não processaria isso corretamente: como
`000-RENAMER` é filha direta de `IMAGE_FIXER_DIR`, ela seria tratada como *o próprio job* (sem
`prompt.txt` na raiz dela, sem PDFs soltos ali), e `NOTAS FISCAIS/` ficaria invisível ao
watcher/varredura.

## Contexto de uso

- `000-RENAMER/` é uma pasta **container**, não um job. Job continua sendo "uma pasta com
  `prompt.txt` e arquivos soltos dentro", só que agora pode estar um nível mais fundo quando o
  pai imediato é `000-RENAMER/` — ex.: `000-RENAMER/NOTAS FISCAIS/`. Fora de `000-RENAMER`, nada
  muda: continua valendo o modelo atual (subpasta direta de `IMAGE_FIXER_DIR` = job).
- Pode existir mais de uma subpasta dentro de `000-RENAMER` ao mesmo tempo (`NOTAS FISCAIS`,
  outra que o usuário criar depois) — cada uma é um job independente, com seu próprio
  `.image-fixer-state.json` / `_RELATORIO-IMAGE-FIXER.md`, exatamente como já acontece hoje entre
  `ELIZABETE/` e qualquer outra pasta de cliente na raiz.
- O `prompt.txt` de um job renamer não é "faça o que achar melhor" — é uma convenção de nome que
  deve ser aplicada **a cada arquivo da pasta**, sem exceção. Isso é qualitativamente diferente do
  uso atual do `prompt.txt` (instrução livre, o agente decide o que fazer), então a instrução que o
  agente recebe precisa deixar isso explícito.
- As notas fiscais nem sempre trazem a competência (mês/ano) de forma óbvia no conteúdo do PDF.
  Quando isso acontecer, o agente deve olhar a data de inserção do arquivo na pasta (via `stat`,
  já que ele roda com Bash) como pista para o `yyyy.mm` do nome — não é um dado 100% confiável,
  mas é o melhor sinal disponível, e "nada muito fancy": nenhuma extração de data entra no
  pipeline Python, é o próprio agente que decide olhando o arquivo.

## Arquitetura

Reaproveita o pipeline existente (debounce → pré-processamento → agente → relatório → webhook →
estado) sem alterar suas etapas internas. A mudança é **só na descoberta de qual pasta é um
job** e **no texto de instrução** montado para o agente.

### 1. Descoberta de job (`watcher.py`, `image_fixer_daemon.py`)

Novo caso especial: se o primeiro componente do caminho relativo a `IMAGE_FIXER_DIR` for a
subpasta renamer (`IMAGE_FIXER_RENAMER_SUBDIR`, nova constante em `settings.py`), o job root é o
**segundo** componente, não o primeiro:

- `000-RENAMER/NOTAS FISCAIS/nfse.pdf` → job root `000-RENAMER/NOTAS FISCAIS`
- `000-RENAMER/nfse.pdf` (arquivo solto direto em `000-RENAMER`, sem subpasta) → ignorado; não há
  job pra mapear ainda. Mesmo tratamento hoje dado a eventos direto na raiz de `IMAGE_FIXER_DIR`.
- fora de `000-RENAMER` → comportamento atual, sem mudança.

A varredura inicial (`_sweep_pending_jobs`, cobre reboot/restart do daemon) recebe a mesma regra:
ao iterar os filhos diretos de `IMAGE_FIXER_DIR`, se o filho for `000-RENAMER`, itera as
subpastas dela como candidatas a job em vez de tratá-la como job única; senão, comportamento
atual.

### 2. Instrução do agente (`agent.py`, `pipeline.py`)

`process_job` calcula `is_renamer = job_dir.parent.name == IMAGE_FIXER_RENAMER_SUBDIR` e repassa
pra `build_instructions(job_dir, prompt_text, preprocess_summary, is_renamer)`.

Quando `is_renamer` é `True`, o texto montado deixa explícito (além do que já é comum a todo
job — restrição à pasta, ignorar arquivos do próprio pipeline):

- isto é um lote de renomeação: o `prompt_text` é uma convenção de nome fixa, não uma lista de
  tarefas — aplique o padrão a **cada** arquivo de entrada da pasta;
- extraia os campos do padrão (nº da nota, nome do tomador, etc.) lendo o conteúdo de cada PDF;
- quando a competência (mês/ano) não estiver clara no conteúdo do documento, use a data de
  inserção do arquivo na pasta (`stat`) como pista.

Fora disso (`is_renamer=False`), o texto continua idêntico ao atual — nenhuma mudança de
comportamento para jobs de organização livre.

## Estrutura de arquivos

Nenhum arquivo novo em `src/utils/image_fixer/`. Mudança dentro dos módulos existentes:

```
src/config/settings.py           — + IMAGE_FIXER_RENAMER_SUBDIR
src/utils/image_fixer/watcher.py — job_root_for() reconhece o container
image_fixer_daemon.py            — _sweep_pending_jobs() itera o container
src/utils/image_fixer/agent.py   — build_instructions() ganha parâmetro is_renamer
src/utils/image_fixer/pipeline.py — process_job() calcula is_renamer e repassa
```

## Configuração

`src/config/settings.py`:

```python
IMAGE_FIXER_RENAMER_SUBDIR = '000-RENAMER'
```

## Testes

1. **Roteamento de job dentro do container** — evento em
   `000-RENAMER/NOTAS FISCAIS/arquivo.pdf` mapeia pro job root `000-RENAMER/NOTAS FISCAIS`;
   evento direto em `000-RENAMER/arquivo.pdf` (sem subpasta) mapeia pra `None`.
2. **Varredura inicial enxerga o container** — `_sweep_pending_jobs` com `000-RENAMER` contendo
   duas subpastas pendentes dispara processamento para as duas, não para `000-RENAMER` em si.
3. **Instrução muda com `is_renamer`** — `build_instructions(..., is_renamer=True)` menciona
   aplicar o padrão a todos os arquivos e checar a data de inserção; `is_renamer=False` mantém o
   texto atual, sem essa menção.
4. **`process_job` detecta o modo correto** — job cujo pai é `000-RENAMER` chama
   `build_instructions` com `is_renamer=True`; qualquer outro job (raiz), com `False`.

## Fora de escopo

- **Extração/parsing de data em Python** — a leitura do PDF e a decisão de qual data usar
  continuam 100% a cargo do agente (Claude Code headless rodando `stat`/lendo o PDF), como já é o
  padrão do IMAGE-FIXER pra qualquer decisão de conteúdo.
- **Múltiplos containers configuráveis** — só `000-RENAMER` entra agora; generalizar pra N
  containers fica pra quando (e se) aparecer um segundo caso real.
- **Mudança em pré-processamento, relatório, webhook ou estado** — continuam exatamente como
  estão, só a descoberta de job e a instrução do agente mudam.
