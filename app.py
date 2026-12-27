import os
import streamlit as st

from ai_core import AI_PROVIDERS, fetch_models
from mod_ai_python import render_ai_python_tab
from mod_extractor import render_extractor_tab
from mod_gstr2b_reco import render_gstr2b_tab
from mod_ledger_reco import render_ledger_reco_tab
from mod_sales_billing import render_sales_billing_tab
from mod_purchase_ocr import render_purchase_ocr_tab

st.set_page_config(page_title="TaxOne Pro — Modular Accounting Suite", page_icon="📊", layout="wide")

# Sidebar: Multi-AI & Multi-Model Selector
st.sidebar.title("⚙️ AI & Model Settings")
provider = st.sidebar.selectbox("AI Provider", list(AI_PROVIDERS.keys()), index=0)
p_cfg = AI_PROVIDERS[provider]

default_key = os.getenv(p_cfg["env_key"], "")
try:
    if not default_key and p_cfg["env_key"] in st.secrets:
        default_key = st.secrets[p_cfg["env_key"]]
except Exception:
    pass

api_key = st.sidebar.text_input(f"{provider} API Key", value=default_key, type="password")
base_url = st.sidebar.text_input("Base URL", value=p_cfg["base_url"]).strip()

m_key = f"models_{provider}"
if m_key not in st.session_state:
    st.session_state[m_key] = [p_cfg["default_model"]] if p_cfg["default_model"] else []

if st.sidebar.button("🔄 Load Available Models", use_container_width=True):
    try:
        loaded = fetch_models(base_url, api_key)
        if loaded:
            st.session_state[m_key] = loaded
            st.sidebar.success(f"{len(loaded)} models loaded!")
    except Exception as exc:
        st.sidebar.error(f"Models load error: {exc}")

m_opts = list(st.session_state[m_key]) + ["Custom..."]
sel_m = st.sidebar.selectbox("Select Model", m_opts, index=0)
model_id = st.sidebar.text_input("Custom Model ID", value=p_cfg["default_model"]).strip() if sel_m == "Custom..." else sel_m

ai_cfg = {"provider": provider, "api_key": api_key, "base_url": base_url, "model_id": model_id}

# Main Dashboard
st.title("📊 TaxOne Pro — Accounting Dashboard")
st.caption(f"Active AI: **{provider}** (`{model_id or 'Select Model'}`) | Modular 5-Tab Workspace")

t1, t2, t3, t4, t5, t6 = st.tabs([
    "📒 Party Ledger Reco",
    "🧾 GSTR-2B vs Books",
    "🛒 Sales Billing",
    "📄 PDF ↔ Excel",
    "🤖 AI Prompt → Python",
    "📸 Purchase OCR & Stock Map",
])

with t1:
    render_ledger_reco_tab()
with t2:
    render_gstr2b_tab()
with t3:
    render_sales_billing_tab()
with t4:
    render_extractor_tab()
with t5:
    render_ai_python_tab(ai_cfg)
with t6:
    render_purchase_ocr_tab(ai_cfg)
