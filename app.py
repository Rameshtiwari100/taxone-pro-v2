import base64
import io
import json
import os
import re
import urllib.request
from datetime import datetime
from pathlib import Path

import pandas as pd
import pdfplumber
import streamlit as st
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

st.set_page_config(
    page_title="TaxOne Pro v2 — Zero-AI Accounting & Universal OCR",
    page_icon="📊",
    layout="wide",
)

# ---------------------------------------------------------------------------
# Universal AI Provider Presets (ONLY used for Photos/Scanned OCR or custom Q&A)
# ---------------------------------------------------------------------------
AI_PROVIDERS = {
    "Google Gemini (AI Studio)": {
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "default_model": "gemini-3.5-flash-lite",
        "env_key": "GEMINI_API_KEY",
    },
    "OpenAI (ChatGPT)": {
        "base_url": "https://api.openai.com/v1",
        "default_model": "gpt-4o-mini",
        "env_key": "OPENAI_API_KEY",
    },
    "Z.AI (GLM)": {
        "base_url": "https://api.z.ai/api/paas/v4",
        "default_model": "glm-5.3-flash",
        "env_key": "ZAI_API_KEY",
    },
    "OpenRouter (All-in-One)": {
        "base_url": "https://openrouter.ai/api/v1",
        "default_model": "google/gemini-2.0-flash-exp:free",
        "env_key": "OPENROUTER_API_KEY",
    },
    "Groq (Fast Free Tier)": {
        "base_url": "https://api.groq.com/openai/v1",
        "default_model": "llama-3.3-70b-versatile",
        "env_key": "GROQ_API_KEY",
    },
    "DeepSeek": {
        "base_url": "https://api.deepseek.com/v1",
        "default_model": "deepseek-chat",
        "env_key": "DEEPSEEK_API_KEY",
    },
    "Custom / Local LM (Any OpenAI-Compatible)": {
        "base_url": "http://localhost:1234/v1",
        "default_model": "",
        "env_key": "CUSTOM_AI_API_KEY",
    },
}

SUBFOLDERS = ["01_Books", "02_GSTR_2B", "03_Bank", "04_Challans", "05_Output"]
SUPPORTED_EXTS = {".pdf", ".xlsx", ".xls", ".csv", ".json", ".png", ".jpg", ".jpeg", ".webp"}


def safe_name(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "_", (name or "My_Firm").strip()).strip("_") or "My_Firm"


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
            "split_payment_merge": True,
            "party_aliases": {},
            "custom_rules": [],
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
    return {
        "firm_name": firm_dir.name,
        "updated_at": "",
        "cutoff_date": "",
        "notes": "",
        "split_payment_merge": True,
        "party_aliases": {},
        "custom_rules": [],
    }


def save_firm_rules(firm_dir: Path, rules: dict) -> None:
    rules["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    (firm_dir / "rules.json").write_text(
        json.dumps(rules, indent=2, ensure_ascii=False), encoding="utf-8"
    )


def list_files_in_subfolder(folder: Path) -> list[Path]:
    if not folder.exists():
        return []
    files = [
        p for p in folder.iterdir()
        if p.is_file() and p.suffix.lower() in SUPPORTED_EXTS
    ]
    return sorted(files, key=lambda p: p.stat().st_mtime, reverse=True)


# ---------------------------------------------------------------------------
# Sidebar: Vault Path, Firm Selection & Universal AI (Fallback for Photos Only)
# ---------------------------------------------------------------------------
st.sidebar.header("1) Vault Folder & Firm")
vault_path_str = st.sidebar.text_input(
    "Vault Root Folder Path",
    value=os.getenv("TAXONE_VAULT_PATH", str(Path.cwd() / "TaxOne_Pro_v4_Vault")),
)
vault_root = Path(vault_path_str).expanduser()

default_firms = [
    "Saurabh Traders",
    "Milan Saree Apparels",
    "Shiv Shakti Service Station",
    "Sarvodaya Enterprises",
    "Custom / New Firm...",
]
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
st.sidebar.caption(f"Folder: `{firm_dir}`")

st.sidebar.divider()
st.sidebar.header("2) AI Fallback (सिर्फ़ JPG/फ़ोटो OCR के लिए)")
st.sidebar.caption("PDF, Excel, CSV, JSON के लिए AI Key की ज़रूरत नहीं है। सब कुछ Python से 0 AI में होता है।")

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
                        mname = getattr(m, "name", "")
                        if mname.startswith("models/"):
                            mname = mname.replace("models/", "", 1)
                        if mname:
                            loaded.append(mname)
                except Exception:
                    pass

            if not loaded:
                req = urllib.request.Request(
                    f"{ai_base_url}/models",
                    headers={
                        "Authorization": f"Bearer {ai_api_key.strip()}" if ai_api_key.strip() else "",
                        "Content-Type": "application/json",
                    },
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
            else:
                st.sidebar.warning("मॉडल लिस्ट नहीं मिली। Custom में नाम लिखें।")
        except Exception as exc:
            st.sidebar.error(f"Models load नहीं हुए: {exc}")

model_options = list(st.session_state[models_state_key]) + ["Custom (नीचे लिखें)..."]
selected_model_opt = st.sidebar.selectbox("Model", model_options, index=0)
if selected_model_opt == "Custom (नीचे लिखें)...":
    active_model_id = st.sidebar.text_input("Custom Model ID", value=provider_cfg["default_model"]).strip()
else:
    active_model_id = selected_model_opt.strip()

use_local_tesseract = st.sidebar.checkbox("Use Local Tesseract OCR fallback (offline)", value=True)


# ---------------------------------------------------------------------------
# Helpers: AI Call, Parsing, Auto Sheet Detection & OCR
# ---------------------------------------------------------------------------
def call_openai_compatible_chat(messages: list[dict], base_url: str, api_key: str, model_id: str, temperature: float = 0.2, timeout: int = 90) -> str:
    if not model_id:
        raise ValueError("कोई Model ID चुना नहीं है।")
    url = f"{base_url.rstrip('/')}/chat/completions"
    headers = {"Content-Type": "application/json", "HTTP-Referer": "https://localhost", "X-Title": "TaxOne Pro v2"}
    if api_key.strip():
        headers["Authorization"] = f"Bearer {api_key.strip()}"
    payload_dict = {"model": model_id, "messages": messages, "temperature": temperature}
    req = urllib.request.Request(url, data=json.dumps(payload_dict).encode("utf-8"), headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        body = json.loads(resp.read().decode("utf-8"))
    return body["choices"][0]["message"]["content"] or ""


def strip_json_fences(text: str) -> str:
    return re.sub(r"^```(?:json)?\s*|\s*```$", "", (text or "").strip(), flags=re.S).strip()


def norm_text(val) -> str:
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return ""
    return re.sub(r"\s+", " ", str(val)).strip()


def parse_num(val) -> float:
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return 0.0
    s = str(val).replace(",", "").strip()
    if s in ("", "-", "—"):
        return 0.0
    m = re.search(r"-?\d+(?:\.\d+)?", s)
    return float(m.group(0)) if m else 0.0


def smart_read_excel(raw_bytes: bytes, prompt_text: str = "") -> tuple[pd.DataFrame, str]:
    xls = pd.ExcelFile(io.BytesIO(raw_bytes))
    sheets = xls.sheet_names
    p = (prompt_text or "").lower()

    chosen_sheet = None
    for s in sorted(sheets, key=len, reverse=True):
        if s.lower() in p and len(s) >= 2:
            chosen_sheet = s
            break
    if not chosen_sheet:
        for pr in ["b2b", "b2ba", "b2b-cdnr", "cdnr", "purchase", "ledger", "bank", "statement", "sheet1"]:
            for s in sheets:
                if s.strip().lower() == pr:
                    chosen_sheet = s
                    break
            if chosen_sheet:
                break
    if not chosen_sheet:
        skip_words = {"read me", "readme", "instructions", "instruction", "guide", "help", "cover"}
        for s in sheets:
            if not any(sw in s.lower() for sw in skip_words):
                chosen_sheet = s
                break
    if not chosen_sheet:
        chosen_sheet = sheets[0]

    raw = pd.read_excel(xls, sheet_name=chosen_sheet, header=None)
    if raw.empty:
        return raw, f"excel-local [sheet: {chosen_sheet}]"

    header_keywords = ["gstin", "trade/legal", "invoice", "taxable", "integrated tax", "central tax", "state/ut tax", "party", "particulars", "date", "amount", "debit", "credit"]
    best_row, best_score = 0, 0
    for r_idx in range(min(15, len(raw))):
        row_text = " ".join(norm_text(x).lower() for x in raw.iloc[r_idx].tolist())
        score = sum(1 for kw in header_keywords if kw in row_text)
        if score > best_score:
            best_score, best_row = score, r_idx

    if best_score >= 2 and best_row + 1 < len(raw):
        next_text = " ".join(norm_text(x).lower() for x in raw.iloc[best_row + 1].tolist())
        next_score = sum(1 for kw in ["invoice number", "invoice date", "invoice value", "integrated tax", "central tax", "state/ut tax", "cess"] if kw in next_text)
        if next_score >= 2:
            headers = [norm_text(raw.iat[best_row + 1, c]) or norm_text(raw.iat[best_row, c]) or f"col_{c + 1}" for c in range(raw.shape[1])]
            data_df = raw.iloc[best_row + 2:].copy()
        else:
            headers = [norm_text(x) or f"col_{i + 1}" for i, x in enumerate(raw.iloc[best_row].tolist())]
            data_df = raw.iloc[best_row + 1:].copy()
    else:
        return pd.read_excel(xls, sheet_name=chosen_sheet), f"excel-local [sheet: {chosen_sheet}]"

    seen, uniq_headers = {}, []
    for h in headers:
        cnt = seen.get(h, 0)
        uniq_headers.append(f"{h}_{cnt}" if cnt > 0 else h)
        seen[h] = cnt + 1
    data_df.columns = uniq_headers
    return data_df.dropna(how="all").reset_index(drop=True), f"excel-local [sheet: {chosen_sheet}]"


def parse_gstr2b_json(raw_bytes: bytes) -> pd.DataFrame:
    data = json.loads(raw_bytes.decode("utf-8", errors="ignore"))
    rows = []
    b2b = data.get("data", {}).get("docdata", {}).get("b2b", []) if isinstance(data, dict) else []
    if b2b:
        for sup in b2b:
            gstin, party = sup.get("ctin", ""), sup.get("trdnm", "") or sup.get("ctin", "")
            for inv in sup.get("inv", []):
                taxable = igst = cgst = sgst = cess = 0.0
                for it in inv.get("items", []):
                    det = it.get("itm_det", it) if isinstance(it, dict) else {}
                    taxable += parse_num(det.get("txval", 0))
                    igst += parse_num(det.get("igst", 0))
                    cgst += parse_num(det.get("cgst", 0))
                    sgst += parse_num(det.get("sgst", 0))
                    cess += parse_num(det.get("cess", 0))
                val = parse_num(inv.get("val", 0))
                rows.append({
                    "date": inv.get("dt", ""), "ref_no": inv.get("inum", ""), "party": party, "gstin": gstin,
                    "taxable": round(taxable, 2), "igst": round(igst, 2), "cgst": round(cgst, 2),
                    "sgst": round(sgst, 2), "cess": round(cess, 2),
                    "amount": round(val if val else taxable + igst + cgst + sgst + cess, 2),
                })
        return pd.DataFrame(rows)
    if isinstance(data, list):
        return pd.DataFrame(data)
    if isinstance(data, dict):
        return pd.json_normalize(data)
    return pd.DataFrame()


def ocr_with_local_tesseract(file_bytes: bytes, is_pdf: bool) -> pd.DataFrame:
    import pytesseract
    from PIL import Image
    texts = []
    if is_pdf:
        with pdfplumber.open(io.BytesIO(file_bytes)) as pdf:
            for page in pdf.pages:
                texts.append(pytesseract.image_to_string(page.to_image(resolution=200).original))
    else:
        texts.append(pytesseract.image_to_string(Image.open(io.BytesIO(file_bytes))))
    rows = [[p.strip() for p in re.split(r"\s{2,}|\t|\s\|\s", norm_text(ln)) if p.strip()] for blk in texts for ln in blk.splitlines() if norm_text(ln)]
    if not rows:
        raise ValueError("Tesseract extracted no readable text.")
    w = max(len(r) for r in rows)
    return pd.DataFrame([r + [""] * (w - len(r)) for r in rows], columns=[f"col_{i+1}" for i in range(w)])


def ocr_with_universal_ai(file_bytes: bytes, mime_type: str) -> pd.DataFrame:
    prompt = "Extract ALL transaction rows from this document as a JSON array of objects with keys: date, ref_no, party, debit, credit, amount, gstin. Return ONLY valid JSON."
    b64 = base64.b64encode(file_bytes).decode("utf-8")
    data_url = f"data:{mime_type};base64,{b64}"
    if provider_name == "Google Gemini (AI Studio)":
        from google import genai
        from google.genai import types
        client = genai.Client(api_key=ai_api_key.strip())
        resp = client.models.generate_content(model=active_model_id, contents=[types.Part.from_bytes(data=file_bytes, mime_type=mime_type), prompt])
        rows = json.loads(strip_json_fences(resp.text))
    else:
        content = [{"type": "text", "text": prompt}]
        if mime_type.startswith("image/"):
            content.append({"type": "image_url", "image_url": {"url": data_url}})
        else:
            content.append({"type": "file", "file": {"filename": "doc.pdf", "file_data": data_url}})
        raw_out = call_openai_compatible_chat(messages=[{"role": "user", "content": content}], base_url=ai_base_url, api_key=ai_api_key, model_id=active_model_id, temperature=0.1)
        rows = json.loads(strip_json_fences(raw_out))
    if not isinstance(rows, list):
        raise ValueError("AI OCR did not return a JSON list.")
    return pd.DataFrame(rows)


def ocr_fallback_chain(file_bytes: bytes, mime_type: str, is_pdf: bool) -> tuple[pd.DataFrame, str]:
    errors = []
    if use_local_tesseract:
        try:
            df = ocr_with_local_tesseract(file_bytes, is_pdf=is_pdf)
            if len(df) >= 2:
                return df, "local-tesseract-ocr (0 AI tokens)"
        except Exception as exc:
            errors.append(f"Tesseract: {exc}")
    if ai_api_key.strip() or "localhost" in ai_base_url:
        try:
            return ocr_with_universal_ai(file_bytes, mime_type), f"ai-ocr ({provider_name} / {active_model_id})"
        except Exception as exc:
            errors.append(f"{provider_name}: {exc}")
    raise RuntimeError("Scanned/photo file पढ़ी नहीं जा सकी। " + (" | ".join(errors) if errors else "कृपया साइडबार में AI Key डालें।"))


def load_bytes_file(filename: str, raw_bytes: bytes, prompt_text: str = "") -> tuple[pd.DataFrame, str]:
    name = filename.lower()
    if name.endswith(".json"):
        return parse_gstr2b_json(raw_bytes), "json-local (0 AI)"
    if name.endswith(".csv"):
        return pd.read_csv(io.BytesIO(raw_bytes)), "csv-local (0 AI)"
    if name.endswith((".xlsx", ".xls")):
        return smart_read_excel(raw_bytes, prompt_text)
    if name.endswith((".png", ".jpg", ".jpeg", ".webp")):
        mime = "image/png" if name.endswith(".png") else ("image/webp" if name.endswith(".webp") else "image/jpeg")
        return ocr_fallback_chain(raw_bytes, mime_type=mime, is_pdf=False)

    rows = []
    with pdfplumber.open(io.BytesIO(raw_bytes)) as pdf:
        for page in pdf.pages:
            tables = page.extract_tables() or []
            if tables:
                for tbl in tables:
                    for r in tbl:
                        cleaned = [norm_text(c) for c in r]
                        if any(cleaned):
                            rows.append(cleaned)
            else:
                text = page.extract_text() or ""
                for line in text.splitlines():
                    line = norm_text(line)
                    if line:
                        parts = [x.strip() for x in re.split(r"\s{2,}|\t|\s\|\s", line) if x.strip()]
                        rows.append(parts)

    if len(rows) >= 2:
        w = max(len(r) for r in rows)
        padded = [r + [""] * (w - len(r)) for r in rows]
        header = [h if h else f"col_{i+1}" for i, h in enumerate(padded[0])]
        seen, uniq_header = {}, []
        for h in header:
            cnt = seen.get(h, 0)
            uniq_header.append(f"{h}_{cnt}" if cnt > 0 else h)
            seen[h] = cnt + 1
        return pd.DataFrame(padded[1:], columns=uniq_header), "pdf-text-local (0 AI)"

    return ocr_fallback_chain(raw_bytes, mime_type="application/pdf", is_pdf=True)


def style_workbook(writer: pd.ExcelWriter):
    wb = writer.book
    header_fill = PatternFill(start_color="1F4E78", end_color="1F4E78", fill_type="solid")
    header_font = Font(color="FFFFFF", bold=True)
    thin = Side(border_style="thin", color="D9D9D9")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    for ws in wb.worksheets:
        ws.freeze_panes = "A2"
        if ws.max_row >= 1 and ws.max_column >= 1:
            ws.auto_filter.ref = f"A1:{get_column_letter(ws.max_column)}{ws.max_row}"
        for col_idx in range(1, ws.max_column + 1):
            cell = ws.cell(row=1, column=col_idx)
            cell.fill, cell.font, cell.border = header_fill, header_font, border
            cell.alignment = Alignment(horizontal="center", vertical="center")
            max_len = len(str(cell.value or ""))
            for row_idx in range(2, min(ws.max_row + 1, 200)):
                val = ws.cell(row=row_idx, column=col_idx).value
                if val is not None:
                    max_len = max(max_len, len(str(val)))
                    ws.cell(row=row_idx, column=col_idx).border = border
            ws.column_dimensions[get_column_letter(col_idx)].width = min(max(max_len + 3, 12), 45)


def export_all_files_to_excel_zero_ai(files_list: list, prompt_text: str):
    """Exports ANY number of files (1, 2, 3, 10+) directly into a formatted Excel workbook with 0 AI tokens."""
    buf = io.BytesIO()
    used_readers = []
    preview_dfs = []
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        for i, uf in enumerate(files_list, 1):
            df_out, eng = load_bytes_file(uf.name, uf.getvalue(), prompt_text)
            used_readers.append(f"{uf.name} → `{eng}`")
            base_name = re.sub(r'[\\/*?:\[\]]', "_", Path(uf.name).stem)[:27]
            sheet_name = f"{i}_{base_name}"[:31]
            df_out.to_excel(writer, sheet_name=sheet_name, index=False)
            preview_dfs.append((sheet_name, df_out))
        style_workbook(writer)

    st.success(f"{len(files_list)} फ़ाइलें सीधे Excel में बदल दी गईं! (**0 AI tokens / ₹0 खर्च**)")
    st.caption("Readers used: " + " | ".join(used_readers))

    stamp = datetime.now().strftime("%Y%m%d_%H%M")
    out_name = f"{safe_name(selected_firm)}_All_Files_{stamp}.xlsx"
    st.download_button(
        f"📥 Download Excel ({out_name})",
        data=buf.getvalue(),
        file_name=out_name,
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        use_container_width=True,
    )
    for sname, df_p in preview_dfs:
        with st.expander(f"Preview: {sname} ({len(df_p)} rows)"):
            st.dataframe(df_p.head(50), use_container_width=True)


def detect_mode(cmd: str, df_a: pd.DataFrame, df_b: pd.DataFrame) -> str:
    c = (cmd or "").lower().strip()
    if any(k in c for k in ["bank", "stmt", "statement", "passbook"]):
        return "Bank Reconciliation"
    if any(k in c for k in ["2b", "gstr", "purchase", "itc", "tax"]):
        return "GSTR-2B vs Books"
    if any(k in c for k in ["challan", "dc", "delivery"]):
        return "Challan Reconciliation"
    cols = " ".join(str(x) for x in list(df_a.columns) + list(df_b.columns)).lower()
    if "gstin" in cols or "gstr" in cols or "igst" in cols:
        return "GSTR-2B vs Books"
    if any(k in cols for k in ["withdrawal", "deposit", "utr", "chq", "cheque", "balance"]):
        return "Bank Reconciliation"
    return "Party Ledger Reconciliation"


def is_reco_intent(prompt: str, num_files: int) -> bool:
    if num_files != 2:
        return False
    p = (prompt or "").lower()
    if not p.strip():
        return True
    return any(w in p for w in ["match", "reco", "reconcile", "compare", "diff", "mismatch", "milao", "milan", "check"])


def is_summary_intent(prompt: str) -> bool:
    p = (prompt or "").lower()
    return any(w in p for w in ["summary", "sampary", "samary", "party", "paty", "wise", "total", "group", "b2b", "2b", "gst"])


def standardize(df: pd.DataFrame, rules: dict) -> pd.DataFrame:
    df = df.copy()
    cols_lower = {c: str(c).lower().strip() for c in df.columns}
    def pick_col(keys):
        for c, lc in cols_lower.items():
            if any(k in lc for k in keys):
                return c
        return None
    c_date = pick_col(["invoice date", "date", "dt"])
    c_ref = pick_col(["invoice number", "inv", "bill", "vch", "voucher", "challan", "ref", "doc"])
    c_party = pick_col(["trade/legal", "trade name", "legal name", "party", "supplier", "customer", "particular", "name", "gstin", "desc"])
    c_dr = pick_col(["debit", "dr", "withdrawal", "taxable"])
    c_cr = pick_col(["credit", "cr", "deposit"])
    c_amt = pick_col(["invoice value", "gross total", "amount", "amt", "total", "value", "net"])

    out = pd.DataFrame(index=df.index)
    out["date"] = df[c_date].fillna("").astype(str).map(norm_text) if c_date else ""
    out["ref_no"] = df[c_ref].fillna("").astype(str).map(lambda x: re.sub(r"[^A-Za-z0-9/-]", "", norm_text(x)).upper()) if c_ref else ""
    out["party"] = df[c_party].fillna("").astype(str).map(norm_text) if c_party else ""
    aliases = {norm_text(k).lower(): norm_text(v) for k, v in (rules.get("party_aliases") or {}).items()}
    if aliases:
        out["party"] = out["party"].map(lambda p: aliases.get(p.lower(), p))
    if c_dr or c_cr:
        dr = df[c_dr].map(parse_num) if c_dr else pd.Series(0.0, index=df.index)
        cr = df[c_cr].map(parse_num) if c_cr else pd.Series(0.0, index=df.index)
        out["amount"] = (dr - cr).round(2)
    elif c_amt:
        out["amount"] = df[c_amt].map(parse_num).round(2)
    else:
        out["amount"] = df.apply(lambda col: col.map(parse_num)).max(axis=1).round(2)
    out["match_key"] = [f"{p}|{r}" if (p and r) else (r if r else f"{d}|{a}") for p, r, d, a in zip(out["party"], out["ref_no"], out["date"], out["amount"])]
    return out


def run_single_file_python_summary(filename: str, raw_bytes: bytes, prompt_text: str, rules: dict) -> bool:
    df_raw, mode = load_bytes_file(filename, raw_bytes, prompt_text)
    if df_raw is None or df_raw.empty:
        return False
    std = standardize(df_raw, rules)
    if std["party"].eq("").all():
        return False
    valid_mask = std["party"].ne("")
    df_valid = df_raw[valid_mask].copy()
    party_series = std.loc[valid_mask, "party"]
    numeric_cols = {}
    for col in df_valid.columns:
        lc = str(col).lower()
        if any(k in lc for k in ["taxable", "integrated tax", "central tax", "state/ut tax", "igst", "cgst", "sgst", "cess", "invoice value", "total", "amount", "debit", "credit"]):
            if not lc.endswith("_1") and not lc.endswith("_2"):
                vals = df_valid[col].map(parse_num)
                if vals.abs().sum() > 0:
                    numeric_cols[str(col)] = vals
    if numeric_cols:
        work = pd.DataFrame(numeric_cols)
        work.insert(0, "Party", party_series.values)
        work.insert(1, "Entries", 1)
        party_summary = work.groupby("Party", as_index=False).sum().round(2).sort_values(by=work.columns[-1], ascending=False)
    else:
        party_summary = pd.DataFrame({"Party": party_series.values, "Amount": std.loc[valid_mask, "amount"].values}).groupby("Party", as_index=False).agg(Entries=("Amount", "count"), Total_Amount=("Amount", "sum")).round(2).sort_values(by="Total_Amount", ascending=False)
    st.success(f"Python Local Summary ready! Reader: `{mode}` (**0 AI tokens used**) | Parties: **{len(party_summary)}**")
    st.dataframe(party_summary, use_container_width=True)
    total_row = {"Party": "GRAND TOTAL", **{c: round(float(party_summary[c].sum()), 2) for c in party_summary.columns[1:]}}
    excel_df = pd.concat([party_summary, pd.DataFrame([total_row])], ignore_index=True)
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        excel_df.to_excel(writer, sheet_name="Party_Wise_Summary", index=False)
        df_raw.to_excel(writer, sheet_name="Raw_Data", index=False)
        style_workbook(writer)
    out_name = f"{safe_name(selected_firm)}_Party_Summary_{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx"
    st.download_button(f"📥 Download Excel ({out_name})", data=buf.getvalue(), file_name=out_name, mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", use_container_width=True)
    return True


def run_reconciliation(name_a: str, bytes_a: bytes, name_b: str, bytes_b: bytes, quick_cmd: str):
    df_a_raw, mode_a = load_bytes_file(name_a, bytes_a, quick_cmd)
    df_b_raw, mode_b = load_bytes_file(name_b, bytes_b, quick_cmd)
    reco_mode = detect_mode(quick_cmd, df_a_raw, df_b_raw)
    a, b = standardize(df_a_raw, firm_rules), standardize(df_b_raw, firm_rules)
    a_grp = a.groupby("match_key", as_index=False).agg(party=("party", "first"), ref_no=("ref_no", "first"), amt_a=("amount", "sum"))
    b_grp = b.groupby("match_key", as_index=False).agg(party=("party", "first"), ref_no=("ref_no", "first"), amt_b=("amount", "sum"))
    m = pd.merge(a_grp, b_grp, on="match_key", how="outer", suffixes=("_a", "_b"))
    m["party"] = m["party_a"].fillna(m["party_b"]).fillna("")
    m["ref_no"] = m["ref_no_a"].fillna(m["ref_no_b"]).fillna("")
    m["amt_a"], m["amt_b"] = m["amt_a"].fillna(0.0).round(2), m["amt_b"].fillna(0.0).round(2)
    m["diff"] = (m["amt_a"] - m["amt_b"]).round(2)
    matched = m[(m["amt_a"] != 0) & (m["amt_b"] != 0) & (m["diff"].abs() < 0.01)]
    mismatch = m[(m["amt_a"] != 0) & (m["amt_b"] != 0) & (m["diff"].abs() >= 0.01)]
    only_a = m[(m["amt_a"] != 0) & (m["amt_b"] == 0)]
    only_b = m[(m["amt_b"] != 0) & (m["amt_a"] == 0)]
    party_sum = m.groupby("party", as_index=False)[["amt_a", "amt_b", "diff"]].sum().round(2).sort_values(by="diff", ascending=False)
    net_diff = round(float(a["amount"].sum() - b["amount"].sum()), 2)
    st.success(f"Auto Mode: **{reco_mode}** | A: `{mode_a}` | B: `{mode_b}` | Net Diff: **{net_diff:,.2f}** (**0 AI tokens**)")
    t1, t2, t3, t4, t5 = st.tabs(["Party Summary", "Mismatch", "Only in A", "Only in B", "Matched"])
    t1.dataframe(party_sum, use_container_width=True)
    t2.dataframe(mismatch, use_container_width=True)
    t3.dataframe(only_a, use_container_width=True)
    t4.dataframe(only_b, use_container_width=True)
    t5.dataframe(matched, use_container_width=True)
    out_buf = io.BytesIO()
    with pd.ExcelWriter(out_buf, engine="openpyxl") as writer:
        party_sum.to_excel(writer, sheet_name="Party_Summary", index=False)
        mismatch.to_excel(writer, sheet_name="Mismatch", index=False)
        only_a.to_excel(writer, sheet_name="Only_in_A", index=False)
        only_b.to_excel(writer, sheet_name="Only_in_B", index=False)
        matched.to_excel(writer, sheet_name="Matched", index=False)
        df_a_raw.to_excel(writer, sheet_name="File_A_Raw", index=False)
        df_b_raw.to_excel(writer, sheet_name="File_B_Raw", index=False)
        style_workbook(writer)
    out_name = f"{safe_name(selected_firm)}_{reco_mode.replace(' ', '_')}_{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx"
    st.download_button(f"📥 Download {out_name}", data=out_buf.getvalue(), file_name=out_name, mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", use_container_width=True)


def extract_markdown_tables(answer_text: str) -> list[pd.DataFrame]:
    tables = []
    for blk in re.findall(r"(?:\|[^\n]+\|\n)+", answer_text):
        lines = [ln.strip() for ln in blk.strip().splitlines() if ln.strip().startswith("|")]
        if len(lines) >= 3:
            rows = [[c.strip() for c in ln.strip("|").split("|")] for ln in lines if not all(re.fullmatch(r":?-+:?", c.strip().replace(" ", "")) for c in ln.strip("|").split("|"))]
            if len(rows) >= 2:
                w = max(len(r) for r in rows)
                padded = [r + [""] * (w - len(r)) for r in rows]
                tables.append(pd.DataFrame(padded[1:], columns=padded[0]))
    return tables


def call_universal_assistant(uploaded_files: list, parsed_summaries: list[str], user_prompt: str, rules: dict) -> tuple[str, list[pd.DataFrame], str]:
    if not ai_api_key.strip() and "localhost" not in ai_base_url:
        raise RuntimeError(f"इस सवाल के लिए साइडबार में **{provider_name} API Key** डालें (या ऊपर PDF/Excel कन्वर्ट करने के लिए AI की ज़रूरत नहीं है)।")
    system_ctx = f"You are TaxOne Pro v2, an expert Indian Accounting, GST, and Reconciliation Assistant. Respond in the user's language with clean Markdown tables.\nFirm: {selected_firm}\nNotes: {rules.get('notes', '')}\n"
    user_parts = [f"[Data from {uf.name}]\n{parsed_summaries[i][:100000]}" for i, uf in enumerate(uploaded_files) if i < len(parsed_summaries) and parsed_summaries[i]]
    user_parts.append(f"User Instruction: {user_prompt}")
    ans_text = call_openai_compatible_chat(messages=[{"role": "system", "content": system_ctx}, {"role": "user", "content": "\n\n".join(user_parts)}], base_url=ai_base_url, api_key=ai_api_key, model_id=active_model_id, temperature=0.2)
    return ans_text or "No response.", extract_markdown_tables(ans_text), f"{provider_name} / {active_model_id}"


# ---------------------------------------------------------------------------
# Main UI
# ---------------------------------------------------------------------------
st.title("TaxOne Pro v2 — Zero-AI Accounting Tool")
st.caption(f"Active Firm: **{selected_firm}** | सभी PDF, Excel, CSV, JSON सीधे Python से चलेंगे (0 AI / ₹0 खर्च) — AI सिर्फ़ JPG/फ़ोटो OCR या कस्टम सवाल के लिए है।")

tab_smart, tab_reco, tab_mem = st.tabs(["💬 Smart Assistant (0-AI Default)", "⬆️ Quick Reco (2 Files)", "🧠 Firm Memory"])

with tab_smart:
    ai_files = st.file_uploader("कोई भी फ़ाइल अपलोड करें (1, 2, 3 या जितनी चाहें)", type=["pdf", "xlsx", "xls", "csv", "json", "png", "jpg", "jpeg", "webp"], accept_multiple_files=True, key="ai_files")
    ai_prompt = st.text_area("क्या करना है? (खाली छोड़ने पर Python खुद Excel में बदल देगा)", placeholder="उदाहरण:\n- (खाली छोड़ें या लिखें 'excel me bana do' → सभी फ़ाइलों की अलग-अलग Excel शीट)\n- b2b party wise summary\n- match both files", height=100, key="ai_prompt")

    if st.button("🚀 Run (Python First — 0 AI)", type="primary", use_container_width=True):
        files_list = ai_files or []
        prompt_text = ai_prompt.strip()

        if not files_list and not prompt_text:
            st.warning("कृपया कम से कम एक फ़ाइल अपलोड करें या कोई निर्देश लिखें।")
        elif len(files_list) == 2 and is_reco_intent(prompt_text, len(files_list)):
            with st.spinner("Python दोनों फ़ाइलों का मिलान कर रहा है (0 AI)..."):
                try:
                    run_reconciliation(files_list[0].name, files_list[0].getvalue(), files_list[1].name, files_list[1].getvalue(), prompt_text)
                except Exception as exc:
                    st.error(f"Error: {exc}")
        elif len(files_list) == 1 and is_summary_intent(prompt_text):
            with st.spinner("Python Party-wise Summary बना रहा है (0 AI)..."):
                try:
                    if not run_single_file_python_summary(files_list[0].name, files_list[0].getvalue(), prompt_text, firm_rules):
                        export_all_files_to_excel_zero_ai(files_list, prompt_text)
                except Exception as exc:
                    st.error(f"Error: {exc}")
        elif files_list and (not prompt_text or any(k in prompt_text.lower() for k in ["excel", "xlsx", "convert", "bana do", "banado", "export", "pdf", "sheet", "table"])):
            with st.spinner("Python बिना AI के सभी फ़ाइलों को Excel में बदल रहा है (0 AI tokens)..."):
                try:
                    export_all_files_to_excel_zero_ai(files_list, prompt_text)
                except Exception as exc:
                    st.error(f"Error: {exc}")
        else:
            with st.spinner(f"Custom सवाल के लिए {provider_name} ({active_model_id}) चलाया जा रहा है..."):
                try:
                    parsed_texts = []
                    for uf in files_list:
                        try:
                            df_loc, _ = load_bytes_file(uf.name, uf.getvalue(), prompt_text)
                            parsed_texts.append(df_loc.to_csv(index=False))
                        except Exception:
                            parsed_texts.append("")
                    ans_text, tbls, used_ai = call_universal_assistant(files_list, parsed_texts, prompt_text, firm_rules)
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
    file_a = u1.file_uploader("File A", type=list(x.lstrip(".") for x in SUPPORTED_EXTS))
    file_b = u2.file_uploader("File B", type=list(x.lstrip(".") for x in SUPPORTED_EXTS))
    upload_cmd = u3.text_input("Mode (optional)", placeholder="bank / 2b")
    if file_a and file_b and st.button("Run Direct Reconciliation", type="primary", use_container_width=True):
        try:
            run_reconciliation(file_a.name, file_a.getvalue(), file_b.name, file_b.getvalue(), upload_cmd)
        except Exception as exc:
            st.error(str(exc))

with tab_mem:
    st.caption(f"Stored in `{firm_dir / 'rules.json'}`")
    cutoff_val = st.text_input("Cutoff Date", value=firm_rules.get("cutoff_date", ""))
    notes_val = st.text_area("Firm Notes", value=firm_rules.get("notes", ""), height=100)
    if st.button("Save Firm Memory", type="primary"):
        save_firm_rules(firm_dir, {**firm_rules, "firm_name": selected_firm, "cutoff_date": cutoff_val.strip(), "notes": notes_val.strip()})
        st.success("Saved!")
        st.rerun()
