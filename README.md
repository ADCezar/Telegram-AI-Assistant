# Telegram-AI-Assistant

A 24/7, single-user modular **Telegram AI Personal Assistant** engineered to run reliably on low-memory Linux VPS instances (`~800 MiB` RAM, `systemd`), powered by **`google-genai`** (Gemini Interactions API + native Function Calling), **Obsidian via GitHub REST API**, **Google Workspace**, and **SQLite (WAL)**.

Instead of rigid slash commands for every task, you chat naturally in **English or Romanian** using **text, voice notes, photos, or PDFs**, while the agent routes actions across 21 modular tools with strict safety gates, interactive confirmation buttons, prefix caching, and automatic model failover.

---

## Architecture Overview

```mermaid
flowchart TD
    User["User on Telegram (Text / Voice / Photo / PDF)"] --> Gate["core/auth.py (ALLOWED_USER_ID Gate)"]
    Gate --> Main["main.py (PTB Async App + JobQueue)"]
    Main --> Media["core/media.py (Turn-Scoped Media Buffer)"]
    Main --> Agent["core/agent.py (Gemini Interactions Tool Loop + Fallback)"]
    Agent <--> Registry["core/registry.py (21 Tools + Risk Tiers 0/1/2)"]
    Agent <--> DB[("core/db.py — SQLite WAL")]
    Registry --> Confirm["core/confirmations.py (InlineKeyboard Tier 2 Gate)"]
    Confirm --> DB
    Registry --> Obsidian["tools/obsidian.py (GitHub REST API + SSRF-Safe URL Fetch)"]
    Registry --> Reminders["tools/reminders.py (SQLite + JobQueue + 0-Token Digest)"]
    Registry --> Memory["tools/memory.py (Long-Term user_facts)"]
    Registry --> VM["tools/vm_monitor.py (/proc Metrics + systemd)"]
    Registry --> GWS["tools/google/ (Calendar, Tasks, Gmail Drafts, Contacts, Drive, Sheets)"]
```

---

## Key Capabilities

- **Multimodal Natural Agent (`core/agent.py`, `core/prompts.py`):**
  - Native Gemini Interactions API (`client.aio.interactions.create`) with manual async tool-calling loop (`max_tool_hops=6`).
  - Processes **text, voice/audio messages (`ogg`/`mp3`), photos (`jpg`/`png`), and PDFs** natively with strict pre-download memory caps (`10 MB` photo, `15 MB` audio/PDF) and immediate turn-scoped cleanup.
  - **Automatic Model Failover & Fast Retries:** Fails over within seconds on HTTP `429`/`503`/timeout across `GEMINI_FALLBACK_MODELS` (`gemini-3.8-flash`, `gemini-3.5-flash-lite`).
  - **Live Model Switching:** Switch persistent model via `/model` inline keyboard or override a single turn with `@neon <msg>`, `@carbon <msg>`, `@argon <msg>`, or `@hydrogen <msg>`.
  - **Token & Prefix-Cache Optimization:** 100% static startup system instruction (maximizing Gemini Implicit Prefix Caching), `<turn_context>` metadata injection, sliding short-term window + `previous_interaction_id` chaining, `3,800`-char tool payload caps, and per-day token threshold warnings (`usage_logs`).
- **Obsidian Vault via GitHub REST API (`tools/obsidian.py`):**
  - Create formatted Markdown notes with YAML frontmatter and optional turn-staged photo/PDF attachments (`![[attachment]]`).
  - Search vault tree & code contents, read notes, append to existing notes, and manage `Quick_Tasks.md` (`list`, `add`, `complete`, or instant `/t <task>`).
  - SSRF-protected webpage preview (`fetch_webpage_preview` with private-IP/IMDS blocking, fail-closed DNS checks, redirect validation, and a `1 MiB` streaming download cap).
- **Google Workspace Suite (`tools/google/` — Optional):**
  - **Calendar:** List, create, update, and delete events (Tier 2 confirmation on delete).
  - **Tasks:** List, add, and complete personal tasks.
  - **Gmail & Contacts:** Search People API contacts, search/read emails, and create Gmail **Drafts only** (never auto-sends).
  - **Drive & Sheets:** Search Drive, read Google Docs/Sheets/Slides/PDFs (`pypdf`, `5 MB` cap), read A1 sheet ranges, and append rows.
  - **Graceful Degradation:** Runs cleanly even without Google OAuth configured (`data/token.json` optional).
- **Persistent Memory, Reminders & 0-Token Daily Digest (`tools/reminders.py`, `tools/memory.py`):**
  - Long-term `user_facts` (`remember_fact`, `forget_fact`) preserved across `/reset`.
  - One-shot and recurring (`daily`, `weekly`) reminders persisted in SQLite WAL with automatic overdue catch-up after server reboots.
  - **0-Token Morning Daily Digest (`/digest` & scheduled `DAILY_DIGEST_TIME`):** Deterministic briefing combining today's reminders, Obsidian Quick Tasks, Google Calendar events, Google Tasks, unread Gmail summary, and VM health alerts without spending LLM tokens.
- **Linux VM Health & `systemd` Monitor (`tools/vm_monitor.py`):**
  - Reads RAM, swap, load average, uptime, and disk metrics directly from `/proc` and `shutil.disk_usage` (no `psutil` bloat).
  - Read-only `systemctl show` inspection and confirmed graceful self-restart (no `sudo` required when paired with `Restart=always`).
- **Bilingual Bot UI (`core/i18n.py`):** Set `BOT_LANGUAGE=en` (default) or `BOT_LANGUAGE=ro` in `.env`.

---

## Telegram Commands & Safety Model

### Commands

| Command | Action |
| :--- | :--- |
| `/start` | Welcome message and capability overview |
| `/help` | Categorized natural-language prompt examples |
| `/status` | Active model, fallback chain, vault repo, Google status, today/month tokens, RAM/Swap/Disk |
| `/model` | Interactive inline keyboard to switch persistent model (`/model neon`, `/model default`) |
| `/digest` | Trigger the 0-token Daily Digest immediately |
| `/t <task>` | Quickly append `- [ ] <task>` to `Quick_Tasks.md` without an LLM call |
| `/reset` | Clear short-term conversation window (keeps long-term facts, reminders, and model choice) |

### 3-Tier Tool Risk Classification

| Tier | Policy | Tools |
| :--- | :--- | :--- |
| **Tier 0 (Read-Only)** | Auto-executed | `read_obsidian_note`, `search_obsidian_vault`, `fetch_webpage_preview`, `list_reminders`, `get_vm_health`, `check_service_status`, `list_calendar_events`, `list_google_tasks`, `search_gmail`, `read_gmail_message`, `search_contacts`, `search_drive_files`, `read_drive_file`, `read_sheet_range` |
| **Tier 1 (Safe Write)** | Auto-executed | `save_obsidian_note`, `append_to_obsidian_note`, `manage_quick_tasks`, `create_reminder`, `cancel_reminder`, `create_calendar_event`, `update_calendar_event`, `add_google_task`, `complete_google_task`, `create_gmail_draft`, `append_sheet_row`, `remember_fact`, `forget_fact` |
| **Tier 2 (High Impact)** | Pauses for Telegram `InlineKeyboard` confirmation (single-use SQLite token, 5-min TTL) | `delete_obsidian_note`, `delete_calendar_event`, `restart_service` |

---

## Complete Setup Tutorial (From Scratch to 24/7 Server)

### Prerequisites

- **Python 3.12+** and **Git**
- A **Telegram** account
- A **Google AI Studio** API key (Gemini)
- A **GitHub** repository holding your Obsidian vault (private recommended)
- *(Optional)* A **Google Cloud** project for Google Workspace tools
- *(Optional, for 24/7 hosting)* A separate **Linux VM / VPS** (Ubuntu 22.04/24.04 or Debian, works great on 1 vCPU / 1 GB RAM)

---

### Step 1 — Create Your Telegram Bot & Get Your User ID

1. **Create the bot (`TELEGRAM_BOT_TOKEN`):**
   - Open Telegram and message **`@BotFather`**.
   - Send `/newbot`, choose a display name (e.g. `My Personal Assistant`) and a username ending in `bot` (e.g. `my_personal_ai_bot`).
   - Copy the HTTP API token (format: `123456789:ABCdef...`). Keep it secret.
   - *(Optional)* Send `/setprivacy` → select your bot → `Enable` if you never plan to add it to groups.
2. **Get your numeric user ID (`ALLOWED_USER_ID`):**
   - Message **`@userinfobot`** (or `@RawDataBot`) on Telegram.
   - Copy the numeric `Id` (e.g. `987654321`). Only messages and button clicks from this exact ID are accepted; all other users are silently ignored.

---

### Step 2 — Get a Gemini API Key

1. Open [Google AI Studio](https://aistudio.google.com/apikey) and sign in with your Google account.
2. Click **Create API key** and copy the generated key (`GEMINI_API_KEY`).
3. Default models configured in `.env.example`:
   - `GEMINI_MODEL=gemini-4-hydrogen` (fast, balanced primary model)
   - `GEMINI_FALLBACK_MODELS=gemini-3.8-flash,gemini-3.5-flash-lite` (automatic failover on rate limits or transient `503` errors)

---

### Step 3 — Set Up Your Obsidian GitHub Vault & Token

Because the bot updates your Obsidian vault via GitHub's REST API, your vault needs to live in a GitHub repository (if you sync Obsidian locally with the *Obsidian Git* community plugin, you already have this!).

1. Note your repository slug in `owner/repo` format (`GITHUB_REPO`, e.g. `yourname/obsidian-vault`) and branch (`GITHUB_BRANCH`, usually `main`).
2. Create a **Fine-Grained Personal Access Token (`GITHUB_TOKEN`):**
   - Go to **GitHub → Settings → Developer settings → Personal access tokens → Fine-grained tokens → Generate new token**.
   - Under **Repository access**, select **Only select repositories** → pick your Obsidian vault repo.
   - Under **Repository permissions**, set **Contents** to **Read and write** (leave everything else as *No access*).
   - Generate and copy the token.

---

### Step 4 — Clone, Install & Run the Interactive Setup Wizard

Run the following locally on **Windows (PowerShell)** or **macOS/Linux**:

#### Windows (PowerShell)
```powershell
git clone https://github.com/ADCezar/Telegram-AI-Assistant.git
cd Telegram-AI-Assistant
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

#### macOS / Linux
```bash
git clone https://github.com/ADCezar/Telegram-AI-Assistant.git
cd Telegram-AI-Assistant
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Now launch the interactive configuration wizard (`scripts/setup_wizard.py`):

```bash
python scripts/setup_wizard.py
```

The wizard will guide you through:
- Masked input for `TELEGRAM_BOT_TOKEN`, `GEMINI_API_KEY`, and `GITHUB_TOKEN`
- Optional **live API checks** (`getMe` on Telegram to confirm your `@bot_username`, and GitHub repo permission check)
- `ALLOWED_USER_ID`, vault folders (`OBSIDIAN_FOLDERS`), `BOT_LANGUAGE` (`en` or `ro`), IANA `TIMEZONE` (e.g. `UTC`, `Europe/Bucharest`, `America/New_York`), and `DAILY_DIGEST_TIME`
- Safe `.env` creation (automatically backing up any previous `.env` to `.env.bak` with `chmod 600` on POSIX)
- Optional generation of a local, gitignored `deploy/<service-name>.service` unit file for your Linux server

*(Prefer manual configuration? Copy `.env.example` to `.env` and edit it directly.)*

Test the bot locally right away:

```bash
python main.py
```

Open Telegram, message your bot `/start`, and try asking a question or saving a note to Obsidian.

---

### Step 5 — *(Optional)* Enable Google Workspace (Calendar, Tasks, Gmail, Contacts, Drive, Sheets)

If you skip this step, everything else (Gemini, Obsidian, Reminders, VM Monitor, Long-Term Memory) still works normally.

1. **Create a Google Cloud Project:**
   - Go to [Google Cloud Console](https://console.cloud.google.com/) and create a new project (e.g. `Telegram-AI-Assistant`).
2. **Enable the 6 Google APIs** under **APIs & Services → Library**:
   - **Google Calendar API**
   - **Google Tasks API**
   - **Gmail API**
   - **People API** *(for Contacts)*
   - **Google Drive API**
   - **Google Sheets API**
3. **Configure OAuth Consent Screen:**
   - Go to **Google Auth Platform / OAuth consent screen**.
   - Choose **External** (for personal `@gmail.com` accounts).
   - Add the required app name & support email.
   - Under **Audience / Test users**, add **your own Gmail address** (while the app is in *Testing* mode, only listed test users can authorize).
4. **Create OAuth Desktop Credentials:**
   - Go to **Clients → Create Client → Desktop app**.
   - Download the JSON file and save it locally as **`data/credentials.json`** (this folder is gitignored).
5. **Run the one-time OAuth flow locally** (opens your browser to grant permissions and stores `refresh_token` in `data/token.json`):
   ```bash
   python scripts/auth_google.py
   ```
   > **Note on Google Testing mode:** In *Testing* mode, OAuth refresh tokens may expire every 7 days unless you publish the app or re-run `scripts/auth_google.py`. For a single personal user, re-running takes ~15 seconds, or you can keep the app in Testing and refresh as needed.
6. If you run the bot on a separate Linux server, copy `data/token.json` via `scp` (do **not** commit it to Git):
   ```bash
   scp data/token.json <vm-user>@<vm-host>:/home/<vm-user>/telegram-ai-assistant/data/token.json
   ssh <vm-user>@<vm-host> "chmod 600 /home/<vm-user>/telegram-ai-assistant/data/token.json"
   ```

---

### Step 6 — Deploy 24/7 on a Separate Linux VM / VPS (`systemd`)

The assistant is designed to stay under `~60–120 MiB` RAM at idle. Follow these steps on an Ubuntu/Debian server:

#### 1. *(Optional, for 1 GB RAM VMs)* Add 1 GB Swap
```bash
# After cloning the repo onto the VM:
sudo bash deploy/setup_swap.sh
```
This idempotently creates `/swapfile` (`1G`), sets `vm.swappiness=10`, and persists it in `/etc/fstab`.

#### 2. Set up a Read-Only SSH Deploy Key (if your fork/clone is private)
On the VM:
```bash
ssh-keygen -t ed25519 -C "vm-deploy" -f ~/.ssh/id_ed25519_deploy -N ""
cat ~/.ssh/id_ed25519_deploy.pub
```
Add that public key under **GitHub Repo → Settings → Deploy keys** (leave *Allow write access* unchecked).

#### 3. Clone & Install on the VM
```bash
sudo apt-get update && sudo apt-get install -y python3 python3-venv git
git clone https://github.com/ADCezar/Telegram-AI-Assistant.git ~/telegram-ai-assistant
cd ~/telegram-ai-assistant
python3 -m venv .venv
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -r requirements.txt
```

#### 4. Configure `.env` & Secrets Permissions
Copy your local `.env` (and optionally `data/token.json`) to the VM, then lock permissions:
```bash
mkdir -p ~/telegram-ai-assistant/data
chmod 700 ~/telegram-ai-assistant/data
chmod 600 ~/telegram-ai-assistant/.env
# If using Google Workspace:
chmod 600 ~/telegram-ai-assistant/data/token.json
```

#### 5. Install & Start the `systemd` Service
Use the unit generated by `scripts/setup_wizard.py` or copy `deploy/telegram-assistant.service.example` and replace `<linux-user>` with your actual Linux username (`whoami`):

```bash
sudo cp deploy/telegram-assistant.service.example /etc/systemd/system/telegram-assistant.service
sudo nano /etc/systemd/system/telegram-assistant.service  # replace <linux-user> and paths
sudo systemctl daemon-reload
sudo systemctl enable --now telegram-assistant.service
```

Verify it is running cleanly:
```bash
sudo systemctl status telegram-assistant.service
journalctl -u telegram-assistant.service -f
```

#### 6. Future Updates on the VM
```bash
cd ~/telegram-ai-assistant
bash deploy/deploy.sh
```
`deploy/deploy.sh` pulls `main` (`git pull --ff-only`), re-applies `chmod 600`/`700` permissions, updates `requirements.txt`, and restarts your configured `systemd` unit.

---

## Complete `.env` Reference

| Variable | Required | Default | Description |
| :--- | :---: | :--- | :--- |
| `TELEGRAM_BOT_TOKEN` | Yes | — | Bot token from `@BotFather` |
| `ALLOWED_USER_ID` | Yes | — | Your numeric Telegram user ID (`@userinfobot`) |
| `GEMINI_API_KEY` | Yes | — | Google AI Studio API key |
| `GEMINI_MODEL` | No | `gemini-4-hydrogen` | Primary Gemini model ID |
| `GEMINI_FALLBACK_MODELS` | No | `gemini-3.8-flash,gemini-3.5-flash-lite` | Comma-separated failover models |
| `GEMINI_TIMEOUT_SECONDS` | No | `45` | Per-call request timeout in seconds |
| `GEMINI_RETRY_ATTEMPTS` | No | `2` | SDK retry attempts (`1..3`) before model failover |
| `GITHUB_TOKEN` | Yes | — | GitHub Fine-Grained PAT (`Contents: Read & Write`) |
| `GITHUB_REPO` | Yes | — | Obsidian vault repo (`owner/repo`) |
| `GITHUB_BRANCH` | No | `main` | Target vault branch |
| `OBSIDIAN_FOLDERS` | No | `00_Inbox,01_Projects,02_Notes,03_Resources` | Comma-separated allowed vault folders (first is default) |
| `OBSIDIAN_QUICK_TASKS_PATH` | No | `00_Inbox/Quick_Tasks.md` | Relative path to Quick Tasks Markdown checklist |
| `BOT_LANGUAGE` | No | `en` | Bot UI & prompt language (`en` or `ro`) |
| `ASSISTANT_OWNER_NAME` | No | `""` | Optional display name injected into system prompt |
| `TIMEZONE` | No | `UTC` | IANA timezone (e.g. `Europe/Bucharest`, `America/New_York`) |
| `DAILY_DIGEST_TIME` | No | `08:00` | 24h `HH:MM` schedule for Morning Daily Digest |
| `SESSION_TTL_MINUTES` | No | `60` | Inactivity reset window for short-term memory |
| `MAX_MEMORY_MESSAGES` | No | `8` | Max recent messages retained in sliding SQLite window |
| `DAILY_TOKEN_WARNING_THRESHOLD` | No | `250000` | Once-per-day Telegram warning threshold for total tokens |
| `DB_PATH` | No | `data/assistant.db` | Local SQLite WAL database path |
| `GOOGLE_CREDENTIALS_PATH` | No | `data/credentials.json` | Google OAuth Desktop client JSON path |
| `GOOGLE_TOKEN_PATH` | No | `data/token.json` | Google OAuth generated token JSON path |
| `ALLOWED_RESTART_SERVICES` | No | `telegram-assistant.service` | Comma-separated services allowed for Tier 2 self-restart |
| `BLOCKED_SERVICES` | No | `""` | Comma-separated service names/substrings protected from VM monitor |

---

## Testing & Verification

Install dev dependencies and run the full unit test suite and linter (all external Telegram, Gemini, GitHub, and Google Workspace calls are mocked):

```powershell
pip install -e ".[dev]"
pytest -v
ruff check .
```

---

## Troubleshooting

- **Bot does not reply on Telegram:** Verify `ALLOWED_USER_ID` matches your numeric Telegram ID (`@userinfobot`), and check logs via `journalctl -u telegram-assistant.service -n 50`.
- **Obsidian returns `403` / `404`:** Confirm `GITHUB_REPO` is `owner/repo`, `GITHUB_BRANCH` matches your default branch, and your Fine-Grained PAT has **Contents: Read and write** on that repository.
- **Google Workspace says `auth_required`:** Re-run `python scripts/auth_google.py` locally and copy `data/token.json` to the server with `chmod 600`. Verify all 6 Google APIs are enabled and your Google account is listed under OAuth Test Users.
- **`systemd` service fails with `217/USER`:** Ensure `User=` and `Group=` in `/etc/systemd/system/telegram-assistant.service` match an existing Linux user (`whoami`), not a placeholder.

---

## License

MIT — see [LICENSE](LICENSE).
