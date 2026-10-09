# PWA File Checker

Script para verificar a integridade e organização das pastas de clientes.

## Verificações

1. Identificar pastas de CONSULTAS desatualizadas (sem modificação em 30 dias)
2. Identificar pastas que estão ocupando muito espaço (top 10 maiores)
3. Copiar os Modelos da pasta Raíz (ZMODELOS) para a Pasta Modelos (MODELOS)
4. Verificar integridade dos nomes das pastas (padrão `NOME (numero)`)
5. Verificar problemas de nomeação de arquivos (extensões, padrões de data, CNIS)

## Execução

### Manual
```bash
.venv/bin/python run.py
```

## Scanify — foto de documento com cara de escaneado

Recorta, endireita e limpa fotos de documentos (boleto, A4, RG/CNH) para
anexar no PROJUDI. A proporção é recuperada da própria foto, não assumida.

```bash
.venv/bin/python scanify.py <dir_saida> <foto> [<foto> ...] [--no-review]
```

O resultado sai com um nível de confiança:

| Nível | O que foi feito |
|---|---|
| `alto` | perspectiva corrigida com a proporção real do documento |
| `medio` | apenas endireitado e cortado na caixa envolvente |
| `baixo` | sem recorte, só limpeza — **confira esse à mão** |

Com a revisão ligada (padrão), o Claude classifica cada saída em
`ok` / `suspeito` / `ruim` e o veredito vai para `relatorio.json` no
diretório de saída.

> **LGPD:** a revisão envia a IMAGEM do documento para o OpenRouter. Use
> `--no-review` para processar sem enviar nada a terceiros.

### Automatizada (Cron)
O script `cron_runner.py` executa todas as verificações, gera um JSON estruturado e envia para o webhook do N8N.

```bash
.venv/bin/python cron_runner.py
```

**Agendamento:** Toda Quarta-Feira às 09:00 via systemd timer.
Se o computador estiver desligado no horário, executa automaticamente na próxima inicialização (`Persistent=true`).

**Comandos úteis:**
```bash
# Executar manualmente
systemctl --user start pwa-file-checker.service

# Ver status do timer
systemctl --user list-timers

# Ver logs
cat cron_runner.log
journalctl --user -u pwa-file-checker.service
```

## Audio Daily Runner (transcrição + relatório de atendimentos)

Roda diariamente às 04:00, varre `BASE_DIR/<CLIENTE (XXX)>/ATENDIMENTO/` por arquivos de áudio, transcreve com **faster-whisper** localmente (sem expor o áudio) e gera um relatório estruturado via **OpenRouter**.

### Saída ao lado do áudio

```
ATENDIMENTO/
├── audio-atendimento-2026-05-06.m4a
├── audio-atendimento-2026-05-06.m4a.transcricao.txt
└── audio-atendimento-2026-05-06.m4a.relatorio.md
```

Idempotente: pula áudios cujo `.transcricao.txt` e `.relatorio.md` já existem e estão mais recentes que o áudio.

### Configuração

No `.env`:
```
WHISPER_MODEL=small            # tiny, base, small, medium, large-v3
WHISPER_DEVICE=cpu             # cpu ou cuda
WHISPER_COMPUTE_TYPE=int8      # int8 (rápido CPU) | float16 (GPU)
WHISPER_LANGUAGE=pt

OPENROUTER_API_KEY=sk-or-...   # https://openrouter.ai/keys
OPENROUTER_MODEL=anthropic/claude-sonnet-4
```

Sem `OPENROUTER_API_KEY` o relatório é pulado mas a transcrição continua funcionando.

### Comandos úteis

```bash
# Executar manualmente
.venv/bin/python audio_daily_runner.py
systemctl --user start pwa-audio-transcriber.service

# Ver status do timer
systemctl --user list-timers | grep audio

# Logs
tail -f audio_daily_runner.log
journalctl --user -u pwa-audio-transcriber.service -f
```

### LGPD

- **Áudio**: 100% local. Whisper roda no seu computador, áudio nunca sai.
- **Texto da transcrição**: enviado à OpenRouter para gerar o resumo. Trate o modelo escolhido como você trataria um terceiro com acesso aos dados do cliente. Para conformidade total, use modelo com acordo DPA ou rode resumo localmente também (Ollama, futuramente).

## IMAGE-FIXER (listener persistente de documentos)

Observa `BASE_DIR/AA --- ATIVOS ESCRITORIO/IMAGE-FIXER (0000)/<job>/`. Cada subpasta é um job
independente: o usuário solta fotos/PDFs e um arquivo `PROMPT` (ou
`prompt.txt`/`prompt.md`) dizendo o que fazer. Depois de 5 minutos sem
nenhuma mudança naquele job, o pipeline roda:

1. Fotos ganham efeito de scanner (`scanify`), gravado em
   `.image-fixer-scans/` — original nunca é tocado.
2. PDFs acima de 5MB são comprimidos via ghostscript; se não couber, são
   divididos em partes.
3. O `claude` CLI roda em modo headless, restrito à pasta do job, e executa
   de fato o que o PROMPT pediu (renomear, ordenar, juntar).
4. Um relatório é gravado em `_RELATORIO-IMAGE-FIXER.md` dentro do job (com o
   resumo do que o agente relatou) e o mesmo resumo é postado no webhook N8N
   dos outros runners.

Processo persistente (não é cron) — roda como serviço systemd sempre de pé.

Detalhes que importam ao operar:

- **Ao subir, o daemon varre as pastas existentes** e processa na hora quem tem
  novidade — job largado durante um reboot ou `restart` não gera evento de
  inotify e ficaria parado para sempre.
- **Os arquivos que o próprio pipeline gera não contam como entrada**:
  `.image-fixer-state.json`, `_RELATORIO-IMAGE-FIXER.md`, `.image-fixer-scans/`,
  `<nome>-comprimido.pdf` e `<nome>-parteN-de-M.pdf`. Sem isso cada rodada
  recomprimiria a saída da anterior (`doc-comprimido-comprimido.pdf`...).
- **Um job só é processado uma vez por vez**: disparo novo enquanto o agente
  ainda roda naquela pasta é ignorado (fica registrado no log).
- **Job que falha também é marcado como processado** — melhor uma falha visível
  no relatório/webhook do que um laço reprocessando a noite toda. Depois de
  corrigir a causa, toque em qualquer arquivo da pasta para reenfileirar o job.

### Comandos úteis

```bash
# Rodar manualmente em primeiro plano (Ctrl+C para parar)
.venv/bin/python image_fixer_daemon.py

# Serviço
systemctl --user status pwa-image-fixer.service
systemctl --user restart pwa-image-fixer.service
tail -f image_fixer_daemon.log
```

O serviço chama o `claude` CLI pelo PATH, e o PATH de um serviço `systemd --user`
não inclui `~/.local/bin`. A unit em `~/.config/systemd/user/pwa-image-fixer.service`
precisa de `Environment=PATH=/home/brpl/.local/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin`;
sem isso todo job morre com `FileNotFoundError: 'claude'` (aconteceu em 16/09/2026).

## Configuração geral

```bash
cp .env.example .env   # e ajuste o BASE_DIR
```

- `.env` — define `BASE_DIR` (diretório raiz dos arquivos), webhook, chaves de API.
  Aceita `~` para o home. Veja `.env.example` para a lista completa.
- `src/config/settings.py` — constantes e thresholds
- Webhook N8N configurado em `cron_runner.py`

`run.py`, `cron_runner.py` e `audio_daily_runner.py` validam os caminhos antes
de começar e param com mensagem clara se o `BASE_DIR` não existir — esses
scripts apagam pastas com `rmtree`, então rodar com raiz errada é destrutivo.
O `scanify.py` não depende do `BASE_DIR` e roda sem `.env`.

## ToDo

1. ~~Adicionar um CRON Job para Execução do Script~~ (feito - systemd timer semanal)
2. ~~Enviar notificação~~ (feito - webhook N8N)
3. Criar Backup automatizado - rsync?
4. Adicionar acesso remoto ao rsync/backups - NAS?
5. Melhorar sistema de integridade geral => criar script separado para Não Clientes
6. Melhorar sistema de integridade geral => compressão e diminuição dos arquivos
7. Melhorar sistema de integridade geral => melhorar sistema de nomeação dos `CNIS`
8. Adicionar mini servidor com raspberrypi
9. Adicionar compressor PDF > 5mb?

`gs -sDEVICE=pdfwrite -dCompatibilityLevel=1.4 -dPDFSETTINGS=/screen -dNOPAUSE -dQUIET -dBATCH -dDetectDuplicateImages=true -dEmbedAllFonts=false -dSubsetFonts=true -dConvertCMYKImagesToRGB=true -dCompressFonts=true -dDownsampleColorImages=true -dColorImageResolution=72 -dDownsampleGrayImages=true -dGrayImageResolution=72 -dDownsampleMonoImages=true -dMonoImageResolution=72 -sOutputFile=highly_compressed.pdf input.pdf`
