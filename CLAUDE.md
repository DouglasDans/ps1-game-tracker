# PS1 Game Tracker

> Centro de informações do PS1 Pro: daemon + interface única controlada por controle, exibida na TV (1080p). Rastreia sessões de jogo automaticamente (estilo Steam), agrega estatísticas e, no futuro, expõe informações do próprio console. Dados locais em SQLite com espelho no Notion.

Documentação completa do escopo: https://www.notion.so/PS1-Pro-Session-Tracker-Escopo-do-Projeto-36327b83275c80f797e0dfd09e479892
Acesso via MCP: `mcp__claude_ai_Notion__notion-fetch` com a URL acima.

---

## Visão do produto

Tudo numa interface única, navegada 100% por controle, na TV. Dois pilares, nesta ordem de prioridade:

1. **Games** — informações e listas de jogos, horas por jogo, trackeamento completo de sessões, e o máximo de estatísticas qualitativas que os dados permitirem. RetroAchievements saiu do roadmap (2026-09-27): muito esforço pra pouco retorno, já que o próprio emulador mostra as conquistas.
2. **Console** — informações do sistema do PS1 Pro: armazenamento, RAM, uso de CPU/GPU e configurações do sistema (escopo exato ainda a definir). Telemetria já coletada pelo `sys-monitor` (temperatura, throttling, erros) entra aqui, numa futura aba de Ajustes — não nas estatísticas de jogo.

## O que é o PS1 Pro

Mini console retro construído pelo usuário: um **Raspberry Pi 5** (Debian 13 Trixie, aarch64) montado num case de **PlayStation 1 original (SCPH-9001)**, que boota direto num launcher — sem desktop/X11 — e é operado inteiramente por controle (DualShock 3 via Bluetooth).

- **PS1 OSD Launcher** (`~/ps1-osd-laucher` no Pi): launcher Python/pygame que imita o BIOS do PS1; serviço systemd, sobe no boot.
- **Emuladores**: DuckStation e SwanStation/PCSX-ReARMed (PS1), PPSSPP (PSP), Flycast (Dreamcast), RetroArch (multi) + PS2 real via OPL/SMB numa rede ethernet isolada (192.168.0.0/24).
- **Rede**: WiFi com IP estático `192.168.1.150`.
- **Armazenamento**: SD para o OS + pendrive USB 116GB NTFS para as ROMs (`/mnt/usb-flash`).
- **Extras**: YouTube TV via Chromium kiosk (Wayland/cage), backup de saves via rclone → Google Drive.
- **Este projeto** é a camada de tracking + dashboard desse ecossistema.

---

## Stack

| Camada         | Tecnologia                                   |
| -------------- | -------------------------------------------- |
| Daemon + API   | Python 3.11+ / FastAPI / asyncio             |
| Banco de dados | SQLite 3 (stdlib `sqlite3`)                  |
| Enriquecimento | IGDB API                                     |
| Sync           | Notion API / `notion-client` (Fase 5)        |
| Frontend       | HTML5 / CSS3 / Vanilla JS                    |
| Serviço        | systemd (system service, `User=douglasdans`) |
| Browser        | Chromium kiosk via `cage` (Wayland)          |

---

## Comandos essenciais

```bash
# Ambiente de desenvolvimento
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt

# Servidor de desenvolvimento
uvicorn daemon.main:app --reload --port 8080

# Frontend local contra dados de produção (workflow preferido para mexer no web/)
# O web/data/api.js aponta hardcoded para http://192.168.1.150:9876 (Pi de produção)
# e o daemon tem CORS liberado — basta servir a pasta web/ estaticamente:
python3 -m http.server 8000 -d web
# Abrir http://localhost:8000 — alterações no front aparecem no reload, dados reais do Pi

# Testes (obrigatório antes de qualquer commit)
pytest

# Deploy no Pi
./install.sh
sudo systemctl enable ps1-tracker && sudo systemctl start ps1-tracker

# Status / logs do serviço
sudo systemctl status ps1-tracker
journalctl -u ps1-tracker -f
```

---

## Estrutura de pastas

```
ps1-game-tracker/
├── daemon/
│   ├── watchers/
│   │   ├── procfs.py        # DuckStation + PPSSPP via /proc/PID/fd/ [FASE 1]
│   │   ├── samba.py         # PS2 via OPL / smbstatus [FASE 2]
│   │   ├── lrtl.py          # RetroArch .lrtl import [FASE 2]
│   │   └── vita.py          # tempo de jogo do PS Vita (JSON do vita-sync) -> sessões
│   ├── enricher.py          # IGDB (thread de background, throttle, retry)
│   ├── activity.py          # padrão dia/hora + streak (timezone-aware) [FASE 4]
│   ├── system.py            # aba Sistema: leitura ao vivo de /proc, /sys, vcgencmd [FASE 8]
│   ├── journal.py           # aba Sistema: histórico/alertas/perf por sessão lidos do journal [FASE 8]
│   ├── collection.py        # Stats › Biblioteca: jogos no disco cruzados com os jogados
│   ├── session_manager.py   # open/close/heartbeat de sessão [FASE 1]
│   ├── db.py                # schema SQLite + funções de acesso [FASE 1]
│   └── main.py              # FastAPI app + threads [FASE 1]
├── sync/
│   └── notion_sync.py       # Notion sync periódico [FASE 5]
├── web/
│   ├── index.html           # shell mínimo: carrega app.js como módulo
│   ├── app.js               # roteador de telas + top/bottom bar + Gamepad API
│   ├── utils.js             # formatação (tempo/data), logos de plataforma, gradientes
│   ├── style.css            # dark theme 10-foot p/ TV 1080p (contraste AA, tipografia grande)
│   ├── screens/
│   │   ├── home.js          # carrossel de recentes + hero + seção de stats globais
│   │   ├── detail.js        # detalhe do jogo: stats estendidas + histórico de sessões
│   │   ├── library.js       # grid completo com filtros por plataforma (L1/R1)
│   │   └── system.js        # aba Sistema: status do console ao vivo (polling 2s)
│   ├── data/
│   │   └── api.js           # fetch da API (same-origin em prod; Pi em dev local)
│   └── assets/              # logos de plataforma (ps1/ps2/psp/dc/sega)
│       └── buttons/         # ícones de botão PS dos hints do rodapé (face = outline, resto = plain)
├── tests/
│   ├── conftest.py
│   ├── test_db.py
│   ├── test_procfs.py
│   └── test_session_manager.py
├── systemd/
│   └── ps1-tracker.service  # gerado pelo install.sh
├── install.sh
├── config.toml              # não versionado (gitignored)
├── config.toml.example      # template versionado
├── pyproject.toml           # pytest config
└── requirements.txt / requirements-dev.txt
```

---

## Padrões de código

- **Tipagem**: type hints obrigatórios em todas as funções públicas
- **Conexão SQLite**: sempre injetada como parâmetro (`conn: sqlite3.Connection`) — nunca singleton global. **Uma conexão por dono**: cada request abre a sua via `Depends(get_conn)` (`daemon/main.py`), a thread de polling e o enricher têm cada um a sua. Nunca compartilhar uma conexão entre threads — o `sqlite3` embaralha cursores concorrentes (respostas com linhas de outra query, `InterfaceError: another row available`, 500s); foi o bug da aba Mensal mostrando dados diferentes a cada F5 (2026-09-27), coberto por `test_stats_endpoints_stay_consistent_under_concurrent_requests`
- **Threads**: polling loop em `threading.Thread(daemon=True)`, parado via `threading.Event`
- **Config**: lida uma vez no startup via `tomllib` (Python 3.11+ stdlib) e passada como `dict`
- **Imports**: stdlib → terceiros → internos, separados por linha em branco

---

## Schema do banco de dados

```
┌─────────────────────────────────────────────────────────┐
│ games                                                   │
├─────────────────────────────────────────────────────────┤
│ id                    INTEGER PK                        │
│ file_path             TEXT UNIQUE  ← chave natural      │
│ file_md5              TEXT                              │
│ display_name          TEXT                              │
│ canonical_name        TEXT  ← normalizado (sem região)  │
│ platform              TEXT  ← PS1 / PS2 / PSP / …      │
│ cover_url             TEXT                              │
│ genre                 TEXT                              │
│ release_year          INTEGER                           │
│ summary               TEXT  ← sinopse (IGDB)             │
│ developer             TEXT  ← involved_companies onde     │
│                                   developer=true, joined  │
│ publisher             TEXT  ← involved_companies onde     │
│                                   publisher=true, joined  │
│                                   (pode repetir developer) │
│ game_modes            TEXT  ← ex: "Single player,        │
│                                   Multiplayer"            │
│ enriched_at           DATETIME                          │
│ notion_page_id        TEXT                              │
│ igdb_id               INTEGER  ← mesmo id p/ CTTR PS2   │
│ screenscraper_id      INTEGER    e CTTR PSP; agrupa UI   │
│ ra_game_id            INTEGER  ← diferente por platform │
│ enrichment_retries    INTEGER  ← falhas acumuladas;      │
│                                   desiste em >= 3        │
└────────────────────────┬────────────────────────────────┘
                         │ 1
                         │
                         │ N
┌────────────────────────▼────────────────────────────────┐
│ sessions                                                │
├─────────────────────────────────────────────────────────┤
│ id               INTEGER PK                             │
│ game_id          INTEGER FK → games.id                  │
│ source           TEXT  ← duckstation / ppsspp / samba / │
│                              retroarch / vita           │
│ started_at       DATETIME                               │
│ ended_at         DATETIME                               │
│ heartbeat_at     DATETIME                               │
│ duration_s       INTEGER                                │
│ ended_abnormally INTEGER  ← 0 / 1                       │
│ synced_to_notion INTEGER  ← 0 / 1                       │
└─────────────────────────────────────────────────────────┘

VIEW played_sessions
  sessions fechadas com duration_s >= MIN_SESSION_S (120s, em db.py).
  Sessões mais curtas são "abri pra testar": ficam no banco, mas toda
  query de estatística lê desta view — contagem, tempo, dias, streak,
  listas. Jogo só com sessões curtas some da biblioteca. Exceções que
  leem sessions direto: sessão ativa/heartbeat/crash recovery e o delta
  do lrtl_importer (senão reimportaria sessões curtas a cada boot).

VIEW playtime_summary
  Agrega played_sessions por canonical_name (ou file_path).
  Expõe: id, file_path, display_name, platform, cover_url,
         genre, release_year, developer, game_modes, summary,
         session_count, total_seconds, days_played, last_played,
         last_source.
  Usada pelo endpoint GET /games.
```

---

## Arquitetura — decisões-chave

### Por que procfs para DuckStation?

DuckStation tem `playtime.dat` interno, mas armazena apenas tempo total acumulado + timestamp do último acesso — sem granularidade de sessão. A única forma de capturar sessões individuais (start/end times) é via `/proc/PID/fd/`, detectando o file descriptor da ROM aberta.

### Por que SQLite como fonte da verdade?

Zero latência, zero dependência de rede. Notion é espelho periódico para acesso remoto — falha de rede não quebra o tracking.

### RetroArch é diferente do DuckStation

O `.lrtl` do RetroArch armazena dados por sessão com timestamps. O `lrtl_importer` (Fase 2) lê esses arquivos no encerramento do processo e importa para o SQLite. DuckStation não tem equivalente — procfs é obrigatório.

### Crash recovery

Sessões sem `ended_at` com `heartbeat_at` > 5 minutos atrás são consideradas órfãs e fechadas no último `heartbeat_at` registrado.

---

## Configuração

`config.toml` (não versionado — copiar de `config.toml.example`):

```toml
[daemon]
poll_interval_s = 3
port = 9876          # porta real usada no Pi
db_path = "~/.local/share/ps1-tracker/tracker.db"

[watchers]
process_names = ["duckstation-qt", "duckstation", "DuckStation", "PPSSPPSDL", "ppsspp"]
rom_extensions = [".cue", ".chd", ".bin", ".iso", ".cso", ".pbp"]
rom_dirs = ["/mnt/usb-flash"]   # whitelist — apenas ROMs nestes diretórios são rastreadas
```

**DuckStation AppImage:** o processo que mantém o fd da ROM aberto é `AppRun.wrapped`, não `duckstation`. O watcher resolve isso varrendo todos os fds e subindo a árvore de processos via `PPid` — o pai do `AppRun.wrapped` tem "DuckStation" no cmdline. Não é necessário ajustar `process_names` para o AppImage funcionar.

**rom_dirs (whitelist):** fundamental para evitar que arquivos de cache do emulador com extensão `.bin` (ex: `vulkan_shaders.bin`) sejam registrados como jogos. Adicionar mais diretórios se os ROMs estiverem em outros mounts.

---

## Deploy no Raspberry Pi

```bash
git clone <repo> ~/ps1-game-tracker
cd ~/ps1-game-tracker
./install.sh
cp config.toml.example config.toml
nano config.toml        # configurar tokens e paths
sudo systemctl enable ps1-tracker && sudo systemctl start ps1-tracker
```

O serviço usa `User=douglasdans` e `After=network.target smbd.service` (gerado pelo `install.sh`).

---

## Diagnóstico remoto do Pi

A API está em `http://192.168.1.150:9876`. Comandos úteis para diagnóstico sem SSH:

```bash
# Ver todos os jogos com playtime
curl -s http://192.168.1.150:9876/games | python3 -m json.tool

# Jogos sem cover (enriquecimento pendente ou falhou)
curl -s http://192.168.1.150:9876/games | python3 -c "
import json, sys
games = json.load(sys.stdin)
no_cover = [g for g in games if not g['cover_url']]
with_cover = [g for g in games if g['cover_url']]
print(f'Total: {len(games)} | Com cover: {len(with_cover)} | Sem cover: {len(no_cover)}')
for g in no_cover:
    print(f'  [{g[\"platform\"] or \"?\"}] {g[\"display_name\"]}')
"

# Buscar jogo específico por nome
curl -s http://192.168.1.150:9876/games | python3 -c "
import json, sys
games = json.load(sys.stdin)
for g in games:
    if 'sonic' in g['display_name'].lower():
        print(json.dumps(g, indent=2))
"

# Sessão ativa agora
curl -s http://192.168.1.150:9876/sessions/active | python3 -m json.tool
```

---

## Fases de implementação

| Fase                    | Status | Escopo                                                                                          |
| ----------------------- | ------ | ----------------------------------------------------------------------------------------------- |
| 1 — Core                | ✅     | SQLite + procfs_watcher + session_manager + API mínima                                          |
| 1.5 — Metadados locais  | ✅     | display_name (Path.stem) + platform (por path/source); fix multi-track via select_preferred_rom |
| 1.6 — Dedup multi-disco | ✅     | normalize_game_name strip all trailing `(...)` + canonical_name + session flip fix              |
| 2 — Captura completa    | ✅     | samba_watcher (PS2) + lrtl_importer (RetroArch)                                                 |
| 3 — Enriquecimento      | ✅     | IGDB enricher (background thread, throttle, retry)                                              |
| 4 — Frontend TV         | ✅     | Home/Detail/Library, Gamepad API, dark theme 10-foot, stats globais e por jogo                  |
| 5 — Notion Sync         | ⬜     | Push sessão + cron diário                                                                       |
| 6 — RetroAchievements   | ❌     | Fora do roadmap (2026-09-27) — aba Conquistas removida do Detail; coluna `ra_game_id` mantida   |
| 7 — Produção            | ⬜     | OSD Launcher integration + config completo                                                      |
| 8 — Console info        | 🟡     | Aba Sistema: Agora, Histórico, Por sessão, Alertas ✅ (2026-10-17); próximo: ajustes             |

### MVP validado no Pi (2026-05-23)

Confirmado em produção com DuckStation AppImage + PPSSPP:

| Jogo                            | Source      | Resultado                 |
| ------------------------------- | ----------- | ------------------------- |
| CTR - Crash Team Racing         | duckstation | ✅ detectado              |
| Gran Turismo 2                  | duckstation | ✅ detectado              |
| Crash Bandicoot                 | duckstation | ✅ detectado              |
| Gran Turismo (PSP)              | ppsspp      | ✅ detectado              |
| Michael Jackson: The Experience | ppsspp      | ✅ detectado              |
| vulkan_shaders.bin              | —           | ✅ filtrado pelo rom_dirs |

**Fase 1.5 concluída (2026-05-23):** `display_name` agora é o stem do filename; `platform` inferido por segmento de path (`/PS1/`, `/PSP/`) com fallback por source. Fix de multi-track: `select_preferred_rom()` em `procfs.py` garante `.chd > .cue > .bin` — evita flip de sessão quando múltiplos fds de faixa estão abertos.

**Fase 1.6 concluída (2026-05-23):** `normalize_game_name` strip iterativo de todos os grupos `(...)` finais — região, versão, track, disco. `SessionManager` compara por `canonical_name` evitando session flip quando DuckStation alterna entre fds de tracks. `playtime_summary` agrega por `canonical_name`. Descoberta relevante: DuckStation não mantém `.cue` aberto — apenas os `.bin` dos tracks ficam nos fds.

**Fase 2 concluída (2026-05-23):** `samba_watcher` parseia `smbstatus -L` para detectar ISOs PS2/OPL abertas via SMB (requer entrada no sudoers). `lrtl_importer` lê `.lrtl` do RetroArch e importa sessões por delta em relação ao acumulado já no DB — disparado no startup e quando o processo RetroArch encerra. Novos campos opcionais no config: `samba_rom_dirs`, `retroarch_playlist_dirs`, `samba_debounce_polls` (default 3 — OPL solta o lock brevemente durante boot). `strip_ps2_serial` em `session_manager.py` remove o prefixo serial OPL (`SLUS_NNN.NN.`) do display_name/canonical_name. `lrtl_importer` aplica `normalize_game_name` no stem do `.lrtl` para que histórico RetroArch e procfs agregem corretamente na `playtime_summary`.

**Tempo de jogo do PS Vita (2026-11-25):** `daemon/watchers/vita.py`. O serviço `ps1-vita-sync` (repo `vita-sync-pi`) exporta, depois de cada ciclo de saves, um JSON por título em `~/.local/share/vita-sync/playtime/` (`{id, seconds, title, mtime}`; `seconds` = total acumulado do BetterTrackPlug, `mtime` = UTC). O watcher guarda o último total por ID (tabela `vita_playtime_seen`): **primeira leitura = só a base, sem sessão**; total cresceu = uma sessão `source='vita'` da diferença, terminando em `mtime` (UTC naive, como `datetime('now')`); total diminuiu (plugin resetou) = nova base. Sessão e nova base saem no mesmo commit. **Sessões longe do Pi (2026-11-28):** o plugin vitasync grava o total a cada vez que um jogo fecha, e o JSON traz `history` ([{seconds, mtime}], do mais antigo ao mais novo); cada degrau acima do último total visto vira uma sessão própria terminando no `mtime` daquele degrau (3 sessões de 2 h em dias diferentes = 3 sessões, não 6 h). Sem `history`, igual a antes. **Apps hospedeiros (2026-11-28):** `HOST_IDS` = `RETROLNCR` (jogos de PSP/PS1 abertos pelo RetroFlow) e `EMU4VPLUS` (Emu4Vita++). Cada degrau deles traz o jogo: `game_id` → sessão em `vita://<ID>` (mesmo jogo do Adrenaline; título do JSON desse ID) ou `rom` → `retroarch://<normalize_game_name(stem)>` com plataforma pela pasta da ROM (`_platform_from_db_name`), o mesmo jogo do RetroArch no Pi. Degrau sem jogo não conta. `RETROFLOW` (menu) segue em `IGNORED_IDS`. Lido no startup e a cada `vita_import_interval_s` (60) no loop de polling — o Vita não tem evento de "jogo fechou". Config: `[watchers] vita_playtime_dir` (vazio = desligado) e `[vita_aliases]` (ID → nome canônico). Plataforma pelo prefixo do ID: `SL*/SC*` = PS1, `UL*/UC*` = PSP, o resto = **PS Vita** (inclui homebrew como GTA SA e Ship of Harkinian). `IGNORED_IDS` lista ferramentas e launchers (VitaShell, Emu4Vita++, AutoPlugin, TrackPlug, VitaXMB…) que nunca viram jogo. **Agrupamento com o que já existe:** apelido da config; senão um jogo da **mesma plataforma** cujo nome bata ignorando maiúsculas e pontuação ("God of War®: Ghost of Sparta" cai em "God of War - Ghost of Sparta"); senão o título limpo (sem ®™©) ou o próprio ID. Como a `playtime_summary` agrupa por `canonical_name` + plataforma, PS1 e PSP do Vita somam nas sessões do DuckStation/PPSSPP. Sessões < 120 s ficam no banco (a view `played_sessions` as esconde). Os jogos novos só são enriquecidos (IGDB) no próximo restart do daemon. Emu4Vita++ não grava tempo por ROM; desde 2026-11-28 o plugin vitasync anota a ROM (ver apps hospedeiros).

**Fase 4 concluída (2026-05-31, polish TV em 2026-07-09):** frontend em vanilla JS com módulos ES (`app.js` roteia `screens/home|detail|library`). Gamepad API mapeia botões para KeyboardEvents sintéticos (✕=Enter, ○=Escape, □=Square, L1/R1, d-pad). Passe de usabilidade TV (2026-07-09): scroll por setas no detail e na seção de stats, contraste `--text-muted` corrigido para ~6.2:1, escala tipográfica 10-foot, hints de rodapé contextuais por tela, polling de `/sessions/active` a cada 10s, "Mais jogados" com capas reais + % do tempo total, API/host derivados da origem da página (IP do Pi pode mudar sem quebrar).

**Estatísticas ampliadas (2026-07-10):** `daemon/activity.py` — `GET /stats/activity` calcula padrão por dia da semana/hora e streak (atual + recorde) a partir de todas as sessões fechadas, convertendo UTC→`America/Sao_Paulo` antes de agrupar (senão sessão de fim de noite vaza pro dia seguinte). Streak "atual" considera ontem como válido se hoje ainda não teve sessão (não zera por não ter jogado ainda hoje). `genre`/`release_year` passam a ser expostos em `/games` (antes só no detail). Frontend: Library ganha ordenação (mais jogado / recente / A-Z) via chip — decisão explícita de não ter busca por texto, já que o sistema é 100% controle, sem teclado. Stats ganham cards/barras de streak, gênero, década e dia da semana.

**Redesign TV do Detail (2026-07-12):** tela do jogo refeita em formato "painel de console" (referências: PS5 game hub, Steam Big Picture — ver guidelines 10-foot: corpo ≥22-28px em 1080p, safe area 5%). Root font-size 18→22px e `--side-pad` 64→96px (afeta todas as telas). Layout: coluna lateral fixa (cover 280px + insights: média/sessão, mais longa, melhor dia, primeira vez, dias jogados) + coluna principal rolável (título, tempo total como hero stat, sinopse com clamp de 6 linhas, últimas 8 sessões com barra proporcional à duração + contador das restantes, placeholder RetroAchievements). Backdrop com gradiente da cor dominante da cover, extraída via canvas em `extractDominantColor` (`utils.js`) — images.igdb.com envia `Access-Control-Allow-Origin: *`, então canvas não fica tainted; cache em Map por URL; fallback sem cover usa `cardGradient` atenuado. Logos de plataforma: nome em texto só aparece como fallback quando não há logo asset (sem duplicação logo+nome). Nota de teste: eventos de tecla do Chrome DevTools às vezes não acionam scroll — o caminho real é o Gamepad API despachando `KeyboardEvent` sintético, que funciona; testar scroll via `document.dispatchEvent`.

**Design system unificado — cards + rail (2026-07-12):** duas primitivas de layout padronizam todas as telas: `.stat-panel` (container de card para qualquer gráfico/stat/informação — fundo raised, header interno) e `.side-rail`/`.rail-item` (navegação vertical à esquerda, com estados `.active` = aplicado e `.focused` = foco do d-pad). Stats: todas as seções em panels. Library: filtros de plataforma + ordenação viraram rail vertical (← do grid entra no rail, ↑↓ navega, ✕ aplica, → volta; L1/R1 seguem ciclando filtro direto). Detail: rail de seções abaixo da cover (**Visão geral / Sessões / Conquistas**, padrão PS4) — header do jogo (título/meta/hero stats) persistente acima do conteúdo da aba; Visão geral = insights em cards + sinopse; Sessões = lista completa (o limite de 8 caiu — aba própria com scroll via → e ↑↓); Conquistas = placeholder da Fase 6 no lugar definitivo.

**Stats como página com abas verticais + L1/R1 (2026-07-12):** Stats saiu da home e virou rota própria (`screens/stats.js`) — o item do header deixou de ser scroll disfarçado. Navegação de topo estilo console: **L1/R1 alterna Games ↔ Stats** globalmente via `initPageSwitcher` em `app.js`, mas só quando a tela atual está em `TOP_PAGES` — Library (sub-tela de Games) mantém L1/R1 para filtro de plataforma sem conflito. Stats organizada em **abas verticais** (rail esquerda, padrão PS4): Visão geral (cards + mais jogados), Atividade (dia da semana + período do dia), Biblioteca (plataforma/gênero/desenvolvedora/década/modo em 2 colunas) — cada aba cabe numa tela sem scroll; ↑/↓ troca de aba. Plano futuro registrado: detail em abas verticais (Visão geral / Sessões / Conquistas) junto com a Fase 6.

**Backdrop dinâmico na home (2026-07-12):** o hero da home ganha gradiente com a cor dominante da cover do jogo selecionado (mesma `extractDominantColor` do detail, cache compartilhado — navegar o carrossel troca a cor instantaneamente após a primeira extração). Guarda por token contra respostas assíncronas fora de ordem ao navegar rápido. Tile Library faz fade-out do backdrop; jogo sem cover usa `cardGradient` atenuado.

**Redesign TV das Stats (2026-07-12):** dia da semana virou gráfico de colunas verticais (skyline) com pico destacado por peso tipográfico (não por cor — cor segue a entidade, não o rank); novo bloco "Período do dia" com 4 cards (madrugada/manhã/tarde/noite) agregando o `by_hour` de `/stats/activity` que o front não usava. `aggregateBy` em `stats.js` agora recebe keyFn que retorna array de tokens: campos IGDB compostos (`genre`, `developer`, `game_modes` — strings joined por vírgula) são divididos via `splitField` e cada token credita o tempo do jogo — antes "Racing, Simulator" e 4 variações de "Single player, Multi…" apareciam como categorias distintas. Largura das barras normalizada pelo maior item (não pelo total). Insights do detail em cards (mesmo visual das linhas de sessão).

**Metadados IGDB ampliados (2026-07-10):** `enricher.py` passa a pedir `summary`, `involved_companies.company.name`/`.developer` e `game_modes.name` do IGDB (antes só `name,genres.name,cover.image_id,first_release_date`). `involved_companies` é filtrado por `developer == True` antes de juntar os nomes — evita creditar a publisher como desenvolvedora. Campos novos (`summary`, `developer`, `game_modes`) expostos em `/games` e `/games/{id}`; detail page ganha seção "Sinopse" e developer/game_modes na linha de meta; Stats ganha barras "por desenvolvedora" e "por modo de jogo". **Jogos já enriquecidos no Pi não recebem os campos novos automaticamente** — rodar `POST /admin/reset-enrichment` uma vez após o deploy pra reprocessar a biblioteca.

**Redesign TV — import Turno 4/5 do Claude Design, backend (2026-07-27):** importado documento de exploração do claude.ai/design ("Interface de TV para PS1 Pro") com o próximo redesign de Home/Detail/Library/Stats — implementação em fases na branch `design/home-tv-turno4`. Fase 1 (backend): `enricher.py` passa a extrair também `involved_companies.publisher` (mesmo padrão do `developer`, tolerando lista vazia — indie/homebrew não tem publisher creditado; uma company pode ser developer E publisher ao mesmo tempo em título autopublicado). `publisher` novo campo em `games`. `playtime_summary` ganha `days_played` (`COUNT(DISTINCT DATE(started_at))`) e `summary` — o carrossel da Home precisa dessas infos por jogo sem round-trip extra por seleção (TV precisa responder instantâneo a ← →). `get_stats_summary` ganha `total_sessions` e `total_days_played` (dias distintos com qualquer sessão, **não** é a soma de `days_played` por jogo — um dia com sessão em 2 jogos diferentes conta 1 vez no total global). `compute_activity_patterns` (`daemon/activity.py`) ganha `by_day`: lista dos últimos 91 dias (janela fixa terminando hoje, fuso America/Sao_Paulo) com total de segundos por dia — alimenta o heatmap de atividade tipo GitHub contribution graph que entra no Stats global e no Detail por jogo. Frontend (concluído): chrome global com nav em pílula + ícones (Material Symbols Rounded vendorizado, `web/assets/fonts/`, sem CDN), Home (hero 2 colunas + grid 2×3 de stats), Detail (aba Estatísticas por jogo substitui Sessões — dashboard com mês/heatmap/ritmo/dia da semana/hora, tudo calculado no client a partir de `d.sessions`, sem endpoint novo), Library e Stats globais redesenhados.

**Fidelidade visual ao mock (2026-07-27):** primeira passada das fases de frontend reaproveitou classes/tokens já existentes no app (`.insight-card`, `.stat-panel`, cores roxas, `system-ui`) em vez dos valores literais do `.dc.html` — usuário corrigiu: o motivo de mandar o HTML do Claude Design é fidelidade exata, não uma reinterpretação. Correção: `Archivo` (400-800) e `Roboto Mono` (400-500) vendorizados localmente (`web/assets/fonts/archivo-latin.woff2`, `roboto-mono-latin.woff2` — cada arquivo é uma fonte variável do Google que cobre todos os pesos precisados, então só 2 arquivos ~35KB cada; subset "latin" já cobre acentuação PT-BR). `--bg`/`--bg-raised`/`--bg-card` trocados pros hex literais do mock (`#0b0d12`/`#0e1017`/`#171a22`); `--side-pad` virou 76px fixo (não mais `clamp()`) e as dimensões de card (`--card-w` etc.) passaram a bater com a variante `cardsE` do mock — o alvo é sempre TV 1920×1080 fixa, então não há motivo pra manter escala fluida. Anel de seleção (`.game-card.selected`, `.lib-card.selected`) virou branco (`--select`), não mais azul — o mock usa branco para indicar seleção/foco em todo lugar. Cada tela ganhou classes próprias pros componentes novos (`.hero-stat-tile*` na Home, `.pg-panel*` no dashboard do Detail e reaproveitado no Stats globais) em vez de continuar reaproveitando `.insight-card`/`.stat-panel`/`.section-header` — evita que ajustar uma tela vaze pra outra.

**Canvas de design ampliado para 2260×1271 (2026-08-01):** reverte a decisão de 2026-07-27 ("o alvo é sempre TV 1920×1080 fixa") — o canvas fixo escalado por `fitViewport()` (`web/app.js`) e `#viewport` (`web/style.css`) passou de 1920×1080 para 2260×1271 (mesma proporção 16:9). Motivo: no TV 1080p real a UI estava grande demais; o canvas maior faz tudo desenhar ~15% menor via downscale do `transform: scale()`, sem precisar tocar em nenhum valor de px do resto do stylesheet — só as duas constantes do canvas. Nenhum outro px hardcoded referenciava 1920/1080 além desses dois lugares. Junto: `.hero-platform-logo` (meta da Home) subiu de 40px para 30px de height e ganhou `max-width: none` — as logos de plataforma são wordmarks bem largos (proporção 3.5:1 a 7.2:1, ex: PS1 5.14:1), então o `max-width: 90px` herdado de `.platform-logo` sempre foi o gargalo real do `object-fit: contain`, não a altura; subir só a altura não tinha efeito visível algum até remover esse teto. Pra abrir espaço pro wordmark maior sem quebrar a linha de metadados, `genre` e `developer` no hero da Home (`web/screens/home.js`) passaram a mostrar só o primeiro valor (antes do `,`) em vez da lista IGDB completa — ex: "Platform, Sport, Adventure" → "Platform".

**Tipografia e ícones fora do mock (2026-09-27):** reverte parte da fidelidade ao mock de 2026-07-27 — o **Roboto Mono** (labels, hints, meta, relógio) saiu por **Open Sans 600** (`web/assets/fonts/open-sans-latin.woff2`, variável 400–700), e todo `text-transform: uppercase` + letter-spacing largo saiu junto: texto em sentence case em todo o app, inclusive strings que estavam hardcoded em caps no JS (meses/dias abreviados, "Últimas 13 semanas" etc.). Archivo segue como display. Material Symbols passou para **Rounded preenchido (FILL=1)**, recortado via `icon_names=` do Google Fonts css2 — 268KB → 4,5KB, mas o woff2 só contém os ícones usados: ícone novo renderiza como texto até rebaixar a fonte com ele incluído. Hints do rodapé usam os SVGs de `web/assets/buttons/` (só PS, sem detecção de controle: muitos controles genéricos se identificam como Xbox).

**Stats — aba Mensal (2026-09-27):** `GET /stats/monthly` (`compute_monthly` em `daemon/activity.py`) devolve o mês atual + os 12 anteriores (mais recente primeiro), agrupando por mês local (UTC→America/Sao_Paulo, mesmo motivo do `/stats/activity`) a partir da `played_sessions`. Por mês: tempo, sessões, dias, jogos, jogos novos (primeira sessão de **todo** o histórico caiu no mês) e top 3 agrupado por canonical_name+platform (igual à biblioteca). Front: nova aba vertical **Mensal** entre Atividade e Biblioteca — mês atual em destaque (jogo do mês, top 3, comparação % com o mês anterior) + grade 6×2 dos 12 anteriores. Cada card tem fundo **sólido** na cor do jogo do mês via `tintByCover` — matiz da capa (mesma extração da Home/Detail) com saturação/luminosidade fixas (`hsl(h 45% 24%)`), porque a cor crua pode ser quase branca (GT4) e apagar o texto; `--accent-game` nos valores. Usuário rejeitou o `glowCGradient` nos cards (visual "vidro") — preferiu cor sólida. **Evolução (2026-09-27):** entre o destaque e a grade, gráfico de linhas dos 10 jogos mais jogados de **todo** o histórico (`GET /stats/monthly-series`, `compute_monthly_series`; eixo do primeiro mês com dados até hoje, meses vazios = 0). Formato de **ênfase**: as 10 linhas em cinza, só a selecionada na cor da capa com valor por mês — 10 cores de capa ao mesmo tempo colidem (GT2/3/4) e na TV não há hover. Com foco no conteúdo (→), ↑↓ troca o jogo destacado em vez de rolar; a aba precisa caber numa tela por isso.

**Stats — aba Evolução (2026-10-03):** o gráfico de evolução (dentro da aba Mensal) mostrava o top 10 **do histórico** com subtítulo "Top 10 · horas em outubro" e legenda ordenada pelo mês — parecia um top do mês, e o jogo #1 de outubro (Burnout 3, 17min no histórico) não aparecia. Os gráficos saíram da Mensal (que voltou a ser só destaque do mês + grade 6×2 dos 12 anteriores — usuário gosta desses cards e rejeitou trocá-los por uma faixa compacta) para uma aba própria **Evolução**, logo abaixo: **<Mês> dia a dia** (top 10 do mês corrente — com menos jogos no mês, mostra só os que tem —, horas **acumuladas** por dia — `GET /stats/daily-series`, `compute_daily_series`; `daily` vai do dia 1 até hoje, `days_in_month` dá o eixo do mês inteiro) em cima, **Evolução geral** (top 10 do histórico, ordenado pelo total, legenda com o total) embaixo. Os dois gráficos compartilham o código de ênfase (`chartPanel`/`highlightSeries` recebem um objeto chart); ↑↓ percorre as duas legendas como uma lista só (10 + 10), cada gráfico mantém seu jogo destacado. O fetch do daily-series é opcional no front (`.catch(() => null)`): backend sem o endpoint só some com o gráfico do mês, não derruba a tela. Ícone da aba é `timelapse` porque o woff2 recortado só tem os ícones já usados. Lembrete: sessão ativa não entra em nenhuma estatística até fechar (`played_sessions`), e a tela carrega os dados uma vez ao abrir.

**Detail — Tempo por mês em linha (2026-10-03):** na aba Estatísticas do jogo, as barras do ano corrente (jan–dez) viraram o mesmo gráfico de linha da Evolução, uma linha só na cor do jogo (`--accent-game`), com valor por mês. Janela móvel dos **últimos 12 meses** terminando no mês atual — não esbarra em meses futuros vazios nem zera em janeiro. As peças de gráfico (escalas, grade/eixos, linha destacada) saíram de `stats.js` para `web/charts.js`, compartilhado pelas duas telas; tudo continua calculado no client a partir de `d.sessions`, sem endpoint novo.

**Fase 3 concluída (2026-05-30):** `daemon/enricher.py` — IGDB como único enricher (ScreenScraper descartado). `enrich_game` busca por `canonical_name` + filtro de platform (PS1=7, PS2=8, PSP=38); plataformas não mapeadas buscam sem filtro. Thread de background com fila (`enricher_loop`): seeded no startup com todos os jogos `enriched_at IS NULL`, e enfileira novos jogos detectados pelo polling loop. Throttle de 0.3s entre requests para respeitar 4 req/s do IGDB. `RateLimitError` (429): não incrementa `enrichment_retries` — game re-enfileirado após sleep de 10s. Desiste após 3 boots com falha (`enrichment_retries >= 3`). Token Twitch cacheado em `igdb_token.json` ao lado do DB (~62 dias). Schema: campo `enrichment_retries INTEGER DEFAULT 0` adicionado via `ALTER TABLE`. Configurar no Pi: adicionar `[igdb]` com `client_id` e `client_secret` ao `config.toml`.

**Fase 8 — aba Sistema, "Agora" (2026-10-17):** o item "Ajustes" do topo (placeholder sem tela) virou **Sistema** (`screens/system.js`), terceira página do L1/R1 (`TOP_PAGES = home, stats, system`). **Só TV** — sem responsividade/celular (decisão do usuário). Reaproveita as primitivas das Estatísticas (`.side-rail`, `.pg-panel`, `.stats-card`, `.platform-bar-row`); cores de status só nesta tela (`--sys-ok` = o mesmo verde do chip "CONTROLE 1", `--sys-warn`, `--sys-bad`). `GET /system/live` (`daemon/system.py`, `SystemProbe`) devolve temperatura, frequência, throttling decodificado (bits 0-3 "agora" vs 16-19 "desde o boot", sticky), CPU total/por núcleo, carga, uptime, memória, discos (SD/Retrogaming/PS2SMB — mount ausente ou "zumbi" com I/O error aparece como Desmontado), eth0/wlan0, controles (`/proc/bus/input/devices`, handler `jsN`), top 8 processos **agrupados por nome** (o Chromium que exibe a própria tela roda ~6 processos; `python3` vira o nome do script) e estado dos serviços. Tudo sem root (daemon roda como douglasdans, grupo `video` pro `vcgencmd`); ~20ms por leitura. CPU/rede/processos são taxas contra a leitura anterior — **uma instância só do probe** no `main.py`, e a tela re-renderiza a cada 2s preservando o scroll. Parsers puros testáveis em `tests/test_system.py`. A fonte de ícones foi rebaixada com `monitor_heart, thermostat, speed, developer_board, storage, lan, dns, warning, history` (os dois últimos já para as próximas abas). Teste headless: com `--virtual-time-budget` o Chromium não executa o callback da View Transition — pra screenshot, zerar `document.startViewTransition` antes do `navigate()`; no aparelho a transição funciona normalmente. Histórico (gráficos) e alertas virão do **journal** (fonte única de logs do Pi: `sys-monitor`, `ingame-status`, `alert`), não de um banco novo.

**Fase 8 — Histórico, Por sessão, Alertas (2026-10-17):** três abas novas no rail da Sistema, todas lidas do **journal** via `daemon/journal.py` (`journalctl -o json` dos identificadores `sys-monitor`, `ingame-status`/`session-perf` (nome antigo), `ps1-tracker`, `alert`; ~30ms pra 7 dias, sem cache nem tabela — o daemon está no grupo `adm`). Endpoints: `GET /system/history?hours=6|24|168` (240 baldes: temperatura **máxima**, memória e CPU médias, throttling por balde; faixas de sessão a partir de `session_start/end`, descartando fechadas com < `MIN_SESSION_S`, igual à `played_sessions`), `GET /system/alerts` (7 dias), `GET /system/sessions` e `GET /system/sessions/{id}` (métricas do `ingame-status` de uma sessão). Atenção ao formato: `sys-monitor` loga `mem=DISPONÍVEL/total`, o `ingame-status` loga `mem=USADO/total`. Front: gráficos temporais próprios em `system.js` (`timeChart`, eixo x em tempo real, linha quebrada onde não há dado — Pi desligado não vira rampa) reaproveitando as classes `.evo-grid/.evo-axis/.evo-line-focus`; escalas y fixas por métrica (90°C, 100%, 4GB) pra 6h e 7d serem comparáveis; viewBox ≈ largura real do painel (`CHART_BOX` 1700 / `NARROW_BOX` 1180) pra o texto dos eixos ter o mesmo tamanho nas duas abas. Controle: ↑↓ no conteúdo troca a janela (Histórico) ou a sessão (Por sessão), rola (Agora/Alertas). Mensagens de alerta vêm cruas do kernel/serviços → escapadas (`esc`). Cada carregamento de aba tem token: resposta atrasada de aba abandonada não sobrescreve a atual, e o polling do Agora só reagenda se ainda for a resposta corrente. Reiniciar o daemon com jogo rodando abria sessão nova e deixava a anterior órfã — corrigido logo depois (ver abaixo).

**Sessão sobrevive a restart do daemon + ponto de alerta no topo (2026-10-17):** no startup, depois do `crash_recovery` (que só fecha abertas com heartbeat > 5 min), `SessionManager.adopt_open_session()` assume a sessão aberta mais recente (`get_open_sessions`) como ativa — o primeiro poll vê o mesmo `canonical_name` e a sessão continua; se o jogo já fechou, o polling fecha como sempre. Abertas extras (restarts antigos) são fechadas no último heartbeat (`close_orphan_session`, mesma conta do crash_recovery). Loga `session_resume ... reason=daemon_restart`. O `polling_loop` herda o `source` da sessão adotada, senão uma sessão de PS2 perderia o debounce do Samba no primeiro poll. Caso real que motivou: restart no meio de Midnight Club 3 partiu a sessão em 437 (órfã, 40s) + 438. (Um ponto âmbar de "alerta não visto" no item Sistema do topo foi feito e **removido a pedido do usuário** no mesmo dia — não recolocar.)

**Stats › Biblioteca vira "a coleção" (2026-10-17):** a aba tinha 6 painéis iguais de "tempo por X" (plataforma/gênero/desenvolvedora/década/modo) — "onde gastei tempo" já está na Visão geral. Agora mostra a coleção: `GET /stats/collection` (`daemon/collection.py`) varre os pendrives a cada chamada (~10ms, 83 jogos; pastas → plataforma em `COLLECTION_FOLDERS`) e cruza com a `playtime_summary` por `canonical_name` + plataforma (ou plataforma NULL — alguns jogos do RetroArch ficaram sem). Agrupamento: um arquivo "principal" por jogo (`.chd/.cue/.gdi/.iso/...` e cartuchos); `.bin` só conta se não for faixa de `.cue` de mesmo nome nem estiver numa pasta de `.gdi`; `.raw` e o `games.bin` do OPL nunca; `.cue` na pasta do Mega Drive = Mega-CD; multi-disco e variantes (GT2 Arcade/Simulation) colapsam pelo `normalize_game_name`. "Jogado" = tem sessão ≥ `MIN_SESSION_S`; `opened_only` separa "abriu < 2 min" (Banjo-Kazooie 118s, Crazy Taxi 44s…) de "nunca aberto". Front: cards (no disco, jogados, não jogados, lançamento médio), "Por plataforma" com "N de M" + horas, Engajamento (Favoritos ≥ 5h / Algumas vezes / Uma sessão / Só abriu, com mini-capas), gênero com nº de jogos + horas, linha do tempo de lançamento (capas empilhadas no ano, favoritos destacados) e "Faz tempo que não joga" (≥ 1h, sem jogar há 30+ dias). Desenvolvedora, Década e Modo de jogo saíram. Fetch da coleção é opcional no front (`.catch(() => null)`). Preview sem reiniciar o daemon: uvicorn com `lifespan="off"` numa porta extra servindo o mesmo banco (sem polling), aberto pelo IP do Pi — por `localhost` o `api.js` cai no modo dev e consulta a produção.

**Alertas: journal completo, tela sem ruído (2026-10-17):** o journal (`alert`) guarda todo alerta — decisão do usuário. A aba Alertas (`journal.alerts`) esconde os explicados pela própria sessão: `smb_conn_error`/`ps2_link_down`/`controller_lost` até 120s antes do `session_end` daquela sessão e `smb_conn_error` nos primeiros 90s (handover do OPL ao carregar). Os 120s vêm do caso real: desligar o PS2 derruba o cabo, o SMB só cai ~60s depois (keepalive TCP), e o `session_end` vem após o debounce — ~65s no total.

