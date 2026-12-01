# DevSetup AI

An autonomous, human-in-the-loop developer environment setup agent built with **LangGraph**, **Groq**, **FastAPI**, **SQLite**, and **Streamlit**.

## Supported Environments (MVP — Windows 10/11)

- **Python**: Detects Python & `pip`, installs Python 3.12 via Winget if missing, configures User `PATH`, installs VS Code Python extension (`ms-python.python`), creates project folder + `.venv` + `requirements.txt`, installs packages, and verifies a sample Python program.
- **Java**: Detects `java` & `javac`, installs Eclipse Temurin JDK 21 via Winget if missing, configures `JAVA_HOME` and User `PATH`, installs VS Code Java Extension Pack (`vscjava.vscode-java-pack`), and compiles/runs `Main.java`.
- **C++**: Detects GCC (`g++`), Clang (`clang++`), and MSVC (`cl.exe` / `vswhere`), installs the selected toolchain via Winget if missing, configures `PATH`, installs VS Code C/C++ extension (`ms-vscode.cpptools`), and compiles/runs `main.cpp`.
- **Visual Studio Code**: Detects VS Code & CLI (`code`), installs VS Code via Winget if missing, installs requested extensions, and generates `.vscode/settings.json`.

---

## Architecture & Security Model

1. **10-Node LangGraph Workflow** (`backend/app/agent/graph.py`):
   `Requirement Analyzer` → `System Scanner` → `Dependency Analyzer` → `Installation Planner` → `Human Approval (interrupt)` → `Software Installer` → `Environment Configurator` → `Verification Agent` → `Error Handler (retry/troubleshoot)` → `Final Report Generator`.
2. **Strict Human Approval**: Nothing is installed without explicit approval against the stored `plan_id`, expiration TTL (`PLAN_TTL_MINUTES`), and SHA-256 `plan_checksum`.
3. **Allowlisted Catalog Only**: The LLM never executes or generates shell commands. All packages and commands are strictly defined in `config/software_catalog.yaml` and executed with `subprocess.run(..., shell=False)`.
4. **No Secret Exposure**: `GROQ_API_KEY` is loaded from `.env` via Pydantic `SecretStr` and is never stored in SQLite or returned in API responses.

---

## Project Structure

```text
dev-setup-agent/
├── backend/
│   ├── app/
│   │   ├── main.py                  # FastAPI entrypoint
│   │   ├── api/routes/setup.py      # REST API endpoints
│   │   ├── agent/
│   │   │   ├── state.py             # LangGraph DevSetupState
│   │   │   ├── planner.py           # Groq LLM analyzer + plan builder
│   │   │   ├── nodes.py             # 10 LangGraph nodes
│   │   │   └── graph.py             # StateGraph + conditional edges + MemorySaver
│   │   ├── core/
│   │   │   ├── config.py            # Pydantic Settings + OS detection
│   │   │   ├── catalog.py           # Allowlisted YAML catalog validator
│   │   │   ├── command_runner.py    # Safe subprocess + Windows Registry PATH/env
│   │   │   └── detection.py         # Read-only system software scanner
│   │   ├── database/
│   │   │   ├── db.py                # SQLite schema & WAL connections
│   │   │   └── repository.py        # Audit & state persistence
│   │   ├── models/schemas.py        # Pydantic API & domain models
│   │   └── services/
│   │       ├── installer.py         # Checksum-verified Winget/extension installer
│   │       ├── configurator.py      # Non-destructive workspace/venv/PATH setup
│   │       ├── verifier.py          # Compile & run verification checks
│   │       └── orchestrator.py      # Async job runner & graph coordinator
│   └── requirements.txt
├── frontend/
│   └── streamlit_app.py             # 9-page Streamlit dashboard
├── config/
│   └── software_catalog.yaml        # Allowlisted software & extension catalog
├── tests/                           # Pytest unit & integration test suite
├── start_backend.ps1                # Launch FastAPI server
├── start_frontend.ps1               # Launch Streamlit dashboard
├── start_all.ps1                    # Launch both in separate windows
├── .env.example
└── README.md
```

---

## Quick Start & Deployment (Windows 10/11)

### 1. Setup Environment
```powershell
cd C:\Users\dell\.gemini\antigravity\scratch\dev-setup-agent
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r backend\requirements.txt
Copy-Item .env.example .env
```
Edit `.env` to set `GROQ_API_KEY` and `GROQ_MODEL=openai/gpt-oss-120b`.

### 2. Run Automated Tests
```powershell
.\.venv\Scripts\python.exe -m pytest tests\ -v
```

### 3. Launch Backend + Frontend
Run both with one script:
```powershell
.\start_all.ps1
```
Or start them individually in two terminals:
```powershell
# Terminal 1 (Backend API + Swagger Docs at http://127.0.0.1:8000/docs)
.\start_backend.ps1

# Terminal 2 (Streamlit UI at http://127.0.0.1:8501)
.\start_frontend.ps1
```

### 4. Deploy to Streamlit Community Cloud (`share.streamlit.io`)
`frontend/streamlit_app.py` automatically runs in **Embedded Standalone Mode** when no external FastAPI server is reachable, so it deploys cleanly as a single Streamlit Cloud app:

1. Push this repository to GitHub (`.env` and `.streamlit/secrets.toml` are git-ignored).
2. Open **https://share.streamlit.io** → **New app**.
3. Select your repository, branch (`main`), and set **Main file path** to:
   `frontend/streamlit_app.py`
4. Open **Advanced settings → Secrets** and add (see `.streamlit/secrets.toml.example`):
   ```toml
   GROQ_API_KEY = "your_groq_api_key_here"
   GROQ_MODEL = "openai/gpt-oss-120b"
   ```
5. Click **Deploy**.

> **Note:** On Streamlit Community Cloud, the app runs on a remote Linux container, so system scans and installations inspect that container rather than your local Windows PC. For full Windows Winget installation on your own machine, run locally with `.\start_all.ps1`.

---

## REST API Endpoints

| Method | Endpoint | Purpose |
| :--- | :--- | :--- |
| `GET` | `/health` | Backend, database, catalog, and LLM readiness |
| `GET` | `/setup/catalog` | List allowlisted packages and extensions |
| `GET` | `/setup/scan` | Scan system for installed/missing tools |
| `POST` | `/setup/analyze` | Analyze natural-language request via Groq |
| `POST` | `/setup/plan` | Generate an immutable, expiring setup plan |
| `GET` | `/setup/plan/{plan_id}` | Fetch stored plan details |
| `POST` | `/setup/approve/{plan_id}` | Approve exact plan and start execution job |
| `POST` | `/setup/reject/{plan_id}` | Reject plan without making changes |
| `GET` | `/setup/status/{job_id}` | Poll live job progress, logs, and verification |
| `GET` | `/setup/history` | View plan, software, and error audit history |
| `POST` | `/setup/verify/{plan_id}` | Re-run workspace verification checks |
