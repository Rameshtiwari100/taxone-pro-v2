import streamlit as st
import pandas as pd
import gspread
from google.oauth2.service_account import Credentials
from datetime import datetime, date
from tax_engine import (
    DEFAULT_RULES,
    parse_sheet_rules,
    compute_tax_for_regime,
    generate_computax_pdf,
    fmt_inr,
    clean_num,
)
from itr_mapper import generate_itr_json, get_portal_mirror_steps
from ai_extractor import (
    EXTRACTION_PROMPT,
    PROVIDER_CONFIG,
    extract_tax_data_with_ai,
    parse_manual_ai_json,
)
from broker_parser import parse_broker_pnl_file

st.set_page_config(page_title="Income Tax Computation (CompuTax Style)", layout="wide")

SHEET_URL = "https://docs.google.com/spreadsheets/d/1__m6dwazI1kFu9E8e9imdaUIXVzRxkvU-20JSBaUbvU/edit?usp=sharing"


@st.cache_resource
def get_gsheet_client():
    if "gcp_service_account" not in st.secrets:
        return None
    scopes = [
        "https://www.googleapis.com/auth/spreadsheets",
        "https://www.googleapis.com/auth/drive",
    ]
    creds = Credentials.from_service_account_info(
        dict(st.secrets["gcp_service_account"]), scopes=scopes
    )
    return gspread.authorize(creds)


@st.cache_data(ttl=300)
def load_rules_and_clients():
    client = get_gsheet_client()
    if not client:
        return DEFAULT_RULES, pd.DataFrame(), False, None
    try:
        sh = client.open_by_url(SHEET_URL)
        ws_rules = sh.worksheet("Tax_Rules_Master")
        rules = parse_sheet_rules(ws_rules.get_all_records())
        ws_clients = sh.worksheet("ITR_Clients")
        clients_df = pd.DataFrame(ws_clients.get_all_records())
        if not clients_df.empty:
            clients_df.columns = [str(c).strip() for c in clients_df.columns]
        return rules, clients_df, True, None
    except Exception as e:
        return DEFAULT_RULES, pd.DataFrame(), False, str(e)


def save_client_to_sheet(row_dict):
    client = get_gsheet_client()
    if not client:
        return False, "Google Sheet connected nahi hai."
    try:
        ws = client.open_by_url(SHEET_URL).worksheet("ITR_Clients")
        headers = ws.row_values(1)
        if not headers:
            headers = list(row_dict.keys())
            ws.append_row(headers)
        row_values = [row_dict.get(h, "") for h in headers]
        ws.append_row(row_values)
        return True, "Client record Google Sheet (ITR_Clients) mein save ho gaya!"
    except Exception as e:
        return False, f"Save error: {e}"


def get_prev_year_record(df, pan_str, current_fy):
    if df.empty or not pan_str:
        return None
    pan_col = "PAN" if "PAN" in df.columns else None
    if not pan_col:
        return None
    sub = df[df[pan_col].astype(str).str.upper().str.strip() == pan_str.upper().strip()]
    if sub.empty:
        return None
    if "FY" in sub.columns:
        prev_sub = sub[sub["FY"].astype(str).str.strip() != str(current_fy).strip()]
        if not prev_sub.empty:
            return prev_sub.iloc[-1].to_dict()
    return sub.iloc[-1].to_dict()


def pct_change_str(curr, prev):
    c = clean_num(curr)
    p = clean_num(prev)
    if p == 0:
        return "New" if c > 0 else "-"
    diff_pct = ((c - p) / abs(p)) * 100.0
    sign = "+" if diff_pct > 0 else ""
    return f"{sign}{diff_pct:.1f}%"


def apply_autofill_to_session(af_dict):
    """Pushes AI / Broker / Cash-Bank calculated values directly into CompuTax Entry widgets."""
    for k, v in af_dict.items():
        st.session_state[k] = v


# --- SIDEBAR ---
rules_dict, clients_df, is_live, err_msg = load_rules_and_clients()
if err_msg:
    st.sidebar.warning(f"Sheet read error: {err_msg}")

if is_live:
    st.sidebar.success("Tax Rules: Google Sheet (Live)")
else:
    st.sidebar.info("Tax Rules: Built-in Default")

if st.sidebar.button("Refresh Sheet Data"):
    st.cache_data.clear()
    st.rerun()

if st.sidebar.button("Auto-Add Interest & Surcharge Columns"):
    client = get_gsheet_client()
    if not client:
        st.sidebar.error("Google Sheet connected nahi hai.")
    else:
        try:
            ws = client.open_by_url(SHEET_URL).worksheet("Tax_Rules_Master")
            all_vals = ws.get_all_values()
            if all_vals:
                headers = [h.strip() for h in all_vals[0]]
                new_cols = {
                    "Int_234A_Pct": "1.0",
                    "Int_234B_Pct": "1.0",
                    "Int_234C_Pct": "1.0",
                    "Fee_234F_Low": "1000",
                    "Fee_234F_High": "5000",
                    "Surcharge_JSON": "[[5000000, 0], [10000000, 10], [20000000, 15], [999999999, 25]]",
                }
                added = []
                for col_name, def_val in new_cols.items():
                    if col_name not in headers:
                        col_idx = len(headers) + 1
                        ws.update_cell(1, col_idx, col_name)
                        for r_idx in range(2, len(all_vals) + 1):
                            if any(cell.strip() for cell in all_vals[r_idx - 1]):
                                ws.update_cell(r_idx, col_idx, def_val)
                        headers.append(col_name)
                        added.append(col_name)
                if added:
                    st.cache_data.clear()
                    st.sidebar.success(f"Added: {', '.join(added)}")
                    st.rerun()
                else:
                    st.sidebar.info("Saare 6 columns pehle se sheet mein maujood hain!")
        except Exception as e:
            st.sidebar.error(f"Update error: {e}")

st.sidebar.markdown("---")
st.sidebar.markdown("### Multi-AI Settings")
ai_provider = st.sidebar.selectbox("AI Provider", list(PROVIDER_CONFIG.keys()))
ai_model = st.sidebar.selectbox("AI Model", PROVIDER_CONFIG[ai_provider]["models"])
default_key = ""
if ai_provider == "Google Gemini (AI Studio)" and "GEMINI_API_KEY" in st.secrets:
    default_key = st.secrets["GEMINI_API_KEY"]
elif ai_provider == "OpenAI (ChatGPT)" and "OPENAI_API_KEY" in st.secrets:
    default_key = st.secrets["OPENAI_API_KEY"]
ai_api_key = st.sidebar.text_input("API Key", value=default_key, type="password")

st.title("Income Tax Computation, AI Auto-Fill & ITD JSON Suite")

tab_ai, tab_comp, tab_bs, tab_hist, tab_json, tab_rec = st.tabs([
    "1. AI Auto-Fill, Broker P&L & Cash/Bank",
    "2. CompuTax Entry & Live Comparison",
    "3. Balance Sheet & P&L",
    "4. Multi-Year History",
    "5. ITD Portal View & JSON",
    "6. ITR Recommender"
])

# ==================== TAB 1: AI AUTO-FILL, BROKER P&L & CASH/BANK 44AD ====================
with tab_ai:
    st.subheader("Step 1: AI Auto-Fill (AIS / TIS / 26AS / Bank) & Universal Broker P&L")
    c_left, c_right = st.columns(2, gap="medium")

    with c_left:
        st.markdown("#### A. AIS / TIS / 26AS / Bank Statement (Multi-AI)")
        ai_files = st.file_uploader(
            "PDF / Excel / CSV upload karein (Multiple files allowed)",
            type=["pdf", "xlsx", "xls", "csv", "png", "jpg", "jpeg"],
            accept_multiple_files=True,
            key="ai_doc_uploader"
        )
        if st.button("Extract Data with Selected AI", type="primary", use_container_width=True):
            with st.spinner(f"{ai_provider} ({ai_model}) se data extract ho raha hai..."):
                parsed, err = extract_tax_data_with_ai(ai_files, ai_provider, ai_api_key, ai_model)
                if err:
                    st.error(err)
                else:
                    st.session_state["ai_extracted"] = parsed
                    st.success("AI Extraction Complete! Neeche Bank/Cash calculator mein review karein.")

        with st.expander("100% Free Mode: Copy Prompt -> Paste JSON (No API Limit)", expanded=False):
            st.caption("Agar kisi API ki limit khatam ho jaye, toh yeh prompt copy karke free ChatGPT/Gemini website par PDF ke saath bhejein aur mila hua JSON neeche paste karein:")
            st.code(EXTRACTION_PROMPT, language="text")
            pasted_json = st.text_area("Paste AI JSON Output Here", height=120, key="manual_ai_json")
            if st.button("Load Pasted JSON", use_container_width=True):
                try:
                    st.session_state["ai_extracted"] = parse_manual_ai_json(pasted_json)
                    st.success("Pasted JSON successfully load ho gaya!")
                except Exception as e:
                    st.error(str(e))

    with c_right:
        st.markdown("#### B. Universal Broker Tax P&L (Upstox / Zerodha / Groww / Any)")
        broker_file = st.file_uploader(
            "Broker Tax P&L Excel / CSV upload karein (Zero AI Error - Pure Python)",
            type=["xlsx", "xls", "csv"],
            key="broker_pnl_uploader"
        )
        if broker_file is not None:
            if st.button("Parse Broker Tax P&L", type="primary", use_container_width=True):
                b_res, b_err = parse_broker_pnl_file(broker_file)
                if b_err:
                    st.error(b_err)
                else:
                    st.session_state["broker_extracted"] = b_res
                    st.success(f"Parsed! Recommended Form: **{b_res['recommended_itr']}**")

        b_data = st.session_state.get("broker_extracted")
        if b_data:
            bm1, bm2, bm3 = st.columns(3)
            bm1.metric("Intraday P&L", f"Rs. {fmt_inr(b_data['intraday_pnl'])}")
            bm2.metric("F&O P&L", f"Rs. {fmt_inr(b_data['fno_pnl'])}")
            bm3.metric("Trading Turnover", f"Rs. {fmt_inr(b_data['total_trading_turnover'])}")
            bm4, bm5, bm6 = st.columns(3)
            bm4.metric("STCG (111A)", f"Rs. {fmt_inr(b_data['stcg_111a'])}")
            bm5.metric("LTCG (112A)", f"Rs. {fmt_inr(b_data['ltcg_112a'])}")
            bm6.metric("Brokerage/Charges", f"Rs. {fmt_inr(b_data['charges'])}")
            if b_data.get("sheet_logs"):
                with st.expander("Scanned Sheets Breakdown", expanded=False):
                    st.dataframe(pd.DataFrame(b_data["sheet_logs"]), use_container_width=True)

    # --- BANK + CASH TURNOVER & CUSTOM % PROFIT CALCULATOR (44AD) ---
    st.markdown("---")
    st.subheader("Step 2: Bank + Cash Turnover & Custom % Profit Calculator (44AD)")

    ai_res = st.session_state.get("ai_extracted") or {}
    ai_prof = ai_res.get("profile", {}) or {}
    ai_inc = ai_res.get("income", {}) or {}
    ai_ded = ai_res.get("deductions", {}) or {}
    ai_tax = ai_res.get("taxes", {}) or {}

    if ai_res.get("reconciliation_notes"):
        with st.expander("AI Reconciliation Notes & Alerts", expanded=True):
            for note in ai_res["reconciliation_notes"]:
                st.write(f"- {note}")

    cb1, cb2, cb3, cb4 = st.columns(4)
    bank_tot_cr = cb1.number_input(
        "Total Bank Credits (Rs.)",
        min_value=0.0,
        value=float(clean_num(ai_inc.get("bank_total_credits", 0))),
        step=10000.0
    )
    non_biz_cr = cb2.number_input(
        "Less: Non-Business / Contra / Loan",
        min_value=0.0,
        value=float(clean_num(ai_inc.get("non_business_credits", 0))),
        step=5000.0
    )
    net_bank_sales = max(0.0, bank_tot_cr - non_biz_cr)
    cb3.metric("Net Digital/Bank Sales", f"Rs. {fmt_inr(net_bank_sales)}")

    cash_sales = cb4.number_input(
        "Add: Cash Sales (Manual Entry)",
        min_value=0.0,
        value=0.0,
        step=10000.0
    )

    pc1, pc2, pc3, pc4 = st.columns(4)
    dig_pct = pc1.number_input("Digital Profit % (Min 6%)", min_value=6.0, max_value=100.0, value=6.0, step=0.5)
    cash_pct = pc2.number_input("Cash Profit % (Min 8%)", min_value=8.0, max_value=100.0, value=8.0, step=0.5)
    extra_profit = pc3.number_input("Add: Extra Profit Amount (Rs.)", min_value=0.0, value=0.0, step=1000.0)

    calc_dig_profit = round(net_bank_sales * (dig_pct / 100.0))
    calc_cash_profit = round(cash_sales * (cash_pct / 100.0))
    total_44ad_profit = calc_dig_profit + calc_cash_profit + extra_profit
    pc4.metric("Final 44AD Profit", f"Rs. {fmt_inr(total_44ad_profit)}")

    st.caption(
        f"Breakdown: Digital ({dig_pct}% of {fmt_inr(net_bank_sales)} = Rs. {fmt_inr(calc_dig_profit)}) + "
        f"Cash ({cash_pct}% of {fmt_inr(cash_sales)} = Rs. {fmt_inr(calc_cash_profit)}) + "
        f"Extra (Rs. {fmt_inr(extra_profit)}) = **Rs. {fmt_inr(total_44ad_profit)}**"
    )

    if st.button("Fill All Data into Tab 2 (CompuTax Entry)", type="primary", use_container_width=True):
        b_data = st.session_state.get("broker_extracted") or {}
        stcg_val = max(clean_num(ai_inc.get("stcg_111a", 0)), clean_num(b_data.get("stcg_111a", 0)))
        ltcg_val = max(clean_num(ai_inc.get("ltcg_112a", 0)), clean_num(b_data.get("ltcg_112a", 0)))
        div_val = max(clean_num(ai_inc.get("dividend", 0)), clean_num(b_data.get("dividend", 0)))

        # Decide final business profit & mode
        trading_biz = (abs(clean_num(b_data.get("intraday_pnl", 0))) > 0 or abs(clean_num(b_data.get("fno_pnl", 0))) > 0)
        if trading_biz:
            rec_form = "ITR-3"
            biz_mode_val = "Regular Books (Synced from Tab 3 P&L)"
            final_biz_profit = max(0.0, total_44ad_profit + clean_num(b_data.get("net_trading_profit", 0)))
        else:
            rec_form = ai_res.get("recommended_itr", "ITR-4 (Sugam)")
            if (stcg_val > 0 or ltcg_val > 125000) and (net_bank_sales + cash_sales) > 0:
                rec_form = "ITR-3"
            elif (stcg_val > 0 or ltcg_val > 125000):
                rec_form = "ITR-2"
            biz_mode_val = "44AD - Presumptive Business (6% / 8%)" if (net_bank_sales + cash_sales) > 0 else "No Business Income"
            final_biz_profit = float(total_44ad_profit)

        apply_autofill_to_session({
            "inp_name": str(ai_prof.get("name", "")),
            "inp_pan": str(ai_prof.get("pan", "")).upper(),
            "inp_dob": str(ai_prof.get("dob", "")),
            "inp_mobile": str(ai_prof.get("mobile", "")),
            "inp_email": str(ai_prof.get("email", "")),
            "inp_address": str(ai_prof.get("address", "")),
            "inp_bank": str(ai_prof.get("bank_details", "")),
            "inp_salary": float(clean_num(ai_inc.get("gross_salary", 0))),
            "inp_turn_dig": float(net_bank_sales),
            "inp_turn_cash": float(cash_sales),
            "inp_biz_profit": float(final_biz_profit),
            "inp_biz_mode": biz_mode_val,
            "inp_stcg": float(stcg_val),
            "inp_ltcg": float(ltcg_val),
            "inp_sav_int": float(clean_num(ai_inc.get("savings_int", 0))),
            "inp_fd_int": float(clean_num(ai_inc.get("fd_int", 0))),
            "inp_div": float(div_val),
            "inp_80c": float(clean_num(ai_ded.get("ded_80c", 0))),
            "inp_80d": float(clean_num(ai_ded.get("ded_80d", 0))),
            "inp_tds": float(clean_num(ai_tax.get("tds_paid", 0))),
            "inp_adv": float(clean_num(ai_tax.get("advance_tax", 0))),
            "inp_sat": float(clean_num(ai_tax.get("self_asst_tax", 0))),
            "recommended_itr": rec_form,
        })
        st.success("Data Tab 2 (CompuTax Entry) mein fill ho gaya hai! Ab Tab 2 kholkar review/edit karein.")

# ==================== TAB 3: BALANCE SHEET & P&L (AUTO FORMULAS) ====================
with tab_bs:
    st.subheader("Trading, Profit & Loss Account & Balance Sheet (Auto Formulas)")
    st.caption("Yahan bhara gaya data automatically CompuTax PDF, ITR-4 Financial Particulars aur ITR-3 JSON mein sync ho jayega.")

    pl_col, bs_col = st.columns(2)
    with pl_col:
        st.markdown("### Trading & Profit & Loss Account")
        sales = st.number_input("Sales / Gross Receipts (Rs.)", min_value=0.0, value=0.0, step=10000.0, key="bs_sales")
        closing_stock = st.number_input("Closing Stock / Inventories (Rs.)", min_value=0.0, value=0.0, step=5000.0, key="bs_cl_stk")
        opening_stock = st.number_input("Opening Stock (Rs.)", min_value=0.0, value=0.0, step=5000.0, key="bs_op_stk")
        purchases = st.number_input("Purchases (Rs.)", min_value=0.0, value=0.0, step=10000.0, key="bs_purch")
        direct_exp = st.number_input("Direct Expenses (Freight, Wages, Power)", min_value=0.0, value=0.0, step=1000.0, key="bs_dir_exp")

        gross_profit = (sales + closing_stock) - (opening_stock + purchases + direct_exp)
        st.info(f"**Auto Gross Profit:** Rs. {fmt_inr(gross_profit)}")

        other_biz_inc = st.number_input("Other Business Income (Commission, Discount)", min_value=0.0, value=0.0, step=1000.0, key="bs_oth_inc")
        indirect_exp = st.number_input("Indirect Expenses (Rent, Salary, Admin, Interest)", min_value=0.0, value=0.0, step=1000.0, key="bs_ind_exp")
        depreciation = st.number_input("Depreciation (As per IT Act)", min_value=0.0, value=0.0, step=1000.0, key="bs_dep")

        net_profit_pl = gross_profit + other_biz_inc - indirect_exp - depreciation
        st.success(f"**Auto Net Profit (P&L):** Rs. {fmt_inr(net_profit_pl)}")

    with bs_col:
        st.markdown("### Balance Sheet (As on 31st March)")
        st.markdown("**Sources of Funds (Liabilities)**")
        op_capital = st.number_input("Opening Capital (Rs.)", value=0.0, step=10000.0, key="bs_op_cap")
        drawings = st.number_input("Less: Drawings / Personal Withdrawals", min_value=0.0, value=0.0, step=5000.0, key="bs_draw")
        closing_capital = op_capital + net_profit_pl - drawings
        st.caption(f"Auto Closing Capital (Opening + Net Profit - Drawings): **Rs. {fmt_inr(closing_capital)}**")

        secured_loans = st.number_input("Secured Loans (Bank OD / CC / Term Loan)", min_value=0.0, value=0.0, step=10000.0, key="bs_sec_ln")
        unsecured_loans = st.number_input("Unsecured Loans (Family / Friends / NBFC)", min_value=0.0, value=0.0, step=10000.0, key="bs_unsec_ln")
        creditors = st.number_input("Sundry Creditors", min_value=0.0, value=0.0, step=5000.0, key="bs_cred")
        other_liab = st.number_input("Advances / Other Current Liabilities", min_value=0.0, value=0.0, step=5000.0, key="bs_oth_liab")

        tot_liab = closing_capital + secured_loans + unsecured_loans + creditors + other_liab

        st.markdown("**Application of Funds (Assets)**")
        fixed_assets = st.number_input("Fixed Assets (Net Block after Dep.)", min_value=0.0, value=0.0, step=10000.0, key="bs_fa")
        investments = st.number_input("Investments (Mutual Funds, Shares, FD)", min_value=0.0, value=0.0, step=5000.0, key="bs_inv")
        debtors = st.number_input("Sundry Debtors", min_value=0.0, value=0.0, step=5000.0, key="bs_debt")
        cash_in_hand = st.number_input("Cash in Hand (As on 31 March)", min_value=0.0, value=0.0, step=1000.0, key="bs_cash")
        bank_bal = st.number_input("Balance with Banks (As on 31 March)", min_value=0.0, value=0.0, step=1000.0, key="bs_bank")
        other_assets = st.number_input("Loans, Advances & Other Assets (GST/TDS)", min_value=0.0, value=0.0, step=1000.0, key="bs_oth_ast")

        tot_assets = fixed_assets + investments + closing_stock + debtors + cash_in_hand + bank_bal + other_assets

        diff_bs = round(tot_assets - tot_liab, 2)
        m1, m2, m3 = st.columns(3)
        m1.metric("Total Liabilities", f"Rs. {fmt_inr(tot_liab)}")
        m2.metric("Total Assets", f"Rs. {fmt_inr(tot_assets)}")
        m3.metric("Difference", f"Rs. {fmt_inr(diff_bs)}")
        if abs(diff_bs) < 1:
            st.success("Balance Sheet Tallied (Difference = 0)")
        else:
            st.warning(f"Balance Sheet mein Rs. {fmt_inr(abs(diff_bs))} ka difference hai — kripya check karein.")

    st.session_state["bs_pl_data"] = {
        "sales": sales, "opening_stock": opening_stock, "purchases": purchases,
        "direct_exp": direct_exp, "closing_stock": closing_stock, "gross_profit": gross_profit,
        "other_biz_inc": other_biz_inc, "indirect_exp": indirect_exp, "depreciation": depreciation,
        "net_profit": net_profit_pl, "capital": closing_capital,
        "secured_loans": secured_loans, "unsecured_loans": unsecured_loans,
        "creditors": creditors, "other_liab": other_liab, "tot_liab": tot_liab,
        "fixed_assets": fixed_assets, "investments": investments, "debtors": debtors,
        "cash_in_hand": cash_in_hand, "bank_bal": bank_bal, "other_assets": other_assets,
        "tot_assets": tot_assets
    }

# ==================== TAB 2: COMPUTAX ENTRY & LIVE COMPARISON ====================
with tab_comp:
    party_options = ["-- New Client --"]
    party_map = {}
    if not clients_df.empty and "PAN" in clients_df.columns:
        name_col = next((c for c in ["Name", "Client_Name", "Assessee_Name"] if c in clients_df.columns), None)
        for _, r in clients_df.iterrows():
            p_val = str(r.get("PAN", "")).upper().strip()
            n_val = str(r.get(name_col, "")).strip() if name_col else ""
            if p_val:
                lbl = f"{p_val} - {n_val}" if n_val else p_val
                if lbl not in party_map:
                    party_options.append(lbl)
                    party_map[lbl] = (p_val, n_val)

    tb1, tb2, tb3, tb4 = st.columns([1.5, 1, 1, 1])
    with tb1:
        sel_party = st.selectbox("Select Party (Load Prev Year)", party_options)
    with tb2:
        fy_options = list(rules_dict.keys())
        fy_sel = st.selectbox("Financial Year", fy_options, index=0)
    with tb3:
        pdf_regime = st.selectbox("Regime Option", ["Auto (Best Regime)", "New", "Old"])
    with tb4:
        itr_list = ["ITR-1 (Sahaj)", "ITR-2", "ITR-3", "ITR-4 (Sugam)"]
        default_itr = st.session_state.get("recommended_itr", "ITR-4 (Sugam)")
        itr_sel = st.selectbox(
            "ITR Form",
            itr_list,
            index=itr_list.index(default_itr) if default_itr in itr_list else 0
        )

    loaded_pan, loaded_name = party_map.get(sel_party, ("", ""))
    if loaded_pan and not st.session_state.get("inp_pan"):
        st.session_state["inp_pan"] = loaded_pan
        st.session_state["inp_name"] = loaded_name

    left_col, right_col = st.columns([1.35, 1.0], gap="medium")

    with left_col:
        with st.expander("Assessee Profile & Bank Details (CompuTax Header)", expanded=True):
            p1, p2, p3 = st.columns(3)
            name = p1.text_input("Name of Assessee*", key="inp_name")
            pan = p2.text_input("PAN*", key="inp_pan").upper()
            father_name = p3.text_input("Father's Name", value="")

            p4, p5, p6 = st.columns(3)
            dob = p4.text_input("DOB (DD/MM/YYYY)", key="inp_dob")
            gender = p5.selectbox("Gender", ["Male", "Female", "Other"])
            status = p6.selectbox("Status", ["Individual", "HUF"])

            p7, p8, p9 = st.columns(3)
            mobile = p7.text_input("Mobile No.", key="inp_mobile")
            email = p8.text_input("E-Mail", key="inp_email")
            ward = p9.text_input("Ward / A.O. Code", value="WARD 1(4)(1) RISHIKESH")

            p10, p11 = st.columns([2, 1])
            address = p10.text_input("Full Address", key="inp_address")
            gstin = p11.text_input("GSTIN No.", value="")

            p12, p13 = st.columns(2)
            trade_name = p12.text_input("Trade Name / Business", value="")
            bank_details = p13.text_input("Bank Name, A/C No, IFSC", key="inp_bank")

        st.markdown("#### Income Heads (Chapter IV)")
        gross_salary = st.number_input("1. Gross Salary (Rs.)", min_value=0.0, step=1000.0, key="inp_salary")

        with st.expander("2. House Property (Chapter IV C)", expanded=False):
            hp_address = st.text_input("Property Address", value="")
            hp1, hp2, hp3 = st.columns(3)
            hp_rent = hp1.number_input("Annual Rent u/s 23", min_value=0.0, value=0.0, step=1000.0)
            hp_muni_tax = hp2.number_input("Municipal Tax", min_value=0.0, value=0.0, step=500.0)
            hp_interest = hp3.number_input("Loan Interest 24(b)", min_value=0.0, value=0.0, step=1000.0)

        biz_modes = [
            "44AD - Presumptive Business (6% / 8%)",
            "44ADA - Presumptive Profession (50%)",
            "44AE - Transport / Goods Carriage",
            "Regular Books (Synced from Tab 3 P&L)",
            "No Business Income"
        ]
        biz_mode = st.selectbox("3. Business / Profession Mode", biz_modes, key="inp_biz_mode")

        pl_np = max(0.0, float(st.session_state.get("bs_pl_data", {}).get("net_profit", 0.0)))
        turn_digital = turn_cash = ada_digital = ada_cash = 0.0
        ada_code = "16002"
        ae_vehicles = []
        is_44ad = False
        biz_type = "NONE"

        if biz_mode.startswith("44AD "):
            biz_type = "44AD"
            is_44ad = True
            t1, t2, t3 = st.columns(3)
            turn_digital = t1.number_input("Digital Turnover (6%)", min_value=0.0, step=10000.0, key="inp_turn_dig")
            turn_cash = t2.number_input("Cash Turnover (8%)", min_value=0.0, step=10000.0, key="inp_turn_cash")
            min_44ad = round(turn_digital * 0.06 + turn_cash * 0.08)
            st.caption(f"Minimum Deemed Profit u/s 44AD (6%/8%): Rs. {fmt_inr(min_44ad)}")
            business_profit = t3.number_input("44AD Profit Declared", min_value=0.0, step=1000.0, key="inp_biz_profit")
            if business_profit < min_44ad and (turn_digital + turn_cash) > 0:
                st.warning(f"Declared profit ({fmt_inr(business_profit)}) minimum 44AD limit ({fmt_inr(min_44ad)}) se kam hai!")
        elif biz_mode.startswith("44ADA"):
            biz_type = "44ADA"
            is_44ad = True
            a1, a2, a3 = st.columns(3)
            ada_digital = a1.number_input("44ADA Digital Receipts", min_value=0.0, value=0.0, step=10000.0)
            ada_cash = a2.number_input("44ADA Cash Receipts", min_value=0.0, value=0.0, step=10000.0)
            min_ada = round((ada_digital + ada_cash) * 0.50)
            business_profit = a3.number_input("44ADA Profit (Min 50%)", min_value=0.0, value=float(min_ada), step=1000.0)
            ada_code = st.selectbox(
                "Profession Code (44ADA)",
                ["16002 - Accounting / Auditing", "16001 - Legal Profession", "16003 - Tax Consultancy",
                 "16019_1 - Medical Profession", "14001 - Software Development", "16005 - Engineering / Tech"]
            ).split(" - ")[0]
        elif biz_mode.startswith("44AE"):
            biz_type = "44AE"
            is_44ad = False
            st.caption("44AE Auto Rule: >12 Ton = Rs. 1,000/ton/month | <=12 Ton = Rs. 7,500/month (Max 10 Vehicles)")
            ae_df = st.data_editor(
                pd.DataFrame([{"reg_no": "", "status": "OWN", "tonnage": 10, "months": 12, "income": 90000}]),
                num_rows="dynamic", key="ae_editor", use_container_width=True
            )
            auto_ae_total = 0.0
            for row in ae_df.to_dict("records"):
                reg = str(row.get("reg_no", "")).strip()
                if reg:
                    ton = clean_num(row.get("tonnage", 0))
                    mth = max(1, min(12, clean_num(row.get("months", 12))))
                    min_v = (ton * 1000 * mth) if ton > 12 else (7500 * mth)
                    decl_v = max(min_v, clean_num(row.get("income", min_v)))
                    auto_ae_total += decl_v
                    ae_vehicles.append({
                        "reg_no": reg, "status": row.get("status", "OWN"),
                        "tonnage": ton, "months": mth, "income": decl_v
                    })
            business_profit = st.number_input("Total 44AE Presumptive Income", min_value=0.0, value=float(auto_ae_total), step=1000.0)
        elif biz_mode.startswith("Regular"):
            biz_type = "REGULAR"
            business_profit = st.number_input("3. Business Net Profit (Synced from Tab 3)", min_value=0.0, value=pl_np, step=1000.0)
        else:
            biz_type = "NONE"
            business_profit = 0.0

        cg1, cg2 = st.columns(2)
        stcg_111a = cg1.number_input("4a. STCG u/s 111A (20%)", min_value=0.0, step=1000.0, key="inp_stcg")
        ltcg_112a = cg2.number_input("4b. LTCG u/s 112A (12.5%)", min_value=0.0, step=1000.0, key="inp_ltcg")

        os1, os2, os3 = st.columns(3)
        savings_int = os1.number_input("5a. Savings Bank Int.", min_value=0.0, step=100.0, key="inp_sav_int")
        fd_int = os2.number_input("5b. FD / Other Int.", min_value=0.0, step=100.0, key="inp_fd_int")
        dividend = os3.number_input("5c. Dividend", min_value=0.0, step=10.0, key="inp_div")
        other_sources = savings_int + fd_int + dividend

        st.markdown("#### Chapter VI-A Deductions & Prepaid Taxes")
        d1, d2, d3, d4 = st.columns(4)
        ded_80c = d1.number_input("80C", min_value=0.0, step=1000.0, key="inp_80c")
        ded_80d = d2.number_input("80D", min_value=0.0, step=1000.0, key="inp_80d")
        ded_80tta = d3.number_input("80TTA", min_value=0.0, value=min(10000.0, savings_int), step=100.0)
        ded_other = d4.number_input("Other Ded.", min_value=0.0, value=0.0, step=500.0)

        with st.expander("Prepaid Taxes, Filing Dates (Auto 234A/B/C/F) & Challans", expanded=False):
            tx1, tx2, tx3 = st.columns(3)
            tds_paid = tx1.number_input("TDS / TCS Paid", min_value=0.0, step=500.0, key="inp_tds")
            advance_tax = tx2.number_input("Advance Tax Paid", min_value=0.0, step=1000.0, key="inp_adv")
            self_asst_tax = tx3.number_input("Self Asst. Tax (140A)", min_value=0.0, step=500.0, key="inp_sat")

            auto_interest = st.checkbox("Auto-Calculate Interest u/s 234A/B/C & Fee 234F", value=True)
            dt1, dt2 = st.columns(2)
            default_due = "31/08/2026" if ("ITR-3" in itr_sel or "ITR-4" in itr_sel) else "31/07/2026"
            due_date_str = dt1.text_input("Due Date (DD/MM/YYYY)", value=default_due)
            filing_date_str = dt2.text_input("Filing Date (DD/MM/YYYY)", value=date.today().strftime("%d/%m/%Y"))

            int_234a = int_234b = int_234c = fee_234f = 0.0
            if not auto_interest:
                in1, in2, in3, in4 = st.columns(4)
                int_234a = in1.number_input("234A", min_value=0.0, value=0.0, step=10.0)
                int_234b = in2.number_input("234B", min_value=0.0, value=0.0, step=10.0)
                int_234c = in3.number_input("234C", min_value=0.0, value=0.0, step=10.0)
                fee_234f = in4.number_input("234F", min_value=0.0, value=0.0, step=500.0)

            ch_df = st.data_editor(
                pd.DataFrame([{"bsr": "", "date": "", "challan_no": "", "bank": "", "amount": 0.0}]),
                num_rows="dynamic", key="ch_editor", use_container_width=True
            )

    # --- LIVE AUTO CALCULATION FOR RIGHT PANEL ---
    challan_list = [r for r in ch_df.to_dict("records") if clean_num(r.get("amount")) > 0]
    live_data = {
        "gross_salary": gross_salary, "hp_rent": hp_rent, "hp_muni_tax": hp_muni_tax,
        "hp_interest": hp_interest, "is_44ad": is_44ad, "biz_type": biz_type,
        "turn_digital": turn_digital, "turn_cash": turn_cash,
        "ada_digital": ada_digital, "ada_cash": ada_cash, "ada_code": ada_code,
        "ae_vehicles": ae_vehicles, "business_profit": business_profit,
        "stcg_111a": stcg_111a, "ltcg_112a": ltcg_112a,
        "savings_int": savings_int, "fd_int": fd_int, "dividend": dividend,
        "other_sources": other_sources,
        "ded_80c": ded_80c, "ded_80d": ded_80d, "ded_80tta": ded_80tta, "ded_other": ded_other,
        "tds_paid": tds_paid, "advance_tax": advance_tax, "self_asst_tax": self_asst_tax,
        "auto_interest": auto_interest, "due_date": due_date_str, "filing_date": filing_date_str,
        "int_234a": int_234a, "int_234b": int_234b, "int_234c": int_234c, "fee_234f": fee_234f,
        "challan_list": challan_list,
        "bs_pl": st.session_state.get("bs_pl_data", {})
    }
    fy_rules = rules_dict.get(fy_sel, DEFAULT_RULES["2025-26"])
    res_old = compute_tax_for_regime(live_data, fy_rules["Old"], "Old", dob_str=dob, fy_str=fy_sel)
    res_new = compute_tax_for_regime(live_data, fy_rules["New"], "New", dob_str=dob, fy_str=fy_sel)

    if pdf_regime == "Old":
        sel_res, oth_res = res_old, res_new
    elif pdf_regime == "New":
        sel_res, oth_res = res_new, res_old
    else:
        sel_res, oth_res = (res_old, res_new) if res_old["total_tax_liability"] < res_new["total_tax_liability"] else (res_new, res_old)

    with right_col:
        prev_rec = get_prev_year_record(clients_df, pan, fy_sel)
        prev_fy_lbl = f"Prev ({prev_rec.get('FY', 'Old')})" if prev_rec else "Prev Year"

        st.markdown(f"### Live Comparison: FY {fy_sel} vs {prev_fy_lbl}")
        st.caption(f"Active Regime: **{sel_res['regime']} Regime** | Alternate ({oth_res['regime']}) Tax: Rs. {fmt_inr(oth_res['total_tax_liability'])}")

        p_sal = clean_num(prev_rec.get("Salary", 0)) if prev_rec else 0
        p_hp = clean_num(prev_rec.get("House_Property", 0)) if prev_rec else 0
        p_biz = clean_num(prev_rec.get("Business", 0)) if prev_rec else 0
        p_cg = (clean_num(prev_rec.get("STCG", 0)) + clean_num(prev_rec.get("LTCG", 0))) if prev_rec else 0
        p_os = clean_num(prev_rec.get("Other_Sources", 0)) if prev_rec else 0
        p_gti = p_sal + p_hp + p_biz + p_cg + p_os
        p_ded = clean_num(prev_rec.get("Deductions", 0)) if prev_rec else 0
        p_tax = clean_num(prev_rec.get("Tax_Payable", 0)) if prev_rec else 0

        c_cg = sel_res["stcg"] + sel_res["ltcg"]
        yoy_rows = [
            ("Salary (Net)", fmt_inr(sel_res["net_salary"]), fmt_inr(p_sal), pct_change_str(sel_res["net_salary"], p_sal)),
            ("House Property", fmt_inr(sel_res["net_hp"]), fmt_inr(p_hp), pct_change_str(sel_res["net_hp"], p_hp)),
            ("Business / Prof.", fmt_inr(sel_res["business_profit"]), fmt_inr(p_biz), pct_change_str(sel_res["business_profit"], p_biz)),
            ("Capital Gains", fmt_inr(c_cg), fmt_inr(p_cg), pct_change_str(c_cg, p_cg)),
            ("Other Sources", fmt_inr(sel_res["other_sources"]), fmt_inr(p_os), pct_change_str(sel_res["other_sources"], p_os)),
            ("Gross Total Income", fmt_inr(sel_res["gti"]), fmt_inr(p_gti), pct_change_str(sel_res["gti"], p_gti)),
            ("Deductions (VI-A)", fmt_inr(sel_res["allowable_ded"]), fmt_inr(p_ded), pct_change_str(sel_res["allowable_ded"], p_ded)),
            ("Total Income (288A)", fmt_inr(sel_res["total_income_rounded"]), "-", "-"),
            ("Total Tax Liability", fmt_inr(sel_res["total_tax_liability"]), fmt_inr(p_tax), pct_change_str(sel_res["total_tax_liability"], p_tax)),
            ("Interest (234A/B/C/F)", fmt_inr(sel_res["total_interest"]), "-", "-"),
            ("Net Payable/(Refund)", fmt_inr(sel_res["net_payable_rounded"]), "-", "-"),
        ]
        yoy_df = pd.DataFrame(yoy_rows, columns=["Head", f"FY {fy_sel}", prev_fy_lbl, "Change %"])
        st.dataframe(yoy_df, hide_index=True, use_container_width=True, height=425)

        if st.button("Save to Sheet, Generate PDF & Prepare JSON", type="primary", use_container_width=True):
            if not name or not pan:
                st.error("Kripya Client Name aur PAN zaroor bharein.")
            else:
                final_itr = itr_sel
                if business_profit > 0 and final_itr == "ITR-1 (Sahaj)":
                    final_itr = "ITR-4 (Sugam)" if biz_type in ("44AD", "44ADA", "44AE") else "ITR-3"

                profile = {
                    "name": name, "pan": pan, "father_name": father_name, "dob": dob,
                    "gender": gender, "status": status, "res_status": "Resident",
                    "mobile": mobile, "email": email, "ward": ward, "address": address,
                    "gstin": gstin, "trade_name": trade_name, "bank_details": bank_details,
                    "filing_status": "Original", "hp_address": hp_address
                }
                st.session_state["last_computation"] = {
                    "itr_form": final_itr, "fy_sel": fy_sel,
                    "profile": profile, "data": live_data, "sel_res": sel_res
                }

                pdf_bytes = generate_computax_pdf(profile, live_data, sel_res, oth_res, fy_sel, final_itr)
                st.session_state["last_pdf_bytes"] = pdf_bytes
                st.session_state["last_pdf_name"] = f"Computation_{name.replace(' ', '_')}_{fy_sel}.pdf"

                save_row = {
                    "Timestamp": datetime.now().strftime("%Y-%m-%d %H:%M"),
                    "PAN": pan, "Name": name, "FY": fy_sel, "ITR_Form": final_itr,
                    "Salary": gross_salary, "House_Property": sel_res["net_hp"],
                    "Business": business_profit, "STCG": stcg_111a, "LTCG": ltcg_112a,
                    "Other_Sources": other_sources,
                    "Deductions": ded_80c + ded_80d + ded_80tta + ded_other,
                    "Best_Regime": sel_res["regime"],
                    "Tax_Payable": sel_res["total_tax_liability"],
                }
                ok, msg = save_client_to_sheet(save_row)
                if ok:
                    st.toast(msg)
                    st.cache_data.clear()
                else:
                    st.warning(msg)
                st.success(f"Done! Form: **{final_itr}** — PDF neeche se aur JSON Tab 5 se download karein.")

        if "last_pdf_bytes" in st.session_state:
            st.download_button(
                label="Download CompuTax Computation + Balance Sheet (PDF)",
                data=st.session_state["last_pdf_bytes"],
                file_name=st.session_state["last_pdf_name"],
                mime="application/pdf",
                use_container_width=True
            )

# ==================== TAB 4: MULTI-YEAR HISTORY ====================
with tab_hist:
    st.subheader("Client Multi-Year History & Comparison")
    if clients_df.empty:
        st.info("Abhi `ITR_Clients` sheet mein koi saved client record nahi hai.")
    else:
        pan_col = "PAN" if "PAN" in clients_df.columns else clients_df.columns[0]
        name_col = next((c for c in ["Name", "Client_Name", "Assessee_Name"] if c in clients_df.columns), None)
        clients_df["Client_Label"] = (
            clients_df[pan_col].astype(str) + " - " + clients_df[name_col].astype(str)
            if name_col else clients_df[pan_col].astype(str)
        )
        selected_client = st.selectbox("Select Client", sorted(clients_df["Client_Label"].unique()))
        sub_df = clients_df[clients_df["Client_Label"] == selected_client].drop(columns=["Client_Label"])
        st.dataframe(sub_df, use_container_width=True)

# ==================== TAB 5: ITD PORTAL VIEW & JSON EXPORT ====================
with tab_json:
    st.subheader("ITD Portal Step-by-Step Filing Guide & Official JSON Export")
    last_comp = st.session_state.get("last_computation")
    if not last_comp:
        st.info("Pehle Tab 2 mein client ka data bhar kar **Save to Sheet, Generate PDF & Prepare JSON** button dabayein.")
    else:
        c_form = last_comp["itr_form"]
        c_prof = last_comp["profile"]
        c_data = last_comp["data"]
        c_res = last_comp["sel_res"]
        c_fy = last_comp["fy_sel"]

        st.success(f"Ready for: **{c_prof['name'].upper()} ({c_prof['pan']})** | Form: **{c_form}** | FY: **{c_fy}**")
        json_str = generate_itr_json(c_form, c_prof, c_data, c_res)
        dl1, dl2 = st.columns(2)
        dl1.download_button(
            label=f"Download {c_form} Official JSON (AY 2026-27)",
            data=json_str.encode("utf-8"),
            file_name=f"{c_prof['pan']}_{c_form.split()[0]}_AY2026-27.json",
            mime="application/json",
            type="primary",
            use_container_width=True
        )
        if "last_pdf_bytes" in st.session_state:
            dl2.download_button(
                label="Download CompuTax PDF (Cross-Check)",
                data=st.session_state["last_pdf_bytes"],
                file_name=st.session_state["last_pdf_name"],
                mime="application/pdf",
                use_container_width=True
            )

        st.markdown("### ITD Portal Schedule-by-Schedule Filing View")
        steps = get_portal_mirror_steps(c_form, c_prof, c_data, c_res)
        for sec_title, rows in steps:
            with st.expander(sec_title, expanded=True):
                st.table(pd.DataFrame(rows, columns=["Portal Field / Schedule", "Value to Enter"]))

        with st.expander("Preview Generated JSON Code", expanded=False):
            st.code(json_str, language="json")

# ==================== TAB 6: ITR RECOMMENDER ====================
with tab_rec:
    st.subheader("Apni Income ke hisab se Sahi ITR Form Jaanein")
    c1, c2 = st.columns(2)
    with c1:
        has_biz = st.checkbox("Business ya Profession se income hai?")
        is_presumptive = st.checkbox("Presumptive Tax (44AD / 44ADA / 44AE) opt karna hai?", disabled=not has_biz)
        has_cg = st.checkbox("Share Market / Mutual Fund / Property (Capital Gains) hai?")
    with c2:
        multi_hp = st.checkbox("2 se zyada Ghar (House Property) hain?")
        above_50l = st.checkbox("Total Income Rs. 50 Lakh se zyada hai?")
        is_dir = st.checkbox("Kisi Company mein Director hain ya Unlisted Shares hain?")

    if has_biz and not is_presumptive:
        rec_itr = "ITR-3"
        reason = "Regular Business/Profession (Books of Accounts / F&O / Intraday / Audit) ke liye ITR-3 applicable hai."
    elif has_biz and is_presumptive and not has_cg and not multi_hp and not above_50l and not is_dir:
        rec_itr = "ITR-4 (Sugam)"
        reason = "Presumptive Business (44AD / 44ADA / 44AE) aur 50 Lakh tak total income ke liye ITR-4 sahi hai."
    elif has_biz:
        rec_itr = "ITR-3"
        reason = "Business income ke saath Capital Gains / >50 Lakh income hone par ITR-3 lagega."
    elif has_cg or multi_hp or above_50l or is_dir:
        rec_itr = "ITR-2"
        reason = "Capital Gains, Director ya 50 Lakh se zyada income (bina business) ke liye ITR-2 lagega."
    else:
        rec_itr = "ITR-1 (Sahaj)"
        reason = "Salary, House Property aur Other Sources (50 Lakh tak) ke liye sabse simple form ITR-1 hai."

    st.session_state["recommended_itr"] = rec_itr
    st.info(f"**Recommended ITR Form: {rec_itr}**\n\n{reason}")
