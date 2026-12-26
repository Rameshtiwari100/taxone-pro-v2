import io
import json
import os
import re
import urllib.request
from datetime import datetime
from pathlib import Path

import pandas as pd
import streamlit as st

from ai_runner import AI_PROVIDERS, call_openai_compatible_chat, call_universal_assistant
from file_loader import export_all_files_to_excel_zero_ai, load_bytes_file, safe_name, style_workbook
from reco_engine import is_reco_intent, is_summary_intent, run_reconciliation, run_single_file_python_summary

st.set_page_config(
    page_title="TaxOne Pro v2 — Zero-AI Accounting & Auto Python Runner",
    page_icon="📊",
    layout="wide",
)

SUBFOLDERS = ["01_Books", "02_GSTR_2B", "03_Bank", "04_Challans", "05_Output"]
SUPPORTED_EXTS = {".pdf", ".xlsx", ".xls", ".csv", ".json", ".png", ".jpg", ".jpeg", ".webp"}


def ensure_firm_folders(vault_root: Path, firm_name: str) -> Path:
    firm_dir = vault_root / "Firms" / safe_name(firm_name)
    for sf in SUBFOLDERS:
        (firm_dir / sf).mkdir(parents=True, exist_ok=True)
    rules_path = firm_dir / "rules.json"
    if not rules_path.exists():
        default_rules = {
            "firm_name": firm_name,
            "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "cutoff_date": "",
            "notes": "",
            "party_aliases": {},
        }
        rules_path.write_text(json.dumps(default_rules, indent=2, ensure_ascii=False), encoding="utf-8")
    return firm_dir


def load_firm_rules(firm_dir: Path) -> dict:
    rules_path = firm_dir / "rules.json"
    if rules_path.exists():
        try:
            return json.loads(rules_path.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"firm_name": firm_dir.name, "cutoff_date": "", "notes": "", "party_aliases": {}}


def save_firm_rules(firm_dir: Path, rules: dict) -> None:
    rules["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    (firm_dir / "rules.json").write_text(json.dumps(rules, indent=2, ensure_ascii=False), encoding="utf-8")


# ---------------------------------------------------------------------------
# Sidebar: Vault, Firm & Universal AI Selector
# ---------------------------------------------------------------------------
st.sidebar.header("1) Vault Folder & Firm")
vault_root = Path(
    st.sidebar.text_input("Vault Root Folder Path", value=os.getenv("TAXONE_VAULT_PATH", str(Path.cwd() / "TaxOne_Pro_v4_Vault")))
).expanduser()

default_firms = ["Saurabh Traders", "Milan Saree Apparels", "Shiv Shakti Service Station", "Sarvodaya Enterprises", "Custom / New Firm..."]
existing_firms_dir = vault_root / "Firms"
if existing_firms_dir.exists():
    for d in sorted(existing_firms_dir.iterdir()):
        if d.is_dir() and d.name not in [safe_name(f) for f in default_firms]:
            default_firms.insert(-1, d.name)

selected_firm = st.sidebar.selectbox("Active Firm", default_firms)
if selected_firm == "Custom / New Firm...":
    selected_firm = st.sidebar.text_input("Enter New Firm Name", value="New_Firm").strip() or "New_Firm"

firm_dir = ensure_firm_folders(vault_root, selected_firm)
firm_rules = load_firm_rules(firm_dir)

st.sidebar.divider()
st.sidebar.header("2) Universal AI (फ़ोटो OCR व Auto Python)")
provider_name = st.sidebar.selectbox("AI Provider", list(AI_PROVIDERS.keys()), index=0)
provider_cfg = AI_PROVIDERS[provider_name]

default_key = os.getenv(provider_cfg["env_key"], "")
try:
    if not default_key and provider_cfg["env_key"] in st.secrets:
        default_key = st.secrets[provider_cfg["env_key"]]
except Exception:
    pass

ai_api_key = st.sidebar.text_input(f"{provider_name} API Key (Optional)", value=default_key, type="password")
ai_base_url = st.sidebar.text_input("Base URL", value=provider_cfg["base_url"]).strip().rstrip("/")

models_state_key = f"models_list_{provider_name}"
if models_state_key not in st.session_state:
    st.session_state[models_state_key] = [provider_cfg["default_model"]] if provider_cfg["default_model"] else []

if st.sidebar.button("🔄 Load Available Models", use_container_width=True):
    if not ai_api_key.strip() and "localhost" not in ai_base_url:
        st.sidebar.warning("पहले API Key डालें।")
    else:
        try:
            loaded = []
            if provider_name == "Google Gemini (AI Studio)":
                try:
                    from google import genai
                    client = genai.Client(api_key=ai_api_key.strip())
                    for m in client.models.list():
                        mname = getattr(m, "name", "").replace("models/", "", 1)
                        if mname:
                            loaded.append(mname)
                except Exception:
                    pass
            if not loaded:
                req = urllib.request.Request(
                    f"{ai_base_url}/models",
                    headers={"Authorization": f"Bearer {ai_api_key.strip()}" if ai_api_key.strip() else "", "Content-Type": "application/json"},
                    method="GET",
                )
                with urllib.request.urlopen(req, timeout=20) as resp:
                    body = json.loads(resp.read().decode("utf-8"))
                data_list = body.get("data", []) if isinstance(body, dict) else (body if isinstance(body, list) else [])
                for item in data_list:
                    mid = item.get("id", "") if isinstance(item, dict) else str(item)
                    if mid:
                        loaded.append(mid)
            if loaded:
                st.session_state[models_state_key] = sorted(set(loaded))
                st.sidebar.success(f"{len(st.session_state[models_state_key])} models loaded!")
        except Exception as exc:
            st.sidebar.error(f"Models load नहीं हुए: {exc}")

model_options = list(st.session_state[models_state_key]) + ["Custom (नीचे लिखें)..."]
selected_model_opt = st.sidebar.selectbox("Model (Light / Flash / Pro)", model_options, index=0)
active_model_id = (
    st.sidebar.text_input("Custom Model ID", value=provider_cfg["default_model"]).strip()
    if selected_model_opt == "Custom (नीचे लिखें)..."
    else selected_model_opt.strip()
)
use_local_tesseract = st.sidebar.checkbox("Use Local Tesseract OCR fallback (offline)", value=True)

ai_cfg = {
    "provider": provider_name,
    "api_key": ai_api_key,
    "base_url": ai_base_url,
    "model_id": active_model_id,
    "use_tesseract": use_local_tesseract,
}

# ---------------------------------------------------------------------------
# Main UI Tabs
# ---------------------------------------------------------------------------
st.title("TaxOne Pro v2 — Zero-AI Accounting & Auto Python Runner")
st.caption(f"Active Firm: **{selected_firm}** | AI: **{provider_name}** (`{active_model_id or 'select model'}`) | Modular 4-File Engine")

tab_smart, tab_reco, tab_logic, tab_mem = st.tabs([
    "💬 Smart Assistant (0-AI Default)",
    "⬆️ Quick Reco (2 Files)",
    "⚡ Auto AI → Python Runner",
    "🧠 Firm Memory",
])

with tab_smart:
    ai_files = st.file_uploader(
        "कोई भी फ़ाइल अपलोड करें (1, 2, 3 या जितनी चाहें)",
        type=["pdf", "xlsx", "xls", "csv", "json", "png", "jpg", "jpeg", "webp"],
        accept_multiple_files=True,
        key="ai_files",
    )
    ai_prompt = st.text_area(
        "क्या करना है? (खाली छोड़ने पर Python खुद Excel में बदल देगा)",
        placeholder="उदाहरण: तीनों फाइल को एक साथ कर दो | excel me bana do | b2b party wise summary | dono ledger ka milan karo",
        height=95,
        key="ai_prompt",
    )

    if st.button("🚀 Run (Python First — 0 AI)", type="primary", use_container_width=True):
        files_list = ai_files or []
        prompt_text = ai_prompt.strip()
        if not files_list and not prompt_text:
            st.warning("कृपया कम से कम एक फ़ाइल अपलोड करें या कोई निर्देश लिखें।")
        elif len(files_list) == 2 and is_reco_intent(prompt_text, len(files_list)):
            with st.spinner("Python दोनों फ़ाइलों का मिलान कर रहा है (0 AI)..."):
                try:
                    run_reconciliation(files_list[0].name, files_list[0].getvalue(), files_list[1].name, files_list[1].getvalue(), prompt_text, selected_firm, ai_cfg)
                except Exception as exc:
                    st.error(f"Error: {exc}")
        elif len(files_list) == 1 and is_summary_intent(prompt_text):
            with st.spinner("Python Party-wise Summary बना रहा है (0 AI)..."):
                try:
                    if not run_single_file_python_summary(files_list[0].name, files_list[0].getvalue(), prompt_text, selected_firm, firm_rules, ai_cfg):
                        export_all_files_to_excel_zero_ai(files_list, prompt_text, selected_firm, ai_cfg)
                except Exception as exc:
                    st.error(f"Error: {exc}")
        elif files_list and (
            not prompt_text
            or any(k in prompt_text.lower() for k in ["excel", "xlsx", "convert", "bana do", "banado", "export", "pdf", "sheet", "table", "merge", "combine", "ek sath", "ek saath", "एक साथ", "जोड़", "मिला"])
        ):
            with st.spinner("Python बिना AI के Excel बना रहा है (0 AI)..."):
                try:
                    export_all_files_to_excel_zero_ai(files_list, prompt_text, selected_firm, ai_cfg)
                except Exception as exc:
                    st.error(f"Error: {exc}")
        else:
            with st.spinner(f"Custom सवाल के लिए {provider_name} चलाया जा रहा है..."):
                try:
                    parsed_texts = []
                    for uf in files_list:
                        try:
                            df_loc, _ = load_bytes_file(uf.name, uf.getvalue(), prompt_text, ai_cfg=ai_cfg)
                            parsed_texts.append(df_loc.to_csv(index=False))
                        except Exception:
                            parsed_texts.append("")
                    ans_text, tbls, used_ai = call_universal_assistant(files_list, parsed_texts, prompt_text, selected_firm, firm_rules, ai_cfg)
                    st.caption(f"AI used: `{used_ai}`")
                    st.markdown(ans_text)
                    if tbls:
                        buf = io.BytesIO()
                        with pd.ExcelWriter(buf, engine="openpyxl") as writer:
                            for idx, df_t in enumerate(tbls, 1):
                                df_t.to_excel(writer, sheet_name=f"Table_{idx}", index=False)
                            style_workbook(writer)
                        st.download_button("📥 Download Excel Result", data=buf.getvalue(), file_name=f"{safe_name(selected_firm)}_AI_{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx", mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", use_container_width=True)
                except Exception as exc:
                    st.error(f"AI Error: {exc}")

with tab_reco:
    u1, u2, u3 = st.columns([2, 2, 1])
    file_a = u1.file_uploader("File A (GSTR-2B / Ledger / Books)", type=list(x.lstrip(".") for x in SUPPORTED_EXTS))
    file_b = u2.file_uploader("File B (Books / Party Ledger / Bank)", type=list(x.lstrip(".") for x in SUPPORTED_EXTS))
    upload_cmd = u3.text_input("Mode (optional)", placeholder="2b / ledger / bank")
    if file_a and file_b and st.button("Run Reconciliation (0 AI)", type="primary", use_container_width=True):
        try:
            run_reconciliation(file_a.name, file_a.getvalue(), file_b.name, file_b.getvalue(), upload_cmd, selected_firm, ai_cfg)
        except Exception as exc:
            st.error(str(exc))

with tab_logic:
    st.subheader("⚡ Auto AI → Python Runner")
    logic_files = st.file_uploader("अपनी सभी फ़ाइलें यहाँ अपलोड करें", type=["pdf", "xlsx", "xls", "csv", "json"], accept_multiple_files=True, key="logic_files")
    loaded_dfs, schema_lines = {}, []
    if logic_files:
        for i, uf in enumerate(logic_files, 1):
            try:
                df_tmp, _ = load_bytes_file(uf.name, uf.getvalue(), "", ai_cfg=ai_cfg)
                key_name = f"df_{i}"
                loaded_dfs[key_name] = df_tmp
                cols_str = ", ".join(str(c) for c in df_tmp.columns[:25])
                schema_lines.append(f"DataFrame `{key_name}` = `{uf.name}` ({len(df_tmp)} rows)\nColumns: [{cols_str}]\nSample:\n{df_tmp.head(3).to_csv(index=False).strip()}\n")
            except Exception as exc:
                st.warning(f"{uf.name} पढ़ने में दिक्कत: {exc}")

    user_instruction = st.text_area("1) आपको क्या-क्या चाहिए? (अपनी भाषा में लिखें)", height=120, key="logic_user_instruction")
    if "logic_py_code" not in st.session_state:
        st.session_state["logic_py_code"] = ""

    def run_python_code_and_export(code_to_run: str):
        import numpy as np
        exec_env = {"pd": pd, "np": np, "re": re, "io": io, "datetime": datetime, "dfs": loaded_dfs, "output_sheets": {}, **loaded_dfs}
        exec(code_to_run, exec_env)
        out_sheets = exec_env.get("output_sheets", {})
        if not out_sheets or not isinstance(out_sheets, dict):
            st.warning("कोड के अंत में `output_sheets = {'Result': final_df}` होना ज़रूरी है।")
            return
        buf = io.BytesIO()
        with pd.ExcelWriter(buf, engine="openpyxl") as writer:
            for sname, sdf in out_sheets.items():
                if isinstance(sdf, pd.DataFrame):
                    sdf.to_excel(writer, sheet_name=re.sub(r'[\\/*?:\[\]]', "_", str(sname))[:31], index=False)
            style_workbook(writer)
        st.success(f"सफलतापूर्वक {len(out_sheets)} शीट तैयार हो गईं!")
        out_name = f"{safe_name(selected_firm)}_AI_Python_{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx"
        st.download_button(f"📥 Download Excel ({out_name})", data=buf.getvalue(), file_name=out_name, mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", use_container_width=True)

    c1, c2 = st.columns([2, 1])
    ai_run_btn = c1.button("🤖 AI से कोड बनवाएँ और तुरंत Python से चलाएँ", type="primary", use_container_width=True)
    py_only_btn = c2.button("▶ सिर्फ़ नीचे वाला Python कोड चलाएँ (0 AI)", use_container_width=True)

    code_ready = False
    if ai_run_btn:
        if not loaded_dfs or not user_instruction.strip():
            st.warning("पहले फ़ाइल अपलोड करें और अपना नियम लिखें।")
        elif not ai_api_key.strip() and "localhost" not in ai_base_url:
            st.error(f"साइडबार में **{provider_name} API Key** डालें।")
        else:
            with st.spinner(f"{provider_name} Python कोड लिख रहा है..."):
                try:
                    sys_prompt = (
                        "Convert user business logic into clean Python/pandas code. "
                        "Available: pd, np, re, io, datetime, dfs, df_1, df_2... "
                        "Store final DataFrames in `output_sheets = {'Sheet1': df}`. Return ONLY ```python ... ``` code."
                    )
                    raw_reply = call_openai_compatible_chat(
                        messages=[{"role": "system", "content": sys_prompt}, {"role": "user", "content": "\n---\n".join(schema_lines) + f"\n\nLogic:\n{user_instruction.strip()}"}],
                        base_url=ai_base_url, api_key=ai_api_key, model_id=active_model_id, temperature=0.1,
                    )
                    m = re.search(r"```(?:python)?\s*(.*?)```", raw_reply, flags=re.S)
                    st.session_state["logic_py_code"] = (m.group(1) if m else raw_reply).strip()
                    code_ready = True
                except Exception as exc:
                    st.error(f"AI एरर: {exc}")

    user_py_code = st.text_area("2) Python कोड (AI अपने आप भरेगा; चाहें तो एडिट करें)", height=220, key="logic_py_code")
    if code_ready and st.session_state.get("logic_py_code"):
        try:
            run_python_code_and_export(st.session_state["logic_py_code"])
        except Exception as exc:
            st.error(f"Python एरर: {exc}")
    elif py_only_btn and user_py_code.strip() and loaded_dfs:
        try:
            run_python_code_and_export(user_py_code)
        except Exception as exc:
            st.error(f"Python एरर: {exc}")

with tab_mem:
    cutoff_val = st.text_input("Cutoff Date", value=firm_rules.get("cutoff_date", ""))
    notes_val = st.text_area("Firm Notes", value=firm_rules.get("notes", ""), height=100)
    if st.button("Save Firm Memory", type="primary"):
        save_firm_rules(firm_dir, {**firm_rules, "firm_name": selected_firm, "cutoff_date": cutoff_val.strip(), "notes": notes_val.strip()})
        st.success("Saved!")
        st.rerun()
