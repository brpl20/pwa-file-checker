# IMAGE-FIXER — design

**Data:** 2026-07-29
**Status:** aprovado, pronto para plano de implementação

## Problema

Usuários deixam fotos e PDFs soltos em `IMAGE-FIXER (0000)/<job>/` esperando que alguém
transforme aquilo num anexo pronto para o PROJUDI: fotos com cara de scanner, PDFs abaixo do
limite de tamanho de upload (~5MB), na ordem certa. Hoje isso é feito à mão. O `scanify`
(spec anterior, 2026-07-27) já resolve o efeito de scanner para uma foto por vez, mas não existe
nada que observe a pasta, decida quando os arquivos de um job estão completos, nem que organize
o resultado final. Este design é a "etapa 2" citada como fora de escopo naquela spec.

## Contexto de uso

- **Local:** `BASE_DIR / 'IMAGE-FIXER (0000)'` — segue a mesma convenção `(0000)` das pastas
  utilitárias do escritório (`ASFALTO (0000)`, etc.), fora do universo de pastas de cliente.
- **Unidade de trabalho:** cada subpasta direta de `IMAGE-FIXER (0000)/` é um **job**
  independente — ex.: `IMAGE-FIXER (0000)/CLIENTE-X/` com fotos/PDFs soltos dentro.
- **Instrução do job:** um arquivo `PROMPT`/`prompt` (com ou sem `.txt`/`.md`) escrito em
  linguagem natural, dizendo o que fazer com aquele job específico (comprimir, juntar,
  ordenar, renomear — varia por job, não é fixo).
- **Uso real:** usuário vai arrastando arquivos pra pasta aos poucos; não há um sinal explícito
  de "terminei". Por isso o debounce de 5 minutos é o único jeito de saber que o job está pronto
  pra processar sem interromper quem ainda está inserindo arquivo.
- **Execução:** tudo por terminal, processo persistente rodando sempre (`systemd --user`,
  mesmo padrão do `insync.service`), não um cron periódico — precisa reagir a mudanças em
  tempo real pra o debounce fazer sentido.

## Arquitetura

```
IMAGE-FIXER (0000)/<job>/
        │  evento de arquivo (watchdog)
        ▼
 1. Listener + debounce (por job, 5 min de silêncio)
        ▼
 2. Pré-processamento determinístico (Python, sem IA)
        │  scanify em imagens · ghostscript em PDF > 5MB · split se não couber
        ▼
 3. Agente (Claude Code headless, restrito à pasta do job)
        │  lê o PROMPT · decide e executa juntar/ordenar/renomear
        ▼
 4. Relatório na pasta do job + webhook N8N
        ▼
 5. Marca estado (evita reprocessar sem novidade)
```

### 1. Listener e debounce (`watcher.py`)

`watchdog.Observer` observando `IMAGE_FIXER_DIR` de forma recursiva. Cada evento é mapeado para
a subpasta de primeiro nível onde ocorreu (o *job root*) — eventos em `IMAGE-FIXER (0000)/X/sub/a.jpg`
contam para o job `X`. Um dicionário `job_root -> threading.Timer` guarda o temporizador de cada
job: todo evento cancela e recria o timer daquele job com `IMAGE_FIXER_DEBOUNCE_SECONDS` (300s).
Quando o timer dispara sem ter sido cancelado de novo, o job entra na fila de processamento.

Eventos em arquivos gerados pelo próprio pipeline (estado, relatório, saídas `-scan`/`-comprimido`)
são ignorados pelo watcher — senão o próprio processamento reagendaria a si mesmo.

### 2. Pré-processamento determinístico (`preprocess.py`)

Roda **antes** do agente porque é barato, determinístico e não precisa de julgamento — não faz
sentido gastar uma chamada de IA pra saber que um PDF de 40MB precisa ser comprimido.

- **Imagens** (mesma lista de extensões que o `scanify` aceita) → processadas pelo pipeline de
  `src/utils/scanify`, gravando o resultado **ao lado do original** com sufixo `-scan.jpg`
  (não sobrescreve — mesmo princípio de "degradar com segurança" da spec do scanify). O agente
  decide na etapa 3 se troca o original pelo scaneado.
- **PDFs acima de `IMAGE_FIXER_PDF_MAX_MB` (5MB)** → comprimidos com o comando `gs` já
  documentado no README, gravando `-comprimido.pdf` ao lado do original. Se ainda assim passar
  do limite, tenta um nível mais agressivo de downsample; se mesmo assim não couber, divide em
  partes com `pypdf` (`-parte1-de-N.pdf`, `-parte2-de-N.pdf`, ...), cada uma abaixo do limite, e
  registra no relatório que não foi possível comprimir sem dividir.

Cada arquivo gerado nesta etapa é adicionado à lista de "materiais disponíveis" que a etapa 3
recebe — o agente escolhe o que usar, não o pré-processamento.

### 3. Agente — Claude Code headless (`agent.py`)

Depois do pré-processamento, roda:

```bash
claude -p "<prompt montado>" \
  --add-dir "<pasta do job>" \
  --tools "Read,Write,Edit,Bash" \
  --permission-mode <a definir no plano> \
  --output-format json
```

com `cwd` do subprocesso já na pasta do job. O prompt montado inclui: o conteúdo do arquivo
PROMPT do job, a lista de arquivos originais e gerados pelo pré-processamento (com tamanhos), e
instrução explícita de que ele está restrito àquela pasta e deve ignorar arquivos de estado
(`.image-fixer-*`) e o próprio relatório.

O agente é quem de fato decide e executa: juntar PDFs numa ordem, descartar o scan que ficou
ruim, renomear pro padrão do escritório, etc. — conforme o que o PROMPT daquele job pedir. Isso é
deliberado: **o pipeline não fixa regra de "sempre juntar" ou "sempre separar"**, essa lógica
varia por job e mora no PROMPT, não no código.

**Risco em aberto** (a resolver no plano de implementação): qual `--permission-mode`/escopo de
`--allowedTools` roda sem prompt interativo (necessário, é processo desatendido) mas sem dar ao
Bash acesso irrestrito fora da pasta do job. `--add-dir` restringe Read/Write/Edit; Bash não é
automaticamente contido pelo mesmo mecanismo.

### 4. Relatório e notificação

Ao final do job, grava `_RELATORIO-IMAGE-FIXER.md` dentro da própria pasta do job (o que foi
comprimido, dividido, o que o agente decidiu e por quê) e faz POST de um resumo pro mesmo webhook
N8N de produção usado por `cron_runner.py`/`audio_daily_runner.py`.

### 5. Estado / idempotência

Cada job guarda `.image-fixer-state.json` (mtime do último processamento). No disparo do
debounce, compara com o mtime mais recente entre os arquivos "reais" do job (excluindo estado,
relatório e saídas do próprio pipeline); se não há nada mais novo que o último processamento,
pula — mesmo padrão de idempotência do `audio_daily_runner.py`. Se o timer disparar e não houver
nenhum arquivo PROMPT no job, pula e loga aviso — não processa sem instrução.

## Estrutura de arquivos

```
src/utils/image_fixer/
  __init__.py
  watcher.py     — observer watchdog + debounce por job
  preprocess.py  — scan-effect (via scanify) + compressão/split de PDF
  agent.py       — monta o prompt e roda `claude -p`, parseia a saída
  state.py       — leitura/escrita do marcador de estado por job
  pipeline.py    — orquestra: preprocess -> agent -> relatório -> webhook
image_fixer_daemon.py   — entrypoint: inicia o listener e roda pra sempre
```

## Configuração

`src/config/settings.py`:

```python
IMAGE_FIXER_DIR = BASE_DIR / 'IMAGE-FIXER (0000)'
IMAGE_FIXER_DEBOUNCE_SECONDS = 300
IMAGE_FIXER_PDF_MAX_MB = 5
IMAGE_FIXER_PROMPT_STEMS = ['prompt']          # comparação case-insensitive
IMAGE_FIXER_PROMPT_EXTS = ['', '.txt', '.md']
IMAGE_FIXER_STATE_FILE = '.image-fixer-state.json'
IMAGE_FIXER_REPORT_FILE = '_RELATORIO-IMAGE-FIXER.md'
```

## Systemd

`pwa-image-fixer.service` — `Type=simple`, `ExecStart=.venv/bin/python image_fixer_daemon.py`,
`Restart=on-failure`, habilitado com `systemctl --user enable --now`. Processo de vida longa,
sem timer — mesmo padrão do `insync.service` já rodando na máquina.

## Testes

1. **Debounce por job** — eventos simulados; só dispara processamento após
   `IMAGE_FIXER_DEBOUNCE_SECONDS` sem novidade, e um evento novo antes disso reinicia a contagem.
2. **Compressão de PDF** — PDF sintético > 5MB fica ≤ 5MB após o `gs`; se não couber, cai pro
   caminho de divisão e cada parte fica ≤ 5MB.
3. **Seleção de arquivos elegíveis** — arquivos de estado/relatório/saída do próprio pipeline são
   ignorados tanto pelo watcher quanto pelo pré-processamento.
4. **Montagem do comando do agente** — com subprocess mockado, garante que `--add-dir` recebe
   exclusivamente a pasta do job (nunca `BASE_DIR` inteiro).
5. **Idempotência** — job com estado salvo e nenhum arquivo mais novo não dispara reprocessamento.

## Empacotamento

Adicionar ao `requirements.txt`:

```
watchdog>=4.0
pypdf>=4.0
```

## Fora de escopo

- **OCR / extração de texto** — não pedido.
- **ffmpeg** — está disponível na máquina, mas nenhum passo deste design usa vídeo hoje; fica
  disponível pra quando aparecer um caso de uso real, não entra no v1.
- **UI/dashboard** — só terminal, log e systemd, como pedido.
- **Regra fixa de "sempre juntar PDFs" ou "sempre manter separado"** — decisão fica 100% a cargo
  do PROMPT interpretado pelo agente, não é lógica de pipeline.
