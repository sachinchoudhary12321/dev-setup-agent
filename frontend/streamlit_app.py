"""DevSetup AI - Streamlit Developer Dashboard (9-Page Frontend)."""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path
from typing import Any

import httpx
import streamlit as st

PROJECT_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = PROJECT_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))


def _sync_streamlit_secrets_to_env() -> None:
    """Populate environment variables from Streamlit Cloud `st.secrets` if configured."""
    try:
        secrets = st.secrets
    except Exception:
        return
    for key in ("GROQ_API_KEY", "GROQ_MODEL", "APP_ENV", "PLAN_TTL_MINUTES", "BACKEND_URL"):
        try:
            val = secrets.get(key)
        except Exception:
            val = None
        if val and not os.environ.get(key):
            os.environ[key] = str(val)


_sync_streamlit_secrets_to_env()

DEFAULT_BACKEND_URL = os.getenv("BACKEND_URL", "http://127.0.0.1:8000")

PAGES = [
    "Home Dashboard",
    "AI Chat Assistant",
    "Environment Scanner",
    "Installation Planner",
    "Approval Screen",
    "Installation Progress",
    "Development Environment Manager",
    "Installation History",
    "Settings",
]

st.set_page_config(
    page_title="DevSetup AI",
    page_icon="🛠️",
    layout="wide",
    initial_sidebar_state="expanded",
)

CUSTOM_CSS = """
<style>
    .dev-header {
        background: linear-gradient(135deg, #0f172a 0%, #1e293b 60%, #0f766e 100%);
        padding: 1.4rem 1.8rem;
        border-radius: 14px;
        border: 1px solid rgba(148, 163, 184, 0.25);
        margin-bottom: 1.25rem;
        color: #f8fafc;
    }
    .dev-header h1 {
        margin: 0;
        font-size: 1.85rem;
        font-weight: 700;
        color: #f8fafc;
    }
    .dev-header p {
        margin: 0.35rem 0 0 0;
        color: #cbd5e1;
        font-size: 0.96rem;
    }
    .dev-card {
        background: rgba(15, 23, 42, 0.04);
        border: 1px solid rgba(148, 163, 184, 0.35);
        border-radius: 12px;
        padding: 1rem 1.15rem;
        margin-bottom: 0.85rem;
    }
    .badge {
        display: inline-block;
        padding: 0.2rem 0.65rem;
        border-radius: 999px;
        font-size: 0.78rem;
        font-weight: 600;
        letter-spacing: 0.02em;
    }
    .badge-installed {
        background: rgba(16, 185, 129, 0.16);
        color: #059669;
        border: 1px solid rgba(16, 185, 129, 0.4);
    }
    .badge-missing {
        background: rgba(245, 158, 11, 0.16);
        color: #d97706;
        border: 1px solid rgba(245, 158, 11, 0.45);
    }
    .badge-danger {
        background: rgba(239, 68, 68, 0.16);
        color: #dc2626;
        border: 1px solid rgba(239, 68, 68, 0.45);
    }
    .badge-info {
        background: rgba(59, 130, 246, 0.16);
        color: #2563eb;
        border: 1px solid rgba(59, 130, 246, 0.45);
    }
</style>
"""
st.markdown(CUSTOM_CSS, unsafe_allow_html=True)


def _init_state() -> None:
    defaults: dict[str, Any] = {
        "backend_url": DEFAULT_BACKEND_URL,
        "current_page": "Home Dashboard",
        "latest_scan": None,
        "latest_analysis": None,
        "active_plan": None,
        "active_job_id": None,
        "chat_messages": [
            {
                "role": "assistant",
                "content": (
                    "Hi! I am **DevSetup AI**. Tell me what you want to build "
                    "(for example: *'I want to start Python development using VS Code'* or "
                    "*'Set up Java and C++ with GCC'*), and I will inspect your system, "
                    "prepare a safe installation plan, and ask for your approval before installing anything."
                ),
            }
        ],
    }
    for key, val in defaults.items():
        if key not in st.session_state:
            st.session_state[key] = val


_init_state()


def _navigate(page_name: str) -> None:
    st.session_state["current_page"] = page_name
    st.rerun()


@st.cache_resource
def _get_embedded_client():
    from app.services.embedded_client import EmbeddedBackendClient

    return EmbeddedBackendClient()


def _is_http_backend_reachable(base_url: str) -> bool:
    try:
        with httpx.Client(timeout=1.5) as client:
            resp = client.get(f"{base_url.rstrip('/')}/health")
        return resp.status_code == 200
    except Exception:
        return False


def _api_request(method: str, path: str, json_body: dict[str, Any] | None = None) -> tuple[bool, Any]:
    base_url = st.session_state["backend_url"].rstrip("/")
    if _is_http_backend_reachable(base_url):
        st.session_state["runtime_mode"] = "HTTP Backend"
        url = f"{base_url}{path}"
        try:
            with httpx.Client(timeout=30.0) as client:
                resp = client.request(method, url, json=json_body)
            if resp.status_code >= 400:
                try:
                    detail = resp.json().get("detail") or resp.text
                except Exception:
                    detail = resp.text
                return False, f"HTTP {resp.status_code}: {detail}"
            return True, resp.json()
        except Exception as exc:
            return False, str(exc)

    st.session_state["runtime_mode"] = "Embedded (Streamlit Standalone)"
    return _get_embedded_client().request(method, path, json_body)


def _badge(label: str, variant: str = "info") -> str:
    return f'<span class="badge badge-{variant}">{label}</span>'


def _render_banner(title: str, subtitle: str) -> None:
    st.markdown(
        f"""
        <div class="dev-header">
            <h1>🛠️ {title}</h1>
            <p>{subtitle}</p>
        </div>
        """,
        unsafe_allow_html=True,
    )


# ---------------------------------------------------------------------------
# Sidebar Navigation & Live Health Indicator
# ---------------------------------------------------------------------------
with st.sidebar:
    st.markdown("## 🛠️ DevSetup AI")
    st.caption("Autonomous Environment Setup Agent")

    ok_health, health_data = _api_request("GET", "/health")
    runtime_mode = st.session_state.get("runtime_mode", "Embedded")
    if ok_health:
        st.success(f"Online · {health_data.get('target_os', '').upper()} ({runtime_mode})")
        llm_status = "Configured" if health_data.get("groq_api_key_configured") else "Fallback Mode"
        st.caption(f"Model: `{health_data.get('groq_model')}` ({llm_status})")
    else:
        st.error("Backend Unavailable")
        st.caption("Check Settings or backend logs.")

    st.divider()
    selected = st.radio(
        "Navigation",
        PAGES,
        index=PAGES.index(st.session_state["current_page"]),
    )
    if selected != st.session_state["current_page"]:
        st.session_state["current_page"] = selected
        st.rerun()

    st.divider()
    if st.session_state["active_plan"]:
        plan = st.session_state["active_plan"]
        st.info(f"Active Plan: `{plan['plan_id']}`\nStatus: **{plan['status']}**")
    if st.session_state["active_job_id"]:
        st.caption(f"Last Job: `{st.session_state['active_job_id']}`")


# ---------------------------------------------------------------------------
# Page 1: Home Dashboard
# ---------------------------------------------------------------------------
def page_home() -> None:
    _render_banner(
        "DevSetup AI — Developer Environment Agent",
        "Inspect your PC, generate an allowlisted setup plan, approve safely, and verify working code.",
    )

    col1, col2, col3, col4 = st.columns(4)
    scan = st.session_state.get("latest_scan")
    with col1:
        st.metric("Backend Status", "Online" if ok_health else "Offline")
    with col2:
        st.metric("Installed Tools", scan["installed_count"] if scan else "—")
    with col3:
        st.metric("Missing Tools", scan["missing_count"] if scan else "—")
    with col4:
        st.metric("Free Disk (GB)", scan["disk_free_gb"] if scan else "—")

    st.subheader("Quick-Start Templates")
    c1, c2, c3, c4 = st.columns(4)
    templates = [
        ("🐍 Python + VS Code", "I want to start Python development using VS Code.", c1),
        ("☕ Java + VS Code", "Set up Java JDK development with VS Code.", c2),
        ("⚙️ C++ (GCC) + VS Code", "Set up C++ development with GCC and VS Code.", c3),
        ("🧩 Full Polyglot Stack", "Set up Python, Java, and C++ development using VS Code.", c4),
    ]
    for label, prompt, col in templates:
        with col:
            st.markdown(f'<div class="dev-card"><strong>{label}</strong><br><small>{prompt}</small></div>', unsafe_allow_html=True)
            if st.button(f"Plan: {label.split()[1]}", key=f"qs_{label}", use_container_width=True):
                with st.spinner("Scanning system and generating plan..."):
                    ok, res = _api_request("POST", "/setup/plan", {"user_request": prompt})
                if ok:
                    st.session_state["active_plan"] = res
                    _navigate("Approval Screen")
                else:
                    st.error(res)

    st.subheader("Recommended Workflow")
    st.markdown(
        """
        1. **Scan** your system on **Environment Scanner** (or jump straight to **AI Chat Assistant**).
        2. **Plan** required tools and extensions on **Installation Planner**.
        3. **Approve** the exact plan on **Approval Screen** (nothing runs without your confirmation).
        4. **Watch & Verify** real-time installation and sample program tests on **Installation Progress**.
        """
    )


# ---------------------------------------------------------------------------
# Page 2: AI Chat Assistant
# ---------------------------------------------------------------------------
def page_chat() -> None:
    _render_banner(
        "AI Chat Assistant",
        "Describe your goal in plain English. Groq LLM extracts requirements and prepares a safe plan.",
    )

    for msg in st.session_state["chat_messages"]:
        with st.chat_message(msg["role"]):
            st.markdown(msg["content"])

    user_prompt = st.chat_input("e.g., I want to become a Python developer with FastAPI and VS Code...")
    if user_prompt:
        st.session_state["chat_messages"].append({"role": "user", "content": user_prompt})
        with st.chat_message("user"):
            st.markdown(user_prompt)

        with st.chat_message("assistant"):
            with st.spinner("Analyzing requirements, scanning system, and building plan..."):
                ok_analyze, analysis_res = _api_request(
                    "POST", "/setup/analyze", {"user_request": user_prompt}
                )
                if not ok_analyze:
                    st.error(analysis_res)
                    return

                st.session_state["latest_analysis"] = analysis_res
                ok_plan, plan_res = _api_request(
                    "POST", "/setup/plan", {"user_request": user_prompt}
                )
                if not ok_plan:
                    st.error(plan_res)
                    return

                st.session_state["active_plan"] = plan_res
                analysis = analysis_res["analysis"]
                steps_to_install = [s for s in plan_res["steps"] if s["action"] != "already_installed"]
                reply = (
                    f"**Understood!** ({analysis['analysis_source']})\n\n"
                    f"- **Goal:** {analysis['summary']}\n"
                    f"- **Environments:** `{', '.join(plan_res['environments'])}`\n"
                    f"- **Workspace:** `{plan_res['project_workspace_dir']}`\n"
                    f"- **New Installs Required:** {len(steps_to_install)} "
                    f"(Estimated Disk: {plan_res['total_estimated_disk_mb']} MB)\n"
                    f"- **Plan ID:** `{plan_res['plan_id']}` (Pending Approval)\n\n"
                    "Head to the **Approval Screen** to review exact commands and approve execution."
                )
                st.markdown(reply)
                st.session_state["chat_messages"].append({"role": "assistant", "content": reply})

    if st.session_state.get("active_plan"):
        if st.button("Review & Approve Active Plan →", type="primary"):
            _navigate("Approval Screen")


# ---------------------------------------------------------------------------
# Page 3: Environment Scanner
# ---------------------------------------------------------------------------
def page_scanner() -> None:
    _render_banner(
        "Environment Scanner",
        "Inspect installed runtimes, compilers (GCC / Clang / MSVC), VS Code, extensions, and Winget.",
    )

    if st.button("🔍 Scan My Computer Now", type="primary"):
        with st.spinner("Scanning local development tools..."):
            ok, res = _api_request("GET", "/setup/scan")
        if ok:
            st.session_state["latest_scan"] = res
        else:
            st.error(res)

    scan = st.session_state.get("latest_scan")
    if not scan:
        st.info("Click **Scan My Computer Now** to inspect your environment.")
        return

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("OS / Arch", f"{scan['os_name']} ({scan['architecture']})")
    m2.metric("Installed", scan["installed_count"])
    m3.metric("Missing", scan["missing_count"])
    m4.metric("Free Disk", f"{scan['disk_free_gb']} GB")

    st.caption(
        f"Scan ID: `{scan['scan_id']}` · Winget: `{scan['winget_version'] or 'Not detected'}` · "
        f"JAVA_HOME: `{scan['java_home'] or 'Unset'}` · "
        f"C++ Compilers: `{', '.join(scan['cpp_compilers_detected']) or 'None'}`"
    )

    cols = st.columns(3)
    for idx, item in enumerate(scan["items"]):
        with cols[idx % 3]:
            badge_html = (
                _badge("Installed", "installed")
                if item["installed"]
                else _badge("Missing", "missing")
            )
            ver = item.get("version") or "Not installed"
            exe = item.get("executable_path") or "—"
            st.markdown(
                f"""
                <div class="dev-card">
                    <div style="display:flex;justify-content:space-between;align-items:center;">
                        <strong>{item['name']}</strong>
                        {badge_html}
                    </div>
                    <div style="margin-top:0.5rem;font-size:0.86rem;">
                        <div><b>Category:</b> {item['category']}</div>
                        <div><b>Version:</b> {ver}</div>
                        <div><b>Path:</b> <code>{exe}</code></div>
                    </div>
                </div>
                """,
                unsafe_allow_html=True,
            )


# ---------------------------------------------------------------------------
# Page 4: Installation Planner
# ---------------------------------------------------------------------------
def page_planner() -> None:
    _render_banner(
        "Installation Planner",
        "Choose environments via software cards or natural language to build an allowlisted plan.",
    )

    with st.form("planner_form"):
        st.subheader("1. Select Environments (Software Cards)")
        c1, c2, c3, c4 = st.columns(4)
        use_python = c1.checkbox("🐍 Python", value=True)
        use_java = c2.checkbox("☕ Java (JDK 21)", value=False)
        use_cpp = c3.checkbox("⚙️ C++", value=False)
        use_vscode = c4.checkbox("🧩 VS Code + Extensions", value=True)

        col_a, col_b = st.columns(2)
        cpp_toolchain = col_a.selectbox("Preferred C++ Compiler Toolchain", ["gcc", "clang", "msvc"])
        project_name = col_b.text_input("Project Folder Name (optional)", placeholder="e.g., my-python-app")

        pip_raw = st.text_input(
            "Python Packages for requirements.txt (comma-separated)",
            value="requests, pytest",
        )
        natural_req = st.text_area(
            "Or describe your requirements naturally (optional)",
            placeholder="e.g., I want to build FastAPI microservices in Python using VS Code",
        )
        submitted = st.form_submit_button("📋 Generate Installation Plan", type="primary")

    if submitted:
        envs = []
        if use_python:
            envs.append("python")
        if use_java:
            envs.append("java")
        if use_cpp:
            envs.append("cpp")
        if use_vscode:
            envs.append("vscode")

        pip_packages = [p.strip() for p in pip_raw.split(",") if p.strip()]
        payload: dict[str, Any] = {
            "user_request": natural_req.strip() or None,
            "environments": envs,
            "include_vscode": use_vscode,
            "cpp_toolchain": cpp_toolchain,
            "pip_packages": pip_packages,
            "project_name": project_name.strip() or None,
        }
        with st.spinner("Scanning system and generating plan..."):
            ok, res = _api_request("POST", "/setup/plan", payload)
        if ok:
            st.session_state["active_plan"] = res
            st.success(f"Generated plan `{res['plan_id']}`!")
        else:
            st.error(res)

    plan = st.session_state.get("active_plan")
    if plan:
        st.subheader(f"Generated Plan Preview (`{plan['plan_id']}`)")
        st.write(plan["summary"])
        st.caption(
            f"Workspace: `{plan['project_workspace_dir']}` · "
            f"Estimated Disk: **{plan['total_estimated_disk_mb']} MB** · "
            f"Expires: `{plan['expires_at']}`"
        )
        for step in plan["steps"]:
            status_label = "Already Installed" if step["action"] == "already_installed" else step["action"]
            st.markdown(
                f"- **Step {step['step_number']}:** {step['software_name']} "
                f"(`{step['package_id']}` · {step['source']}) — `{status_label}`"
            )
        if st.button("Proceed to Approval Screen →", type="primary"):
            _navigate("Approval Screen")


# ---------------------------------------------------------------------------
# Page 5: Approval Screen
# ---------------------------------------------------------------------------
def page_approval() -> None:
    _render_banner(
        "Human Approval Gate",
        "Review every proposed software package, disk impact, and config change before execution.",
    )

    plan = st.session_state.get("active_plan")
    if not plan:
        plan_id_input = st.text_input("Load Plan ID", placeholder="plan_...")
        if st.button("Load Plan") and plan_id_input.strip():
            ok, res = _api_request("GET", f"/setup/plan/{plan_id_input.strip()}")
            if ok:
                st.session_state["active_plan"] = res
                st.rerun()
            else:
                st.error(res)
        st.info("No active plan selected. Create one on **AI Chat Assistant** or **Installation Planner**.")
        return

    # Refresh latest status from backend
    ok_refresh, latest = _api_request("GET", f"/setup/plan/{plan['plan_id']}")
    if ok_refresh:
        plan = latest
        st.session_state["active_plan"] = plan

    status_variant = {
        "pending_approval": "missing",
        "approved": "installed",
        "executed": "installed",
        "rejected": "danger",
        "expired": "danger",
        "failed": "danger",
    }.get(plan["status"], "info")

    st.markdown(
        f"### Plan `{plan['plan_id']}` {_badge(plan['status'].upper(), status_variant)}",
        unsafe_allow_html=True,
    )
    st.write(plan["summary"])

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Environments", ", ".join(plan["environments"]))
    c2.metric("Estimated Disk", f"{plan['total_estimated_disk_mb']} MB")
    c3.metric("Admin Required", "Yes" if plan["requires_admin"] else "No")
    c4.metric("Steps", len(plan["steps"]))

    st.caption(f"Checksum: `{plan['plan_checksum'][:16]}...` · Expires at: `{plan['expires_at']}`")

    st.subheader("Proposed Software & Extension Actions")
    for step in plan["steps"]:
        badge_type = "installed" if step["action"] == "already_installed" else "info"
        st.markdown(
            f"""
            <div class="dev-card">
                <div style="display:flex;justify-content:space-between;align-items:center;">
                    <strong>Step {step['step_number']}: {step['software_name']} (v{step['version']})</strong>
                    {_badge(step['action'], badge_type)}
                </div>
                <div style="margin-top:0.4rem;font-size:0.86rem;">
                    <b>Package ID:</b> <code>{step['package_id']}</code> ·
                    <b>Source:</b> {step['source']} ·
                    <b>Disk:</b> {step['estimated_disk_mb']} MB ·
                    <b>Admin:</b> {'Yes' if step['requires_admin'] else 'No'}<br>
                    <b>Predefined Command:</b> <code>{step['command_preview']}</code>
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )

    st.subheader("Configuration Changes")
    for cfg in plan["config_actions"]:
        st.markdown(f"- **{cfg['title']}**: {cfg['description']}")

    st.subheader("Verification & Rollback Guidance")
    for chk in plan["verification_checks"]:
        st.markdown(f"- ✅ {chk}")
    if plan["rollback_guidance"]:
        with st.expander("Rollback Guidance"):
            for rb in plan["rollback_guidance"]:
                st.markdown(f"- {rb}")

    if plan["status"] == "pending_approval":
        st.divider()
        reject_reason = st.text_input("Rejection Reason (optional)", value="User declined installation plan")
        b1, b2 = st.columns(2)
        if b1.button("✅ Approve & Execute Plan", type="primary", use_container_width=True):
            ok, res = _api_request(
                "POST",
                f"/setup/approve/{plan['plan_id']}",
                {
                    "approved_by": "streamlit_user",
                    "expected_checksum": plan["plan_checksum"],
                    "execute_now": True,
                },
            )
            if ok:
                st.session_state["active_plan"] = res["plan"]
                st.session_state["active_job_id"] = res["job_id"]
                _navigate("Installation Progress")
            else:
                st.error(res)

        if b2.button("❌ Reject Plan", use_container_width=True):
            ok, res = _api_request(
                "POST",
                f"/setup/reject/{plan['plan_id']}",
                {"reason": reject_reason},
            )
            if ok:
                st.session_state["active_plan"] = res["plan"]
                st.warning("Plan rejected. No changes were made to your system.")
                st.rerun()
            else:
                st.error(res)
    elif st.session_state.get("active_job_id"):
        if st.button("View Execution Progress →"):
            _navigate("Installation Progress")


# ---------------------------------------------------------------------------
# Page 6: Installation Progress
# ---------------------------------------------------------------------------
def page_progress() -> None:
    _render_banner(
        "Installation Progress & Verification",
        "Monitor real-time execution steps, command logs, verification tests, and final summary.",
    )

    job_id = st.session_state.get("active_job_id")
    manual_job = st.text_input("Job ID", value=job_id or "")
    if manual_job.strip() and manual_job.strip() != job_id:
        job_id = manual_job.strip()
        st.session_state["active_job_id"] = job_id

    if not job_id:
        st.info("No active execution job yet. Approve a plan on the **Approval Screen** to start.")
        return

    ok, job = _api_request("GET", f"/setup/status/{job_id}")
    if not ok:
        st.error(job)
        return

    c1, c2, c3 = st.columns(3)
    c1.metric("Job Status", job["status"].upper())
    c2.metric("Progress", f"{job['progress_percent']}%")
    c3.metric("Current Step", job["current_step"])

    st.progress(min(max(int(job["progress_percent"]), 0), 100))

    if job["status"] in ("queued", "running"):
        col_r1, col_r2 = st.columns([1, 3])
        auto_refresh = col_r1.checkbox("Auto-refresh (2s)", value=True)
        if col_r2.button("🔄 Refresh Now"):
            st.rerun()
    else:
        auto_refresh = False

    st.subheader("Execution Logs")
    if job["logs"]:
        log_lines = [
            f"[{entry['timestamp']}] [{entry['level']}] ({entry['stage']}) {entry['message']}"
            for entry in job["logs"]
        ]
        st.code("\n".join(log_lines), language="text")
    else:
        st.caption("Waiting for log events...")

    if job["verification_results"]:
        st.subheader("Verification Results")
        for vr in job["verification_results"]:
            icon = "✅" if vr["passed"] else "❌"
            with st.expander(f"{icon} [{vr['environment'].upper()}] {vr['check_name']}", expanded=True):
                st.code(vr["command"], language="powershell")
                if vr["output"]:
                    st.text(f"Output: {vr['output']}")
                if vr["error"]:
                    st.error(vr["error"])
                if vr["troubleshooting"]:
                    st.warning(f"Troubleshooting: {vr['troubleshooting']}")

    if job.get("error_summary"):
        st.error(f"Error Summary: {job['error_summary']}")
    if job.get("troubleshooting_tips"):
        st.warning("Troubleshooting Tips:\n" + "\n".join(f"- {t}" for t in job["troubleshooting_tips"]))

    if job.get("final_report"):
        st.subheader("Final Installation Report")
        st.markdown(job["final_report"])

    if auto_refresh and job["status"] in ("queued", "running"):
        time.sleep(2)
        st.rerun()


# ---------------------------------------------------------------------------
# Page 7: Development Environment Manager
# ---------------------------------------------------------------------------
def page_env_manager() -> None:
    _render_banner(
        "Development Environment Manager",
        "Inspect configured project workspaces, installed VS Code extensions, and re-run verification checks.",
    )

    ok_hist, hist = _api_request("GET", "/setup/history?limit=20")
    if not ok_hist:
        st.error(hist)
        return

    items = hist.get("items", [])
    if not items:
        st.info("No environments have been planned or configured yet.")
        return

    for entry in items:
        with st.container():
            col1, col2, col3 = st.columns([3, 1, 1])
            col1.markdown(
                f"**{entry['summary']}**  \n"
                f"Plan: `{entry['plan_id']}` · Envs: `{', '.join(entry['environments'])}` · Status: `{entry['status']}`"
            )
            if col2.button("Inspect Plan", key=f"inspect_{entry['plan_id']}"):
                ok_p, plan_data = _api_request("GET", f"/setup/plan/{entry['plan_id']}")
                if ok_p:
                    st.session_state["active_plan"] = plan_data
                    _navigate("Approval Screen")
            if col3.button("Re-Verify", key=f"verify_{entry['plan_id']}"):
                with st.spinner("Running verification checks..."):
                    ok_v, ver_list = _api_request("POST", f"/setup/verify/{entry['plan_id']}")
                if ok_v:
                    for vr in ver_list:
                        if vr["passed"]:
                            st.success(f"[{vr['environment'].upper()}] {vr['check_name']}: {vr['output']}")
                        else:
                            st.error(f"[{vr['environment'].upper()}] {vr['check_name']}: {vr['error']}")
                else:
                    st.error(ver_list)
            st.divider()


# ---------------------------------------------------------------------------
# Page 8: Installation History
# ---------------------------------------------------------------------------
def page_history() -> None:
    _render_banner(
        "Installation History & Audit Logs",
        "Complete SQLite audit trail of plans, software events, verification outcomes, and error logs.",
    )

    ok, hist = _api_request("GET", "/setup/history?limit=50")
    if not ok:
        st.error(hist)
        return

    tab1, tab2, tab3 = st.tabs(["Plans & Jobs", "Software Events", "Error Logs"])
    with tab1:
        if hist["items"]:
            st.dataframe(hist["items"], use_container_width=True)
        else:
            st.info("No plans recorded yet.")
    with tab2:
        if hist["recent_software_events"]:
            st.dataframe(hist["recent_software_events"], use_container_width=True)
        else:
            st.info("No software installation events recorded yet.")
    with tab3:
        if hist["recent_errors"]:
            st.dataframe(hist["recent_errors"], use_container_width=True)
        else:
            st.success("No errors logged.")


# ---------------------------------------------------------------------------
# Page 9: Settings
# ---------------------------------------------------------------------------
def page_settings() -> None:
    _render_banner(
        "Settings & Allowlisted Catalog",
        "Manage backend connection and inspect the active security allowlist (API keys are never exposed).",
    )

    new_url = st.text_input("FastAPI Backend URL", value=st.session_state["backend_url"])
    if st.button("Save Backend URL"):
        st.session_state["backend_url"] = new_url.strip() or DEFAULT_BACKEND_URL
        st.success("Backend URL updated for this session.")

    if ok_health:
        st.subheader("Active Runtime Configuration (Non-Sensitive)")
        st.json(health_data)

    ok_cat, catalog_items = _api_request("GET", "/setup/catalog")
    if ok_cat:
        st.subheader("Allowlisted Software Catalog (`config/software_catalog.yaml`)")
        st.dataframe(
            [
                {
                    "catalog_id": p["id"],
                    "name": p["name"],
                    "package_id": p["package_id"],
                    "source": p["source"],
                    "disk_mb": p["estimated_disk_mb"],
                    "requires_admin": p["requires_admin"],
                }
                for p in catalog_items
            ],
            use_container_width=True,
        )


PAGE_DISPATCH = {
    "Home Dashboard": page_home,
    "AI Chat Assistant": page_chat,
    "Environment Scanner": page_scanner,
    "Installation Planner": page_planner,
    "Approval Screen": page_approval,
    "Installation Progress": page_progress,
    "Development Environment Manager": page_env_manager,
    "Installation History": page_history,
    "Settings": page_settings,
}

PAGE_DISPATCH[st.session_state["current_page"]]()
