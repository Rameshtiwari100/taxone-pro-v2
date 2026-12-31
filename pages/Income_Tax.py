import io
import json
import re
from datetime import datetime

import pandas as pd
import streamlit as st

# --- Safe Module Imports ---
try:
    from ai_extractor import (
        EXTRACTION_PROMPT,
        PROVIDER_CONFIG,
        extract_tax_data_with_ai,
        parse_manual_ai_json,
    )
except Exception as _ai_err:
    EXTRACTION_PROMPT = "Extract Indian Income Tax details into JSON."
    PROVIDER_CONFIG = {
        "Google Gemini (AI Studio)": {
            "models": ["gemini-3.5-flash-lite", "gemini-2.5-flash", "gemini-2.5-pro"],
            "url": "",
        }
    }

    def extract_tax_data_with_ai(*args, **kwargs):
        return None, f"ai_extractor.py load error: {_ai_err}"

    def parse_manual_ai_json(text):
        return json.loads(text)


try:
    from itr_json_parser import (
        apply_json_autofill_to_session,
        build_sheet_archive_row,
        parse_uploaded_json_for_autofill,
    )
except Exception as _jp_err:
    parse_uploaded_json_for_autofill = None
    build_sheet_archive_row = None
    apply_json_autofill_to_session = None
    _JSON_PARSER_ERR = str(_jp_err)
else:
    _JSON_PARSER_ERR = ""


try:
    import broker_parser
except Exception:
    broker_parser = None


st.set_page_config(page_title="TaxOne Pro - Income Tax & Computation", layout="wide")

# ==============================================================================
# 1. SESSION STATE DEFAULTS & SAFE PENDING AUTOFILL (BEFORE WIDGET RENDER)
# ==============================================================================
DEFAULT_INPUTS = {
    "inp_name": "",
    "inp_pan": "",
    "inp_dob": "",
    "inp_mobile": "",
    "inp_email": "",
    "inp_address": "",
    "inp_bank": "",
    "inp_ay": "2026-27",
    "inp_itr_form": "ITR-4 (Sugam)",
    "inp_filing_sec": "139(1)",
    "inp_ack_no": "",
    "inp_filing_date": "",
    "inp_status": "Draft",
    "inp_salary": 0.0,
    "inp_biz_mode": "44AD - Presumptive Business (6% / 8%)",
    "inp_turn_dig": 0.0,
    "inp_turn_cash": 0.0,
    "inp_biz_profit": 0.0,
    "inp_stcg": 0.0,
    "inp_ltcg": 0.0,
    "inp_sav_int": 0.0,
    "inp_fd_int": 0.0,
    "inp_div": 0.0,
    "inp_80c": 0.0,
    "inp_80d": 0.0,
    "inp_tds": 0.0,
    "inp_adv": 0.0,
    "inp_sat": 0.0,
    "inp_int_234": 0.0,
    # Balance Sheet (Tab 3)
    "bs_capital": 0.0,
    "bs_secured_loans": 0.0,
    "bs_unsecured_loans": 0.0,
    "bs_advances": 0.0,
    "bs_sundry_creditors": 0.0,
    "bs_other_liabilities": 0.0,
    "bs_fixed_assets": 0.0,
    "bs_investments": 0.0,
    "bs_inventories": 0.0,
    "bs_sundry_debtors": 0.0,
    "bs_bank_balance": 0.0,
    "bs_cash_in_hand": 0.0,
    "bs_loans_and_advances": 0.0,
    "bs_other_assets": 0.0,
}

for _k, _v in DEFAULT_INPUTS.items():
    if _k not in st.session_state:
        st.session_state[_k] = _v

if "ai_extracted" not in st.session_state:
    st.session_state["ai_extracted"] = {}
if "autofill_applied" not in st.session_state:
    st.session_state["autofill_applied"] = False
if "local_history" not in st.session_state:
    st.session_state["local_history"] = []
if "last_computation" not in st.session_state:
    st.session_state["last_computation"] = None
if "last_pdf_bytes" not in st.session_state:
    st.session_state["last_pdf_bytes"] = None
if "last_pdf_ext" not in st.session_state:
    st.session_state["last_pdf_ext"] = "pdf"


# Apply any queued autofill BEFORE widgets are created so Streamlit updates cleanly
if st.session_state.get("_pending_autofill"):
    _queued = st.session_state.pop("_pending_autofill")
    for _k, _v in _queued.items():
        if _k in DEFAULT_INPUTS:
            if isinstance(DEFAULT_INPUTS[_k], float):
                try:
                    st.session_state[_k] = float(_v or 0.0)
                except Exception:
                    st.session_state[_k] = 0.0
            else:
                st.session_state[_k] = str(_v or "").strip()
    st.session_state["autofill_applied"] = True


def queue_autofill_to_session(fields_dict, meta_dict=None, bs_dict=None, recommended_itr=None):
    """Queues fields to be applied safely on next rerun (prevents Streamlit widget-key lock)."""
    payload = {}
    for k, v in (fields_dict or {}).items():
        if k in DEFAULT_INPUTS and v is not None:
            payload[k] = v

    if recommended_itr:
        payload["inp_itr_form"] = recommended_itr

    if isinstance(meta_dict, dict):
        if meta_dict.get("assessment_year"):
            payload["inp_ay"] = meta_dict["assessment_year"]
        if meta_dict.get("filing_section"):
            payload["inp_filing_sec"] = meta_dict["filing_section"]
        if meta_dict.get("ack_no"):
            payload["inp_ack_no"] = meta_dict["ack_no"]
        if meta_dict.get("filing_date"):
            payload["inp_filing_date"] = meta_dict["filing_date"]
        if meta_dict.get("status"):
            payload["inp_status"] = meta_dict["status"]

    if isinstance(bs_dict, dict):
        bs_map = {
            "capital": "bs_capital",
            "secured_loans": "bs_secured_loans",
            "unsecured_loans": "bs_unsecured_loans",
            "advances": "bs_advances",
            "sundry_creditors": "bs_sundry_creditors",
            "other_liabilities": "bs_other_liabilities",
            "fixed_assets": "bs_fixed_assets",
            "investments": "bs_investments",
            "inventories": "bs_inventories",
            "sundry_debtors": "bs_sundry_debtors",
            "bank_balance": "bs_bank_balance",
            "cash_in_hand": "bs_cash_in_hand",
            "loans_and_advances": "bs_loans_and_advances",
            "other_assets": "bs_other_assets",
        }
        for src_k, dst_k in bs_map.items():
            if src_k in bs_dict:
                payload[dst_k] = float(bs_dict.get(src_k) or 0.0)

    # Ensure Select Party resets to New Client so old client doesn't overwrite
    st.session_state["selected_party_choice"] = "-- New Client --"
    st.session_state["_pending_autofill"] = payload


# ==============================================================================
# 2. GOOGLE SHEET (ITR_Clients) HELPERS
# ==============================================================================
SHEET_COLUMNS = [
    "PAN",
    "Name",
    "AY",
    "ITR_Form",
    "Filing_Sec",
    "Ack_No",
    "Filing_Date",
    "Gross_Salary",
    "Business_Turnover",
    "Business_Profit",
    "Capital_Gains",
    "Other_Sources",
    "Deductions",
    "Total_Income",
    "Best_Regime",
    "Tax_Payable",
    "Interest_234ABC",
    "Surcharge",
    "TDS_Paid",
    "Advance_Self_Tax",
    "Status",
    "Updated_At",
]


def _get_gsheet_worksheet(sheet_name="ITR_Clients"):
    """Connects to Google Sheet using Streamlit secrets (gspread)."""
    try:
        import gspread
        from google.oauth2.service_account import Credentials
    except Exception:
        return None, "gspread / google-auth install nahi hai (local mode active)."

    creds_info = None
    for key in ("gcp_service_account", "google_service_account", "service_account"):
        if key in st.secrets:
            creds_info = dict(st.secrets[key])
            break
    if not creds_info:
        return None, "st.secrets mein Google Service Account nahi mila (local mode active)."

    sheet_ref = (
        st.session_state.get("custom_sheet_url")
        or st.secrets.get("ITR_SHEET_URL")
        or st.secrets.get("SHEET_URL")
        or st.secrets.get("SPREADSHEET_ID")
        or ""
    )
    if not sheet_ref:
        return None, "Spreadsheet URL/ID set nahi hai (Sidebar mein daalein ya secrets mein)."

    try:
        scopes = [
            "https://www.googleapis.com/auth/spreadsheets",
            "https://www.googleapis.com/auth/drive",
        ]
        creds = Credentials.from_service_account_info(creds_info, scopes=scopes)
        gc = gspread.authorize(creds)
        sh = gc.open_by_url(sheet_ref) if str(sheet_ref).startswith("http") else gc.open_by_key(sheet_ref)
        try:
            ws = sh.worksheet(sheet_name)
        except Exception:
            ws = sh.add_worksheet(title=sheet_name, rows=1000, cols=len(SHEET_COLUMNS) + 5)
            ws.append_row(SHEET_COLUMNS)
        return ws, None
    except Exception as e:
        return None, f"Google Sheet connection error: {e}"


def ensure_sheet_columns():
    ws, err = _get_gsheet_worksheet()
    if err or ws is None:
        return False, err
    try:
        headers = ws.row_values(1)
        if not headers:
            ws.append_row(SHEET_COLUMNS)
            return True, "All ITR_Clients headers added."
        missing = [c for c in SHEET_COLUMNS if c not in headers]
        if missing:
            new_headers = headers + missing
            ws.update("A1", [new_headers])
            return True, f"Added missing columns: {', '.join(missing)}"
        return True, "All columns (including Interest & Surcharge) already exist."
    except Exception as e:
        return False, f"Column update failed: {e}"


def load_clients_df():
    ws, err = _get_gsheet_worksheet()
    if ws is not None and not err:
        try:
            records = ws.get_all_records()
            if records:
                return pd.DataFrame(records), None
            return pd.DataFrame(columns=SHEET_COLUMNS), None
        except Exception as e:
            err = str(e)
    if st.session_state["local_history"]:
        return pd.DataFrame(st.session_state["local_history"]), err
    return pd.DataFrame(columns=SHEET_COLUMNS), err


def save_client_to_sheet(row_dict):
    """Upserts record by (PAN, AY) in ITR_Clients Google Sheet and session backup."""
    pan = str(row_dict.get("PAN", "")).upper().strip()
    if not re.match(r"^[A-Z]{5}[0-9]{4}[A-Z]$", pan):
        return False, "Valid PAN (10 characters) zaroori hai save karne ke liye."

    row_dict["PAN"] = pan
    row_dict["Updated_At"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    # Always keep local session copy
    updated_local = False
    for idx, item in enumerate(st.session_state["local_history"]):
        if item.get("PAN") == pan and str(item.get("AY")) == str(row_dict.get("AY")):
            st.session_state["local_history"][idx] = row_dict
            updated_local = True
            break
    if not updated_local:
        st.session_state["local_history"].append(row_dict)

    ws, err = _get_gsheet_worksheet()
    if err or ws is None:
        return True, f"Local session mein save ho gaya. (Google Sheet note: {err})"

    try:
        headers = ws.row_values(1)
        if not headers:
            headers = list(SHEET_COLUMNS)
            ws.append_row(headers)
        else:
            missing = [c for c in SHEET_COLUMNS if c not in headers]
            if missing:
                headers = headers + missing
                ws.update("A1", [headers])

        row_values = [row_dict.get(h, "") for h in headers]
        all_rows = ws.get_all_values()
        pan_idx = headers.index("PAN")
        ay_idx = headers.index("AY")

        target_row_num = None
        for r_i, r_vals in enumerate(all_rows[1:], start=2):
            r_pan = r_vals[pan_idx].strip().upper() if len(r_vals) > pan_idx else ""
            r_ay = r_vals[ay_idx].strip() if len(r_vals) > ay_idx else ""
            if r_pan == pan and r_ay == str(row_dict.get("AY", "")).strip():
                target_row_num = r_i
                break

        if target_row_num:
            ws.update(f"A{target_row_num}", [row_values])
            return True, f"Google Sheet (ITR_Clients) row {target_row_num} updated for {pan} (AY {row_dict.get('AY')})."
        ws.append_row(row_values)
        return True, f"Google Sheet (ITR_Clients) mein naya record save ho gaya: {pan} (AY {row_dict.get('AY')})."
    except Exception as e:
        return False, f"Google Sheet save error: {e}"


# ==============================================================================
# 3. INDIAN INCOME TAX COMPUTATION ENGINE (OLD vs NEW REGIME)
# ==============================================================================
def _calc_slab_tax(income, slabs):
    tax = 0.0
    prev_limit = 0.0
    for limit, rate in slabs:
        if income <= prev_limit:
            break
        taxable_in_slab = min(income, limit) - prev_limit
        tax += taxable_in_slab * rate
        prev_limit = limit
    return tax


def _calc_surcharge(total_income, base_tax, regime):
    if total_income <= 5000000:
        return 0.0
    if total_income <= 10000000:
        rate = 0.10
    elif total_income <= 20000000:
        rate = 0.15
    elif total_income <= 50000000:
        rate = 0.25
    else:
        rate = 0.25 if regime == "New Regime" else 0.37
    return round(base_tax * rate, 2)


def compute_tax_comparison(
    ay,
    gross_salary,
    biz_profit,
    stcg_111a,
    ltcg_112a,
    savings_int,
    fd_int,
    dividend,
    ded_80c,
    ded_80d,
    tds_paid,
    adv_tax,
    sat_tax,
    int_234=0.0,
):
    other_src = savings_int + fd_int + dividend
    stcg_tax = max(0.0, stcg_111a) * 0.20
    ltcg_tax = max(0.0, ltcg_112a - 125000.0) * 0.125
    special_tax = stcg_tax + ltcg_tax

    # --- NEW REGIME ---
    std_ded_new = min(75000.0, gross_salary) if gross_salary > 0 else 0.0
    net_sal_new = max(0.0, gross_salary - std_ded_new)
    normal_inc_new = net_sal_new + biz_profit + other_src
    total_inc_new = round((normal_inc_new + stcg_111a + ltcg_112a) / 10.0) * 10.0

    if str(ay).startswith("2025"):
        new_slabs = [
            (300000, 0.0),
            (700000, 0.05),
            (1000000, 0.10),
            (1200000, 0.15),
            (1500000, 0.20),
            (float("inf"), 0.30),
        ]
        rebate_limit_new, rebate_cap_new = 700000.0, 25000.0
    else:
        # AY 2026-27 (FY 2025-26) Finance Act 2025 slabs
        new_slabs = [
            (400000, 0.0),
            (800000, 0.05),
            (1200000, 0.10),
            (1600000, 0.15),
            (2000000, 0.20),
            (2400000, 0.25),
            (float("inf"), 0.30),
        ]
        rebate_limit_new, rebate_cap_new = 1200000.0, 60000.0

    slab_tax_new = _calc_slab_tax(normal_inc_new, new_slabs)
    rebate_new = min(slab_tax_new, rebate_cap_new) if normal_inc_new <= rebate_limit_new else 0.0
    tax_after_rebate_new = max(0.0, slab_tax_new - rebate_new) + special_tax
    surcharge_new = _calc_surcharge(total_inc_new, tax_after_rebate_new, "New Regime")
    cess_new = round((tax_after_rebate_new + surcharge_new) * 0.04, 2)
    gross_tax_new = round(tax_after_rebate_new + surcharge_new + cess_new + int_234, 2)

    # --- OLD REGIME ---
    std_ded_old = min(50000.0, gross_salary) if gross_salary > 0 else 0.0
    net_sal_old = max(0.0, gross_salary - std_ded_old)
    ded_80tta = min(10000.0, max(0.0, savings_int))
    total_ded_old = min(150000.0, max(0.0, ded_80c)) + max(0.0, ded_80d) + ded_80tta
    normal_inc_old = max(0.0, net_sal_old + biz_profit + other_src - total_ded_old)
    total_inc_old = round((normal_inc_old + stcg_111a + ltcg_112a) / 10.0) * 10.0

    old_slabs = [
        (250000, 0.0),
        (500000, 0.05),
        (1000000, 0.20),
        (float("inf"), 0.30),
    ]
    slab_tax_old = _calc_slab_tax(normal_inc_old, old_slabs)
    rebate_old = min(slab_tax_old, 12500.0) if total_inc_old <= 500000.0 else 0.0
    tax_after_rebate_old = max(0.0, slab_tax_old - rebate_old) + special_tax
    surcharge_old = _calc_surcharge(total_inc_old, tax_after_rebate_old, "Old Regime")
    cess_old = round((tax_after_rebate_old + surcharge_old) * 0.04, 2)
    gross_tax_old = round(tax_after_rebate_old + surcharge_old + cess_old + int_234, 2)

    taxes_paid = tds_paid + adv_tax + sat_tax
    net_payable_new = round(gross_tax_new - taxes_paid, 2)
    net_payable_old = round(gross_tax_old - taxes_paid, 2)

    best_regime = "New Regime" if gross_tax_new <= gross_tax_old else "Old Regime"
    best_total_inc = total_inc_new if best_regime == "New Regime" else total_inc_old
    best_gross_tax = gross_tax_new if best_regime == "New Regime" else gross_tax_old
    best_net_payable = net_payable_new if best_regime == "New Regime" else net_payable_old
    best_surcharge = surcharge_new if best_regime == "New Regime" else surcharge_old
    best_ded = 0.0 if best_regime == "New Regime" else total_ded_old

    return {
        "new": {
            "total_income": total_inc_new,
            "deductions": std_ded_new,
            "slab_tax": round(slab_tax_new, 2),
            "special_tax": round(special_tax, 2),
            "rebate_87a": round(rebate_new, 2),
            "surcharge": surcharge_new,
            "cess": cess_new,
            "gross_tax": gross_tax_new,
            "net_payable": net_payable_new,
        },
        "old": {
            "total_income": total_inc_old,
            "deductions": round(total_ded_old + std_ded_old, 2),
            "slab_tax": round(slab_tax_old, 2),
            "special_tax": round(special_tax, 2),
            "rebate_87a": round(rebate_old, 2),
            "surcharge": surcharge_old,
            "cess": cess_old,
            "gross_tax": gross_tax_old,
            "net_payable": net_payable_old,
        },
        "taxes_paid": round(taxes_paid, 2),
        "best_regime": best_regime,
        "best_total_income": best_total_inc,
        "best_gross_tax": best_gross_tax,
        "best_net_payable": best_net_payable,
        "best_surcharge": best_surcharge,
        "best_deductions": round(best_ded, 2),
    }


def _fmt_inr(val, decimals=0):
    """Formats numbers in Indian numbering system (e.g., 18,82,057 or 18,82,057.00)."""
    try:
        v = float(val or 0.0)
    except Exception:
        v = 0.0
    neg = v < 0
    v = abs(v)
    if decimals > 0:
        s = f"{v:.{decimals}f}"
        int_part, dec_part = s.split(".")
    else:
        int_part, dec_part = f"{round(v)}", ""

    if len(int_part) > 3:
        last3 = int_part[-3:]
        rest = int_part[:-3]
        parts = []
        while len(rest) > 2:
            parts.append(rest[-2:])
            rest = rest[:-2]
        if rest:
            parts.append(rest)
        formatted = ",".join(reversed(parts)) + "," + last3
    else:
        formatted = int_part

    if dec_part:
        formatted = f"{formatted}.{dec_part}"
    return f"-{formatted}" if neg else formatted


def generate_computation_document(profile, comp, bs_totals):
    """Generates a professional CompuTax-style Computation PDF using ReportLab Platypus."""
    ay_str = str(profile.get("ay") or "2026-27")
    try:
        fy_end_yr = int(ay_str.split("-")[0])
        year_ended = f"31.03.{fy_end_yr}"
    except Exception:
        year_ended = "31.03.2026"

    best_reg = comp.get("best_regime", "New Regime")
    is_new = best_reg == "New Regime"
    active = comp["new"] if is_new else comp["old"]
    alt = comp["old"] if is_new else comp["new"]
    alt_name = "Old Regime" if is_new else "New Regime"
    regime_title = (
        "Computation of Total Income [As per Section 115BAC (New Tax Regime)]"
        if is_new
        else "Computation of Total Income [As per Old Tax Regime]"
    )

    today_str = datetime.now().strftime("%d.%m.%Y")
    name_upper = (profile.get("name") or "ASSESSEE").upper()
    pan_upper = (profile.get("pan") or "").upper()

    # Try ReportLab Platypus for professional CA-grade PDF
    try:
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
        from reportlab.lib.units import mm
        from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

        buf = io.BytesIO()
        doc = SimpleDocTemplate(
            buf,
            pagesize=A4,
            leftMargin=12 * mm,
            rightMargin=12 * mm,
            topMargin=12 * mm,
            bottomMargin=14 * mm,
        )

        styles = getSampleStyleSheet()
        title_style = ParagraphStyle(
            "TitleBox",
            parent=styles["Normal"],
            fontName="Helvetica-Bold",
            fontSize=12.5,
            textColor=colors.HexColor("#1B365D"),
            alignment=1,
            spaceAfter=2,
        )
        sub_style = ParagraphStyle(
            "SubBox",
            parent=styles["Normal"],
            fontName="Helvetica-Bold",
            fontSize=9,
            textColor=colors.HexColor("#334155"),
            alignment=1,
            spaceAfter=6,
        )
        sec_style = ParagraphStyle(
            "SecHead",
            parent=styles["Normal"],
            fontName="Helvetica-Bold",
            fontSize=9.5,
            textColor=colors.white,
        )
        cell_lbl = ParagraphStyle("CellLbl", parent=styles["Normal"], fontName="Helvetica-Bold", fontSize=8, leading=10)
        cell_val = ParagraphStyle("CellVal", parent=styles["Normal"], fontName="Helvetica", fontSize=8, leading=10)
        cell_val_r = ParagraphStyle("CellValR", parent=styles["Normal"], fontName="Helvetica", fontSize=8.5, leading=10, alignment=2)
        cell_bold_r = ParagraphStyle("CellBoldR", parent=styles["Normal"], fontName="Helvetica-Bold", fontSize=8.5, leading=10, alignment=2)
        note_style = ParagraphStyle("NoteStyle", parent=styles["Normal"], fontName="Helvetica-Oblique", fontSize=8, textColor=colors.HexColor("#334155"), leading=11)

        story = []

        # --- TOP BANNER ---
        story.append(Paragraph(name_upper, title_style))
        story.append(Paragraph(f"STATEMENT OF COMPUTATION OF TOTAL INCOME — A.Y. {ay_str} (Year Ended {year_ended})", sub_style))

        # --- ASSESSEE PROFILE GRID (CompuTax Style) ---
        prof_rows = [
            [
                Paragraph("Name of Assessee", cell_lbl),
                Paragraph(name_upper, cell_val),
                Paragraph("Assessment Year", cell_lbl),
                Paragraph(ay_str, cell_val),
            ],
            [
                Paragraph("PAN", cell_lbl),
                Paragraph(pan_upper, cell_val),
                Paragraph("Year Ended", cell_lbl),
                Paragraph(year_ended, cell_val),
            ],
            [
                Paragraph("Date of Birth", cell_lbl),
                Paragraph(str(profile.get("dob") or "-"), cell_val),
                Paragraph("ITR Form", cell_lbl),
                Paragraph(str(profile.get("itr_form") or "ITR-4 (Sugam)"), cell_val),
            ],
            [
                Paragraph("Status / Residential", cell_lbl),
                Paragraph("Individual / Resident", cell_val),
                Paragraph("Filing Section", cell_lbl),
                Paragraph(str(profile.get("filing_sec") or "139(1)"), cell_val),
            ],
            [
                Paragraph("Mobile No.", cell_lbl),
                Paragraph(str(profile.get("mobile") or "-"), cell_val),
                Paragraph("Ack. No. / Date", cell_lbl),
                Paragraph(
                    f"{profile.get('ack_no') or '-'} ({profile.get('filing_date') or '-'})",
                    cell_val,
                ),
            ],
            [
                Paragraph("E-Mail", cell_lbl),
                Paragraph(str(profile.get("email") or "-"), cell_val),
                Paragraph("Filing Status", cell_lbl),
                Paragraph(str(profile.get("status") or "Computed"), cell_val),
            ],
            [
                Paragraph("Bank Details", cell_lbl),
                Paragraph(str(profile.get("bank") or "-"), cell_val),
                "",
                "",
            ],
            [
                Paragraph("Address", cell_lbl),
                Paragraph(str(profile.get("address") or "-"), cell_val),
                "",
                "",
            ],
        ]
        prof_tbl = Table(prof_rows, colWidths=[34 * mm, 66 * mm, 34 * mm, 52 * mm])
        prof_tbl.setStyle(
            TableStyle(
                [
                    ("BOX", (0, 0), (-1, -1), 0.8, colors.HexColor("#1B365D")),
                    ("INNERGRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#CBD5E1")),
                    ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#F1F5F9")),
                    ("BACKGROUND", (2, 0), (2, 5), colors.HexColor("#F1F5F9")),
                    ("SPAN", (1, 6), (3, 6)),
                    ("SPAN", (1, 7), (3, 7)),
                    ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                    ("TOPPADDING", (0, 0), (-1, -1), 3),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                    ("LEFTPADDING", (0, 0), (-1, -1), 5),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 5),
                ]
            )
        )
        story.append(prof_tbl)
        story.append(Spacer(1, 5 * mm))

        # --- SECTION HEADER BAR ---
        sec_bar = Table([[Paragraph(regime_title, sec_style)]], colWidths=[186 * mm])
        sec_bar.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#1B365D")),
                    ("TOPPADDING", (0, 0), (-1, -1), 4),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                    ("LEFTPADDING", (0, 0), (-1, -1), 6),
                ]
            )
        )
        story.append(sec_bar)

        # --- COMPUTATION OF TOTAL INCOME TABLE ---
        sal = float(profile.get("salary") or 0.0)
        biz = float(profile.get("biz_profit") or 0.0)
        stcg = float(profile.get("stcg") or 0.0)
        ltcg = float(profile.get("ltcg") or 0.0)
        sav = float(profile.get("sav_int") or 0.0)
        fdi = float(profile.get("fd_int") or 0.0)
        div = float(profile.get("div") or 0.0)
        oth_tot = sav + fdi + div
        cg_tot = stcg + ltcg
        std_ded = min(75000.0, sal) if (is_new and sal > 0) else (min(50000.0, sal) if sal > 0 else 0.0)
        net_sal = max(0.0, sal - std_ded)
        gti = net_sal + biz + cg_tot + oth_tot
        ch6a = 0.0 if is_new else max(0.0, active["deductions"] - std_ded)

        comp_rows = [
            [Paragraph("Particulars", cell_lbl), Paragraph("Amount (Rs.)", cell_bold_r), Paragraph("Total (Rs.)", cell_bold_r)]
        ]
        if sal > 0:
            comp_rows.append([Paragraph("Income from Salaries (Gross)", cell_val), Paragraph(_fmt_inr(sal), cell_val_r), ""])
            comp_rows.append([Paragraph("Less: Standard Deduction u/s 16(ia)", cell_val), Paragraph(f"({_fmt_inr(std_ded)})", cell_val_r), Paragraph(_fmt_inr(net_sal), cell_val_r)])
        if biz > 0 or (float(profile.get("turn_dig") or 0) + float(profile.get("turn_cash") or 0)) > 0:
            comp_rows.append([Paragraph(f"Income from Business & Profession ({profile.get('biz_mode')})", cell_lbl), "", Paragraph(_fmt_inr(biz), cell_bold_r)])
        if cg_tot > 0:
            if stcg > 0:
                comp_rows.append([Paragraph("Short Term Capital Gains u/s 111A (@ 20%)", cell_val), Paragraph(_fmt_inr(stcg), cell_val_r), ""])
            if ltcg > 0:
                comp_rows.append([Paragraph("Long Term Capital Gains u/s 112A (@ 12.5% > 1.25L)", cell_val), Paragraph(_fmt_inr(ltcg), cell_val_r), ""])
            comp_rows.append([Paragraph("Total Capital Gains", cell_lbl), "", Paragraph(_fmt_inr(cg_tot), cell_bold_r)])
        if oth_tot > 0:
            if sav > 0:
                comp_rows.append([Paragraph("Interest from Savings Bank A/c", cell_val), Paragraph(_fmt_inr(sav), cell_val_r), ""])
            if fdi > 0:
                comp_rows.append([Paragraph("Interest from Fixed Deposits / Others", cell_val), Paragraph(_fmt_inr(fdi), cell_val_r), ""])
            if div > 0:
                comp_rows.append([Paragraph("Dividend Income", cell_val), Paragraph(_fmt_inr(div), cell_val_r), ""])
            comp_rows.append([Paragraph("Total Income from Other Sources", cell_lbl), "", Paragraph(_fmt_inr(oth_tot), cell_bold_r)])

        comp_rows.append([Paragraph("Gross Total Income", cell_lbl), "", Paragraph(_fmt_inr(gti), cell_bold_r)])
        ded_label = (
            "Less: Deductions under Chapter VI-A (Opted New Regime u/s 115BAC - Not Allowed)"
            if is_new
            else "Less: Deductions under Chapter VI-A (80C / 80D / 80TTA)"
        )
        comp_rows.append([Paragraph(ded_label, cell_val), "", Paragraph(_fmt_inr(ch6a), cell_val_r)])
        comp_rows.append([Paragraph("Total Taxable Income (Rounded off u/s 288A)", cell_lbl), "", Paragraph(_fmt_inr(active["total_income"]), cell_bold_r)])

        # Tax Calculation Rows
        comp_rows.append([Paragraph("Tax on Total Income (Slab + Special Rate)", cell_val), "", Paragraph(_fmt_inr(active["slab_tax"] + active["special_tax"]), cell_val_r)])
        if active["rebate_87a"] > 0:
            comp_rows.append([Paragraph("Less: Rebate u/s 87A", cell_val), "", Paragraph(f"({_fmt_inr(active['rebate_87a'])})", cell_val_r)])
        if active["surcharge"] > 0:
            comp_rows.append([Paragraph("Add: Surcharge", cell_val), "", Paragraph(_fmt_inr(active["surcharge"]), cell_val_r)])
        comp_rows.append([Paragraph("Add: Health & Education Cess @ 4%", cell_val), "", Paragraph(_fmt_inr(active["cess"]), cell_val_r)])
        comp_rows.append([Paragraph("Total Tax Liability (incl. Interest/Fee if any)", cell_lbl), "", Paragraph(_fmt_inr(active["gross_tax"]), cell_bold_r)])
        comp_rows.append([Paragraph("Less: Taxes Paid (TDS + Advance Tax + Self-Assessment Tax)", cell_val), "", Paragraph(_fmt_inr(comp["taxes_paid"]), cell_val_r)])
        comp_rows.append([Paragraph("Net Tax Payable / (-Refundable)", cell_lbl), "", Paragraph(_fmt_inr(active["net_payable"], 2), cell_bold_r)])

        comp_tbl = Table(comp_rows, colWidths=[122 * mm, 32 * mm, 32 * mm])
        comp_tbl.setStyle(
            TableStyle(
                [
                    ("BOX", (0, 0), (-1, -1), 0.7, colors.HexColor("#1B365D")),
                    ("INNERGRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#CBD5E1")),
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#E2E8F0")),
                    ("BACKGROUND", (0, -1), (-1, -1), colors.HexColor("#EFF6FF")),
                    ("TOPPADDING", (0, 0), (-1, -1), 3.2),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 3.2),
                    ("LEFTPADDING", (0, 0), (-1, -1), 5),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 5),
                ]
            )
        )
        story.append(comp_tbl)
        story.append(Spacer(1, 2.5 * mm))

        diff_reg = round(alt["gross_tax"] - active["gross_tax"], 2)
        story.append(
            Paragraph(
                f"Note: Alternate ({alt_name}) Total Income = Rs. {_fmt_inr(alt['total_income'])} | "
                f"Total Tax Liability = Rs. {_fmt_inr(alt['gross_tax'])} (Tax Saving in {best_reg}: Rs. {_fmt_inr(abs(diff_reg))})",
                note_style,
            )
        )
        story.append(Spacer(1, 4 * mm))

        # --- 44AD BUSINESS TURNOVER & PROFIT TABLE (IF APPLICABLE) ---
        t_dig = float(profile.get("turn_dig") or 0.0)
        t_cash = float(profile.get("turn_cash") or 0.0)
        t_tot = t_dig + t_cash
        if t_tot > 0:
            biz_bar = Table([[Paragraph("Income Declared u/s 44AD — Income From Business", sec_style)]], colWidths=[186 * mm])
            biz_bar.setStyle(
                TableStyle(
                    [
                        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#334155")),
                        ("TOPPADDING", (0, 0), (-1, -1), 3.5),
                        ("BOTTOMPADDING", (0, 0), (-1, -1), 3.5),
                        ("LEFTPADDING", (0, 0), (-1, -1), 6),
                    ]
                )
            )
            story.append(biz_bar)

            net_pct = (biz / t_tot * 100.0) if t_tot > 0 else 0.0
            b_rows = [
                [Paragraph("Gross Receipts / Turnover (Digital / Banking Mode)", cell_val), Paragraph(_fmt_inr(t_dig, 2), cell_val_r), Paragraph("Min 6.00%", cell_val_r)],
                [Paragraph("Gross Receipts / Turnover (Cash Mode)", cell_val), Paragraph(_fmt_inr(t_cash, 2), cell_val_r), Paragraph("Min 8.00%", cell_val_r)],
                [Paragraph("Gross Receipts / Turnover (Total)", cell_lbl), Paragraph(_fmt_inr(t_tot, 2), cell_bold_r), Paragraph("100.00%", cell_bold_r)],
                [Paragraph("Net Profit Declared u/s 44AD", cell_lbl), Paragraph(_fmt_inr(biz, 2), cell_bold_r), Paragraph(f"{net_pct:.2f}%", cell_bold_r)],
            ]
            b_tbl = Table(b_rows, colWidths=[122 * mm, 38 * mm, 26 * mm])
            b_tbl.setStyle(
                TableStyle(
                    [
                        ("BOX", (0, 0), (-1, -1), 0.7, colors.HexColor("#334155")),
                        ("INNERGRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#CBD5E1")),
                        ("BACKGROUND", (0, -1), (-1, -1), colors.HexColor("#F8FAFC")),
                        ("TOPPADDING", (0, 0), (-1, -1), 3),
                        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                        ("LEFTPADDING", (0, 0), (-1, -1), 5),
                        ("RIGHTPADDING", (0, 0), (-1, -1), 5),
                    ]
                )
            )
            story.append(b_tbl)
            story.append(Spacer(1, 4 * mm))

        # --- BALANCE SHEET SUMMARY (IF NON-ZERO) ---
        if (bs_totals.get("liabilities", 0) + bs_totals.get("assets", 0)) > 0:
            bs_bar = Table([[Paragraph("Financial Particulars of Business (Balance Sheet Summary)", sec_style)]], colWidths=[186 * mm])
            bs_bar.setStyle(
                TableStyle(
                    [
                        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#334155")),
                        ("TOPPADDING", (0, 0), (-1, -1), 3.5),
                        ("BOTTOMPADDING", (0, 0), (-1, -1), 3.5),
                        ("LEFTPADDING", (0, 0), (-1, -1), 6),
                    ]
                )
            )
            story.append(bs_bar)
            bs_rows = [
                [
                    Paragraph("Total Capital & Liabilities", cell_lbl),
                    Paragraph(f"Rs. {_fmt_inr(bs_totals['liabilities'], 2)}", cell_bold_r),
                    Paragraph("Total Assets", cell_lbl),
                    Paragraph(f"Rs. {_fmt_inr(bs_totals['assets'], 2)}", cell_bold_r),
                ]
            ]
            bs_tbl = Table(bs_rows, colWidths=[50 * mm, 43 * mm, 50 * mm, 43 * mm])
            bs_tbl.setStyle(
                TableStyle(
                    [
                        ("BOX", (0, 0), (-1, -1), 0.7, colors.HexColor("#334155")),
                        ("INNERGRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#CBD5E1")),
                        ("TOPPADDING", (0, 0), (-1, -1), 3.5),
                        ("BOTTOMPADDING", (0, 0), (-1, -1), 3.5),
                        ("LEFTPADDING", (0, 0), (-1, -1), 5),
                        ("RIGHTPADDING", (0, 0), (-1, -1), 5),
                    ]
                )
            )
            story.append(bs_tbl)
            story.append(Spacer(1, 6 * mm))

        # --- SIGNATURE & FOOTER ---
        sig_rows = [
            [
                Paragraph(f"Date: {today_str}", cell_val),
                Paragraph(f"TaxOne Pro Computation [{name_upper}]", ParagraphStyle("Ctr", parent=cell_val, alignment=1)),
                Paragraph("Signature", ParagraphStyle("Rgt", parent=cell_lbl, alignment=2)),
            ],
            [
                "",
                "",
                Paragraph(f"({name_upper})", ParagraphStyle("Rgt2", parent=cell_val, alignment=2)),
            ],
        ]
        sig_tbl = Table(sig_rows, colWidths=[50 * mm, 86 * mm, 50 * mm])
        sig_tbl.setStyle(
            TableStyle(
                [
                    ("LINEABOVE", (0, 0), (-1, 0), 0.5, colors.HexColor("#94A3B8")),
                    ("TOPPADDING", (0, 0), (-1, -1), 6),
                ]
            )
        )
        story.append(sig_tbl)

        doc.build(story)
        return buf.getvalue(), "pdf"
    except Exception:
        pass

    # Styled HTML fallback (if reportlab is not installed)
    html = f"""<html><head><meta charset='utf-8'><title>Computation - {name_upper}</title>
    <style>
      body{{font-family:Arial,sans-serif;padding:24px;color:#1e293b;}}
      h2{{text-align:center;color:#1b365d;margin-bottom:4px;}}
      table{{width:100%;border-collapse:collapse;margin-bottom:14px;font-size:13px;}}
      th,td{{border:1px solid #cbd5e1;padding:6px 8px;}}
      th{{background:#1b365d;color:#fff;text-align:left;}}
      .r{{text-align:right;}}
    </style></head><body>
    <h2>{name_upper} — Computation of Total Income (A.Y. {ay_str})</h2>
    <table>
      <tr><td><b>PAN</b></td><td>{pan_upper}</td><td><b>ITR Form</b></td><td>{profile.get('itr_form')}</td></tr>
      <tr><td><b>Section</b></td><td>{profile.get('filing_sec')}</td><td><b>Ack No</b></td><td>{profile.get('ack_no')}</td></tr>
      <tr><td><b>Bank</b></td><td colspan='3'>{profile.get('bank')}</td></tr>
      <tr><td><b>Address</b></td><td colspan='3'>{profile.get('address')}</td></tr>
    </table>
    <table>
      <tr><th colspan='2'>{regime_title}</th></tr>
      <tr><td>Total Taxable Income</td><td class='r'><b>Rs. {_fmt_inr(active['total_income'])}</b></td></tr>
      <tr><td>Gross Tax Liability</td><td class='r'>Rs. {_fmt_inr(active['gross_tax'], 2)}</td></tr>
      <tr><td>Less: Taxes Paid</td><td class='r'>Rs. {_fmt_inr(comp['taxes_paid'], 2)}</td></tr>
      <tr><td><b>Net Tax Payable / (-Refundable)</b></td><td class='r'><b>Rs. {_fmt_inr(active['net_payable'], 2)}</b></td></tr>
    </table>
    </body></html>"""
    return html.encode("utf-8"), "html"


# ==============================================================================
# 4. SIDEBAR (MULTI-AI SETTINGS + GOOGLE SHEET TOOLS)
# ==============================================================================
with st.sidebar:
    st.markdown("### Google Sheet Setup")
    if st.button("Auto-Add Interest & Surcharge Columns", use_container_width=True):
        ok, msg = ensure_sheet_columns()
        if ok:
            st.success(msg)
        else:
            st.warning(msg)

    st.text_input(
        "ITR_Clients Sheet URL / ID (Optional)",
        key="custom_sheet_url",
        placeholder="Paste Google Sheet URL if not in secrets",
    )

    st.divider()
    st.markdown("### Multi-AI Settings")
    provider_names = list(PROVIDER_CONFIG.keys())
    selected_provider = st.selectbox("AI Provider", provider_names, key="ai_provider_sel")
    model_options = PROVIDER_CONFIG[selected_provider]["models"]
    selected_model = st.selectbox("AI Model", model_options, key="ai_model_sel")
    api_key_input = st.text_input("API Key", type="password", key="ai_api_key")
    custom_endpoint = st.text_input("Custom Endpoint URL (Optional)", key="ai_custom_url")


# ==============================================================================
# 5. MAIN TABS
# ==============================================================================
st.title("TaxOne Pro — Income Tax Auto-Fill, Computation & Archive")

tab1, tab2, tab3, tab4, tab5 = st.tabs(
    [
        "1. AI Auto-Fill, Broker P&L & ITR JSON",
        "2. CompuTax Entry & Live Comparison",
        "3. Balance Sheet & P&L",
        "4. Multi-Year History",
        "5. Download PDF & JSON",
    ]
)

# ------------------------------------------------------------------------------
# TAB 1: AI AUTO-FILL + BROKER P&L + DIRECT PORTAL ITR JSON UPLOADER
# ------------------------------------------------------------------------------
with tab1:
    col_a, col_b = st.columns(2)

    with col_a:
        st.subheader("A. AIS / TIS / 26AS / Bank Statement (Multi-AI)")
        ai_files = st.file_uploader(
            "PDF / Excel / CSV upload karein (Multiple files allowed)",
            type=["pdf", "xlsx", "xls", "csv", "png", "jpg", "jpeg"],
            accept_multiple_files=True,
            key="ai_doc_uploader",
        )
        if st.button("Extract Data with Selected AI", type="primary", use_container_width=True):
            with st.spinner(f"{selected_provider} ({selected_model}) se data extract ho raha hai..."):
                extracted, err = extract_tax_data_with_ai(
                    ai_files, selected_provider, api_key_input, selected_model, custom_endpoint
                )
                if err:
                    st.error(err)
                else:
                    st.session_state["ai_extracted"] = extracted
                    st.success("AI Extraction Complete! Neeche Bank/Cash calculator mein review karein.")

        with st.expander("100% Free Mode: Copy Prompt -> Paste JSON (No API Limit)"):
            st.code(EXTRACTION_PROMPT, language="text")
            pasted_json_text = st.text_area("AI se mila JSON yahan paste karein", height=160)
            if st.button("Load Pasted JSON"):
                try:
                    parsed_manual = parse_manual_ai_json(pasted_json_text)
                    st.session_state["ai_extracted"] = parsed_manual
                    st.success("Manual JSON load ho gaya! Neeche review karke Tab 2 mein fill karein.")
                except Exception as e:
                    st.error(f"JSON Parse Error: {e}")

    with col_b:
        st.subheader("B. Universal Broker Tax P&L (Upstox / Zerodha / Groww / Any)")
        broker_file = st.file_uploader(
            "Broker Tax P&L Excel / CSV upload karein (Zero AI Error - Pure Python)",
            type=["xlsx", "xls", "csv"],
            key="broker_pnl_uploader",
        )
        if broker_file is not None and st.button("Parse Broker Tax P&L", use_container_width=True):
            if broker_parser is not None:
                try:
                    parse_fn = (
                        getattr(broker_parser, "parse_broker_pnl", None)
                        or getattr(broker_parser, "parse_tax_pnl", None)
                        or getattr(broker_parser, "extract_broker_pnl", None)
                    )
                    if callable(parse_fn):
                        b_res = parse_fn(broker_file)
                        st.session_state["broker_parsed"] = b_res
                        st.success("Broker P&L parsed! Neeche Fill button se Tab 2 mein sync karein.")
                        st.json(b_res)
                    else:
                        st.warning("broker_parser.py mein parse function nahi mila.")
                except Exception as e:
                    st.error(f"Broker Parser Error: {e}")
            else:
                st.info("broker_parser.py repo mein nahi mila; STCG/LTCG seedha Tab 2 mein bhi daal sakte hain.")

    st.divider()

    # --- SECTION C: DIRECT PORTAL ITR JSON (ITR-1 TO ITR-7) ---
    st.subheader("C. Direct ITR JSON Auto-Fill & Compute (ITR-1, ITR-2, ITR-3, ITR-4, ITR-5/6/7)")
    if _JSON_PARSER_ERR:
        st.error(f"itr_json_parser.py load nahi hua: {_JSON_PARSER_ERR}")
    else:
        itr_json_file = st.file_uploader(
            "Income Tax Portal se download ki hui Filed/Draft ITR JSON upload karein",
            type=["json"],
            key="portal_itr_json_uploader",
        )
        c_opt1, c_opt2 = st.columns([2, 1])
        with c_opt1:
            auto_save_on_json = st.checkbox(
                "Valid PAN milne par ITR_Clients Google Sheet mein turant Auto-Save bhi karein",
                value=True,
                key="json_auto_save_chk",
            )
        with c_opt2:
            manual_ack_override = st.text_input(
                "Ack No (Optional — agar JSON mein na ho)",
                placeholder="e.g. 794378710311226",
                key="json_ack_override",
            )

        if itr_json_file is not None and st.button(
            "Auto-Fill Tab 2 & Tab 3 + Compute + Save", type="primary", use_container_width=True
        ):
            try:
                raw_json_str = itr_json_file.getvalue().decode("utf-8", errors="ignore")
                parsed = parse_uploaded_json_for_autofill(raw_json_str)

                # If filename looks like Ack No (12+ digits) and JSON has no AckNo, auto-pick it
                fname_digits = re.sub(r"\D", "", itr_json_file.name.rsplit(".", 1)[0])
                if manual_ack_override.strip():
                    parsed["meta"]["ack_no"] = manual_ack_override.strip()
                elif not parsed["meta"].get("ack_no") and len(fname_digits) >= 12:
                    parsed["meta"]["ack_no"] = fname_digits

                sf = parsed["session_fields"]
                meta = parsed["meta"]
                bs = parsed.get("balance_sheet") or {}

                comp_now = compute_tax_comparison(
                    ay=meta.get("assessment_year") or "2026-27",
                    gross_salary=sf.get("inp_salary", 0.0),
                    biz_profit=sf.get("inp_biz_profit", 0.0),
                    stcg_111a=sf.get("inp_stcg", 0.0),
                    ltcg_112a=sf.get("inp_ltcg", 0.0),
                    savings_int=sf.get("inp_sav_int", 0.0),
                    fd_int=sf.get("inp_fd_int", 0.0),
                    dividend=sf.get("inp_div", 0.0),
                    ded_80c=sf.get("inp_80c", 0.0),
                    ded_80d=sf.get("inp_80d", 0.0),
                    tds_paid=sf.get("inp_tds", 0.0),
                    adv_tax=sf.get("inp_adv", 0.0),
                    sat_tax=sf.get("inp_sat", 0.0),
                )
                st.session_state["last_computation"] = comp_now
                st.session_state["ai_extracted"] = parsed

                if auto_save_on_json:
                    row_base, row_err = build_sheet_archive_row(
                        parsed,
                        tax_payable=comp_now["best_net_payable"],
                        best_regime=comp_now["best_regime"],
                    )
                    if row_err:
                        st.warning(row_err)
                    else:
                        full_row = {
                            **row_base,
                            "Gross_Salary": sf.get("inp_salary", 0.0),
                            "Business_Turnover": sf.get("inp_turn_dig", 0.0) + sf.get("inp_turn_cash", 0.0),
                            "Business_Profit": sf.get("inp_biz_profit", 0.0),
                            "Capital_Gains": sf.get("inp_stcg", 0.0) + sf.get("inp_ltcg", 0.0),
                            "Other_Sources": sf.get("inp_sav_int", 0.0) + sf.get("inp_fd_int", 0.0) + sf.get("inp_div", 0.0),
                            "Deductions": comp_now["best_deductions"],
                            "Total_Income": meta.get("total_income") or comp_now["best_total_income"],
                            "Interest_234ABC": 0.0,
                            "Surcharge": comp_now["best_surcharge"],
                            "TDS_Paid": sf.get("inp_tds", 0.0),
                            "Advance_Self_Tax": sf.get("inp_adv", 0.0) + sf.get("inp_sat", 0.0),
                        }
                        ok_s, msg_s = save_client_to_sheet(full_row)
                        st.session_state["last_json_save_msg"] = (ok_s, msg_s)

                queue_autofill_to_session(
                    sf,
                    meta_dict=meta,
                    bs_dict=bs,
                    recommended_itr=parsed.get("recommended_itr"),
                )
                st.rerun()
            except Exception as e:
                st.error(f"ITR JSON Auto-Fill Error: {e}")

        if st.session_state.get("last_json_save_msg"):
            ok_s, msg_s = st.session_state.pop("last_json_save_msg")
            if ok_s:
                st.success(f"Auto-Fill complete! Tab 2 & Tab 3 bhar gaye hain. {msg_s}")
            else:
                st.warning(f"Tab 2 & Tab 3 bhar gaye, lekin sheet warning: {msg_s}")

    st.divider()

    # --- STEP 2: BANK + CASH TURNOVER & 44AD CALCULATOR ---
    st.subheader("Step 2: Bank + Cash Turnover & Custom % Profit Calculator (44AD)")
    ext = st.session_state.get("ai_extracted") or {}
    ext_inc = ext.get("income") if isinstance(ext.get("income"), dict) else {}
    ext_notes = ext.get("reconciliation_notes") or []

    if ext_notes:
        notes_str = "\n- ".join(str(n) for n in ext_notes)
        st.info("AI Reconciliation Notes:\n- " + notes_str)

    c1, c2, c3, c4 = st.columns(4)
    bank_tot = c1.number_input(
        "Bank Total Credits (Rs.)",
        value=float(ext_inc.get("bank_total_credits") or st.session_state["inp_turn_dig"] or 0.0),
        step=1000.0,
    )
    non_biz = c2.number_input(
        "Non-Business Credits (Self/Loan)",
        value=float(ext_inc.get("non_business_credits") or 0.0),
        step=1000.0,
    )
    cash_sales = c3.number_input(
        "Cash Sales / Turnover (Rs.)",
        value=float(st.session_state["inp_turn_cash"] or 0.0),
        step=1000.0,
    )
    net_dig_turn = max(0.0, bank_tot - non_biz)
    c4.metric("Net Digital Turnover", f"Rs. {net_dig_turn:,.0f}")

    p1, p2, p3 = st.columns(3)
    dig_pct = p1.number_input("Digital Profit % (Min 6%)", value=6.0, min_value=0.0, max_value=100.0, step=0.5)
    cash_pct = p2.number_input("Cash Profit % (Min 8%)", value=8.0, min_value=0.0, max_value=100.0, step=0.5)
    calc_44ad_profit = round((net_dig_turn * dig_pct / 100.0) + (cash_sales * cash_pct / 100.0), 2)
    p3.metric("Estimated 44AD Profit", f"Rs. {calc_44ad_profit:,.2f}")

    if st.button("Fill All Data into Tab 2 (CompuTax Entry)", use_container_width=True):
        prof = ext.get("profile") if isinstance(ext.get("profile"), dict) else {}
        ded = ext.get("deductions") if isinstance(ext.get("deductions"), dict) else {}
        tax = ext.get("taxes") if isinstance(ext.get("taxes"), dict) else {}
        brk = st.session_state.get("broker_parsed") or {}

        fields_to_push = {
            "inp_name": prof.get("name", st.session_state["inp_name"]),
            "inp_pan": str(prof.get("pan", st.session_state["inp_pan"])).upper(),
            "inp_dob": prof.get("dob", st.session_state["inp_dob"]),
            "inp_mobile": prof.get("mobile", st.session_state["inp_mobile"]),
            "inp_email": prof.get("email", st.session_state["inp_email"]),
            "inp_address": prof.get("address", st.session_state["inp_address"]),
            "inp_bank": prof.get("bank_details", st.session_state["inp_bank"]),
            "inp_salary": float(ext_inc.get("gross_salary") or st.session_state["inp_salary"] or 0.0),
            "inp_turn_dig": net_dig_turn,
            "inp_turn_cash": cash_sales,
            "inp_biz_profit": calc_44ad_profit,
            "inp_biz_mode": "44AD - Presumptive Business (6% / 8%)"
            if (net_dig_turn + cash_sales + calc_44ad_profit) > 0
            else "No Business Income",
            "inp_stcg": float(brk.get("stcg_111a") or ext_inc.get("stcg_111a") or st.session_state["inp_stcg"] or 0.0),
            "inp_ltcg": float(brk.get("ltcg_112a") or ext_inc.get("ltcg_112a") or st.session_state["inp_ltcg"] or 0.0),
            "inp_sav_int": float(ext_inc.get("savings_int") or st.session_state["inp_sav_int"] or 0.0),
            "inp_fd_int": float(ext_inc.get("fd_int") or st.session_state["inp_fd_int"] or 0.0),
            "inp_div": float(ext_inc.get("dividend") or st.session_state["inp_div"] or 0.0),
            "inp_80c": float(ded.get("ded_80c") or st.session_state["inp_80c"] or 0.0),
            "inp_80d": float(ded.get("ded_80d") or st.session_state["inp_80d"] or 0.0),
            "inp_tds": float(tax.get("tds_paid") or st.session_state["inp_tds"] or 0.0),
            "inp_adv": float(tax.get("advance_tax") or st.session_state["inp_adv"] or 0.0),
            "inp_sat": float(tax.get("self_asst_tax") or st.session_state["inp_sat"] or 0.0),
        }
        queue_autofill_to_session(fields_to_push, recommended_itr=ext.get("recommended_itr"))
        st.rerun()


# ------------------------------------------------------------------------------
# TAB 2: COMPUTAX ENTRY & LIVE COMPARISON
# ------------------------------------------------------------------------------
with tab2:
    clients_df, sheet_err = load_clients_df()
    party_options = ["-- New Client --"]
    if not clients_df.empty and "PAN" in clients_df.columns:
        unique_parties = clients_df.drop_duplicates(subset=["PAN"], keep="last")
        for _, r in unique_parties.iterrows():
            party_options.append(f"{r.get('Name', '')} ({r.get('PAN', '')})")

    sel_party = st.selectbox(
        "Select Party (Load Prev Year for Comparison)",
        party_options,
        key="selected_party_choice",
    )

    prev_year_record = None
    if sel_party != "-- New Client --" and not clients_df.empty:
        m_pan = re.search(r"\(([A-Z0-9]{10})\)", sel_party)
        if m_pan:
            loaded_pan = m_pan.group(1)
            sub_df = clients_df[clients_df["PAN"].astype(str).str.upper() == loaded_pan]
            if not sub_df.empty:
                prev_year_record = sub_df.iloc[-1].to_dict()
                # Safe guard: do NOT overwrite newly auto-filled AI/JSON data
                if (
                    loaded_pan
                    and not st.session_state.get("inp_pan")
                    and not st.session_state.get("autofill_applied")
                ):
                    queue_autofill_to_session(
                        {
                            "inp_pan": loaded_pan,
                            "inp_name": str(prev_year_record.get("Name", "")),
                        }
                    )
                    st.rerun()

    st.markdown("### Assessee Profile & Filing Metadata")
    p_c1, p_c2, p_c3, p_c4 = st.columns(4)
    p_c1.text_input("Assessee Name", key="inp_name")
    p_c2.text_input("PAN", key="inp_pan")
    p_c3.text_input("DOB (YYYY-MM-DD / DD/MM/YYYY)", key="inp_dob")
    p_c4.selectbox("Assessment Year (AY)", ["2026-27", "2025-26", "2027-28"], key="inp_ay")

    m_c1, m_c2, m_c3, m_c4 = st.columns(4)
    itr_choices = [
        "ITR-1 (Sahaj)",
        "ITR-2",
        "ITR-3",
        "ITR-4 (Sugam)",
        "ITR-5 (Firm/LLP)",
        "ITR-6 (Company)",
        "ITR-7 (Trust/Institution)",
    ]
    if st.session_state["inp_itr_form"] not in itr_choices:
        st.session_state["inp_itr_form"] = "ITR-4 (Sugam)"
    m_c1.selectbox("ITR Form", itr_choices, key="inp_itr_form")
    m_c2.text_input("Filing Section (e.g. 139(1), 139(4))", key="inp_filing_sec")
    m_c3.text_input("Acknowledgement No", key="inp_ack_no")
    m_c4.text_input("Filing Date / Status", key="inp_filing_date")

    b_c1, b_c2, b_c3 = st.columns(3)
    b_c1.text_input("Mobile", key="inp_mobile")
    b_c2.text_input("Email", key="inp_email")
    b_c3.text_input("Bank Details (Name, A/C, IFSC)", key="inp_bank")
    st.text_input("Address", key="inp_address")

    st.markdown("### Income Heads, Deductions & Taxes Paid")
    i_c1, i_c2, i_c3 = st.columns(3)
    with i_c1:
        st.number_input("Gross Salary (Rs.)", key="inp_salary", step=1000.0)
        biz_modes = [
            "No Business Income",
            "44AD - Presumptive Business (6% / 8%)",
            "Normal Business / P&L",
        ]
        if st.session_state["inp_biz_mode"] not in biz_modes:
            st.session_state["inp_biz_mode"] = "44AD - Presumptive Business (6% / 8%)"
        st.selectbox("Business Income Mode", biz_modes, key="inp_biz_mode")
        st.number_input("Digital / Bank Turnover (Rs.)", key="inp_turn_dig", step=1000.0)
        st.number_input("Cash Turnover (Rs.)", key="inp_turn_cash", step=1000.0)
        st.number_input("Net Business Profit (Rs.)", key="inp_biz_profit", step=1000.0)

    with i_c2:
        st.number_input("STCG u/s 111A (20%) (Rs.)", key="inp_stcg", step=500.0)
        st.number_input("LTCG u/s 112A (12.5% > 1.25L) (Rs.)", key="inp_ltcg", step=500.0)
        st.number_input("Savings Bank Interest (Rs.)", key="inp_sav_int", step=100.0)
        st.number_input("FD / Deposit Interest (Rs.)", key="inp_fd_int", step=100.0)
        st.number_input("Dividend Income (Rs.)", key="inp_div", step=100.0)

    with i_c3:
        st.number_input("Deduction u/s 80C (Old Regime) (Rs.)", key="inp_80c", step=1000.0)
        st.number_input("Deduction u/s 80D (Old Regime) (Rs.)", key="inp_80d", step=500.0)
        st.number_input("TDS Paid (Rs.)", key="inp_tds", step=500.0)
        st.number_input("Advance Tax Paid (Rs.)", key="inp_adv", step=500.0)
        st.number_input("Self-Assessment Tax Paid (Rs.)", key="inp_sat", step=500.0)
        st.number_input("Interest / Late Fee (234A/B/C/F) (Rs.)", key="inp_int_234", step=100.0)

    # --- LIVE TAX COMPARISON ---
    comp = compute_tax_comparison(
        ay=st.session_state["inp_ay"],
        gross_salary=st.session_state["inp_salary"],
        biz_profit=st.session_state["inp_biz_profit"],
        stcg_111a=st.session_state["inp_stcg"],
        ltcg_112a=st.session_state["inp_ltcg"],
        savings_int=st.session_state["inp_sav_int"],
        fd_int=st.session_state["inp_fd_int"],
        dividend=st.session_state["inp_div"],
        ded_80c=st.session_state["inp_80c"],
        ded_80d=st.session_state["inp_80d"],
        tds_paid=st.session_state["inp_tds"],
        adv_tax=st.session_state["inp_adv"],
        sat_tax=st.session_state["inp_sat"],
        int_234=st.session_state["inp_int_234"],
    )
    st.session_state["last_computation"] = comp

    st.markdown("### Live Tax Comparison (New vs Old Regime)")
    comp_df = pd.DataFrame(
        [
            {
                "Particulars": "Total Taxable Income",
                "New Regime (Rs.)": comp["new"]["total_income"],
                "Old Regime (Rs.)": comp["old"]["total_income"],
            },
            {
                "Particulars": "Total Deductions (incl. Std Ded)",
                "New Regime (Rs.)": comp["new"]["deductions"],
                "Old Regime (Rs.)": comp["old"]["deductions"],
            },
            {
                "Particulars": "Slab Tax + Special Rate Tax",
                "New Regime (Rs.)": comp["new"]["slab_tax"] + comp["new"]["special_tax"],
                "Old Regime (Rs.)": comp["old"]["slab_tax"] + comp["old"]["special_tax"],
            },
            {
                "Particulars": "Less: Rebate u/s 87A",
                "New Regime (Rs.)": -comp["new"]["rebate_87a"],
                "Old Regime (Rs.)": -comp["old"]["rebate_87a"],
            },
            {
                "Particulars": "Surcharge + 4% Cess",
                "New Regime (Rs.)": comp["new"]["surcharge"] + comp["new"]["cess"],
                "Old Regime (Rs.)": comp["old"]["surcharge"] + comp["old"]["cess"],
            },
            {
                "Particulars": "Gross Tax Liability (+ 234 Int/Fee)",
                "New Regime (Rs.)": comp["new"]["gross_tax"],
                "Old Regime (Rs.)": comp["old"]["gross_tax"],
            },
            {
                "Particulars": "Less: Taxes Paid (TDS + Adv + SAT)",
                "New Regime (Rs.)": -comp["taxes_paid"],
                "Old Regime (Rs.)": -comp["taxes_paid"],
            },
            {
                "Particulars": "Net Tax Payable / (-Refundable)",
                "New Regime (Rs.)": comp["new"]["net_payable"],
                "Old Regime (Rs.)": comp["old"]["net_payable"],
            },
        ]
    )
    st.dataframe(comp_df, use_container_width=True, hide_index=True)

    k1, k2, k3 = st.columns(3)
    k1.metric("Recommended Regime", comp["best_regime"])
    k2.metric("Total Taxable Income", f"Rs. {comp['best_total_income']:,.0f}")
    k3.metric("Net Tax Payable / (-Refund)", f"Rs. {comp['best_net_payable']:,.2f}")

    if prev_year_record:
        prev_inc = float(prev_year_record.get("Total_Income") or 0.0)
        chg_pct = ((comp["best_total_income"] - prev_inc) / prev_inc * 100.0) if prev_inc > 0 else 0.0
        st.info(
            f"Previous Record ({prev_year_record.get('AY', 'Prev')}): "
            f"Total Income Rs. {prev_inc:,.0f} | Current Change: {chg_pct:+.1f}%"
        )

    if st.button("Save to Sheet, Generate PDF & Prepare JSON", type="primary", use_container_width=True):
        bs_liab = (
            st.session_state["bs_capital"]
            + st.session_state["bs_secured_loans"]
            + st.session_state["bs_unsecured_loans"]
            + st.session_state["bs_advances"]
            + st.session_state["bs_sundry_creditors"]
            + st.session_state["bs_other_liabilities"]
        )
        bs_assets = (
            st.session_state["bs_fixed_assets"]
            + st.session_state["bs_investments"]
            + st.session_state["bs_inventories"]
            + st.session_state["bs_sundry_debtors"]
            + st.session_state["bs_bank_balance"]
            + st.session_state["bs_cash_in_hand"]
            + st.session_state["bs_loans_and_advances"]
            + st.session_state["bs_other_assets"]
        )
        profile_snap = {
            "name": st.session_state["inp_name"],
            "pan": st.session_state["inp_pan"].upper().strip(),
            "dob": st.session_state["inp_dob"],
            "mobile": st.session_state["inp_mobile"],
            "email": st.session_state["inp_email"],
            "address": st.session_state["inp_address"],
            "bank": st.session_state["inp_bank"],
            "ay": st.session_state["inp_ay"],
            "itr_form": st.session_state["inp_itr_form"],
            "filing_sec": st.session_state["inp_filing_sec"],
            "ack_no": st.session_state["inp_ack_no"],
            "filing_date": st.session_state["inp_filing_date"],
            "status": st.session_state["inp_status"],
            "salary": st.session_state["inp_salary"],
            "biz_mode": st.session_state["inp_biz_mode"],
            "turn_dig": st.session_state["inp_turn_dig"],
            "turn_cash": st.session_state["inp_turn_cash"],
            "biz_profit": st.session_state["inp_biz_profit"],
            "stcg": st.session_state["inp_stcg"],
            "ltcg": st.session_state["inp_ltcg"],
            "sav_int": st.session_state["inp_sav_int"],
            "fd_int": st.session_state["inp_fd_int"],
            "div": st.session_state["inp_div"],
        }

        doc_bytes, doc_ext = generate_computation_document(
            profile_snap, comp, {"liabilities": bs_liab, "assets": bs_assets}
        )
        st.session_state["last_pdf_bytes"] = doc_bytes
        st.session_state["last_pdf_ext"] = doc_ext

        sheet_row = {
            "PAN": profile_snap["pan"],
            "Name": profile_snap["name"],
            "AY": profile_snap["ay"],
            "ITR_Form": profile_snap["itr_form"],
            "Filing_Sec": profile_snap["filing_sec"],
            "Ack_No": profile_snap["ack_no"],
            "Filing_Date": profile_snap["filing_date"],
            "Gross_Salary": profile_snap["salary"],
            "Business_Turnover": profile_snap["turn_dig"] + profile_snap["turn_cash"],
            "Business_Profit": profile_snap["biz_profit"],
            "Capital_Gains": profile_snap["stcg"] + profile_snap["ltcg"],
            "Other_Sources": profile_snap["sav_int"] + profile_snap["fd_int"] + profile_snap["div"],
            "Deductions": comp["best_deductions"],
            "Total_Income": comp["best_total_income"],
            "Best_Regime": comp["best_regime"],
            "Tax_Payable": comp["best_net_payable"],
            "Interest_234ABC": st.session_state["inp_int_234"],
            "Surcharge": comp["best_surcharge"],
            "TDS_Paid": st.session_state["inp_tds"],
            "Advance_Self_Tax": st.session_state["inp_adv"] + st.session_state["inp_sat"],
            "Status": profile_snap["status"] or "Computed",
        }
        ok, msg = save_client_to_sheet(sheet_row)
        if ok:
            st.success(f"{msg} | Tab 5 mein Computation {doc_ext.upper()} & JSON download ke liye ready hai.")
        else:
            st.error(msg)


# ------------------------------------------------------------------------------
# TAB 3: BALANCE SHEET & P&L (AUTO-MAPPED FROM ITR JSON)
# ------------------------------------------------------------------------------
with tab3:
    st.subheader("Balance Sheet Particulars (ITR-4 44AD / Business Auto-Mapped)")
    bs_c1, bs_c2 = st.columns(2)
    with bs_c1:
        st.markdown("#### Capital & Liabilities")
        st.number_input("Proprietor / Partner Capital", key="bs_capital", step=1000.0)
        st.number_input("Secured Loans", key="bs_secured_loans", step=1000.0)
        st.number_input("Unsecured Loans", key="bs_unsecured_loans", step=1000.0)
        st.number_input("Advances", key="bs_advances", step=1000.0)
        st.number_input("Sundry Creditors", key="bs_sundry_creditors", step=1000.0)
        st.number_input("Other Current Liabilities", key="bs_other_liabilities", step=1000.0)
        tot_liab = (
            st.session_state["bs_capital"]
            + st.session_state["bs_secured_loans"]
            + st.session_state["bs_unsecured_loans"]
            + st.session_state["bs_advances"]
            + st.session_state["bs_sundry_creditors"]
            + st.session_state["bs_other_liabilities"]
        )
        st.metric("Total Capital & Liabilities", f"Rs. {tot_liab:,.2f}")

    with bs_c2:
        st.markdown("#### Assets")
        st.number_input("Fixed Assets", key="bs_fixed_assets", step=1000.0)
        st.number_input("Investments", key="bs_investments", step=1000.0)
        st.number_input("Inventories / Closing Stock", key="bs_inventories", step=1000.0)
        st.number_input("Sundry Debtors", key="bs_sundry_debtors", step=1000.0)
        st.number_input("Balance with Banks", key="bs_bank_balance", step=1000.0)
        st.number_input("Cash in Hand", key="bs_cash_in_hand", step=1000.0)
        st.number_input("Loans & Advances", key="bs_loans_and_advances", step=1000.0)
        st.number_input("Other Assets", key="bs_other_assets", step=1000.0)
        tot_assets = (
            st.session_state["bs_fixed_assets"]
            + st.session_state["bs_investments"]
            + st.session_state["bs_inventories"]
            + st.session_state["bs_sundry_debtors"]
            + st.session_state["bs_bank_balance"]
            + st.session_state["bs_cash_in_hand"]
            + st.session_state["bs_loans_and_advances"]
            + st.session_state["bs_other_assets"]
        )
        st.metric("Total Assets", f"Rs. {tot_assets:,.2f}")

    diff_bs = round(tot_liab - tot_assets, 2)
    if abs(diff_bs) < 1.0:
        st.success("Balance Sheet tallied (Difference: Rs. 0.00).")
    else:
        st.warning(f"Balance Sheet Difference (Liabilities - Assets): Rs. {diff_bs:,.2f}")


# ------------------------------------------------------------------------------
# TAB 4: MULTI-YEAR HISTORY (ITR_Clients ARCHIVE)
# ------------------------------------------------------------------------------
with tab4:
    st.subheader("Multi-Year Client History (ITR_Clients)")
    hist_df, hist_err = load_clients_df()
    if hist_err:
        st.caption(f"Note: {hist_err}")
    if hist_df.empty:
        st.info("Abhi koi saved record nahi hai. Tab 1 mein JSON upload karein ya Tab 2 se save karein.")
    else:
        pan_filter = st.text_input("Filter by PAN or Name", key="hist_search_pan").strip().upper()
        view_df = hist_df.copy()
        if pan_filter:
            mask = view_df["PAN"].astype(str).str.upper().str.contains(pan_filter, na=False) | view_df[
                "Name"
            ].astype(str).str.upper().str.contains(pan_filter, na=False)
            view_df = view_df[mask]
        st.dataframe(view_df, use_container_width=True, hide_index=True)
        st.download_button(
            "Download History CSV",
            data=view_df.to_csv(index=False).encode("utf-8"),
            file_name="ITR_Clients_History.csv",
            mime="text/csv",
        )


# ------------------------------------------------------------------------------
# TAB 5: DOWNLOAD COMPUTATION PDF & JSON BACKUP
# ------------------------------------------------------------------------------
with tab5:
    st.subheader("Download Computation & Client Backup JSON")
    pan_tag = st.session_state["inp_pan"].upper().strip() or "CLIENT"
    ay_tag = st.session_state["inp_ay"].replace("-", "_")

    if st.session_state.get("last_pdf_bytes"):
        ext_type = st.session_state.get("last_pdf_ext", "pdf")
        mime_type = "application/pdf" if ext_type == "pdf" else "text/html"
        st.download_button(
            f"Download Computation ({ext_type.upper()})",
            data=st.session_state["last_pdf_bytes"],
            file_name=f"Computation_{pan_tag}_AY_{ay_tag}.{ext_type}",
            mime=mime_type,
            type="primary",
        )
    else:
        st.info("Tab 2 mein 'Save to Sheet, Generate PDF & Prepare JSON' dabayein taaki Computation file ban sake.")

    backup_payload = {
        "profile": {k: st.session_state[k] for k in DEFAULT_INPUTS if k.startswith("inp_")},
        "balance_sheet": {k: st.session_state[k] for k in DEFAULT_INPUTS if k.startswith("bs_")},
        "computation": st.session_state.get("last_computation"),
    }
    st.download_button(
        "Download Complete Client Backup JSON",
        data=json.dumps(backup_payload, indent=2).encode("utf-8"),
        file_name=f"TaxOne_{pan_tag}_AY_{ay_tag}.json",
        mime="application/json",
    )
