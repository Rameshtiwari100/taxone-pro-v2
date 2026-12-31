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

st.title("Income Tax Computation, Balance Sheet & ITD JSON Suite")

tab1, tab2, tab3, tab4, tab5 = st.tabs([
    "1. ITR Recommender",
    "2. CompuTax Entry & PDF",
    "3. Balance Sheet & P&L",
    "4. Multi-Year History",
    "5. ITD Portal View & JSON"
])

# ==================== TAB 1: ITR RECOMMENDER ====================
with tab1:
    st.subheader("Apni Income ke hisab se Sahi ITR Form Jaanein")
    c1, c2 = st.columns(2)
    with c1:
        has_biz = st.checkbox("Business ya Profession se income hai?")
        is_presumptive = st.checkbox("Presumptive Tax (44AD / 44ADA) opt karna hai?", disabled=not has_biz)
        has_cg = st.checkbox("Share Market / Mutual Fund / Property (Capital Gains) hai?")
    with c2:
        multi_hp = st.checkbox("2 se zyada Ghar (House Property) hain?")
        above_50l = st.checkbox("Total Income Rs. 50 Lakh se zyada hai?")
        is_dir = st.checkbox("Kisi Company mein Director hain ya Unlisted Shares hain?")

    if has_biz and not is_presumptive:
        rec_itr = "ITR-3"
        reason = "Regular Business/Profession (Books of Accounts / F&O / Audit) ke liye ITR-3 applicable hai."
    elif has_biz and is_presumptive and not has_cg and not multi_hp and not above_50l and not is_dir:
        rec_itr = "ITR-4 (Sugam)"
        reason = "Presumptive Business (44AD / 44ADA) aur 50 Lakh tak total income ke liye ITR-4 sahi hai."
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

# ==================== TAB 3: BALANCE SHEET & P&L (AUTO FORMULAS) ====================
with tab3:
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

# ==================== TAB 2: COMPUTAX ENTRY & PDF ====================
with tab2:
    fy_options = list(rules_dict.keys())
    col_fy, col_reg, col_itr = st.columns(3)
    with col_fy:
        fy_sel = st.selectbox("Financial Year", fy_options, index=0)
    with col_reg:
        pdf_regime = st.selectbox("PDF Regime Print Option", ["Auto (Best Regime)", "New", "Old"])
    with col_itr:
        itr_list = ["ITR-1 (Sahaj)", "ITR-2", "ITR-3", "ITR-4 (Sugam)"]
        default_itr = st.session_state.get("recommended_itr", "ITR-4 (Sugam)")
        itr_sel = st.selectbox(
            "ITR Form (PDF & JSON)",
            itr_list,
            index=itr_list.index(default_itr) if default_itr in itr_list else 0
        )

    # 1. Assessee Master Profile
    with st.expander("Assessee Profile & Bank Details (CompuTax Header)", expanded=True):
        p1, p2, p3 = st.columns(3)
        name = p1.text_input("Name of Assessee*", value=st.session_state.get("load_name", ""))
        pan = p2.text_input("PAN*", value=st.session_state.get("load_pan", "")).upper()
        father_name = p3.text_input("Father's Name", value="")

        p4, p5, p6 = st.columns(3)
        dob = p4.text_input("Date of Birth (DD/MM/YYYY) [Auto Senior Slab]", value="")
        gender = p5.selectbox("Gender", ["Male", "Female", "Other"])
        status = p6.selectbox("Status", ["Individual", "HUF"])

        p7, p8, p9 = st.columns(3)
        mobile = p7.text_input("Mobile No.", value="")
        email = p8.text_input("E-Mail", value="")
        ward = p9.text_input("Ward / A.O. Code", value="WARD 1(4)(1) RISHIKESH")

        p10, p11 = st.columns([2, 1])
        address = p10.text_input("Full Address", value="")
        gstin = p11.text_input("GSTIN No. (Optional)", value="")

        p12, p13 = st.columns(2)
        trade_name = p12.text_input("Nature of Business / Trade Name", value="")
        bank_details = p13.text_input("Bank Name, A/C No, IFSC (For Refund)", value="")

    # 2. Income Heads
    st.markdown("### Income Details (Chapter IV)")
    ic1, ic2 = st.columns(2)
    with ic1:
        gross_salary = st.number_input("1. Gross Salary (Rs.)", min_value=0.0, value=0.0, step=1000.0)
        is_44ad = st.checkbox("Business Income u/s 44AD (Presumptive Turnover Schedule)", value=True)
        pl_np = max(0.0, float(st.session_state.get("bs_pl_data", {}).get("net_profit", 0.0)))
        if is_44ad:
            t_col1, t_col2 = st.columns(2)
            turn_digital = t_col1.number_input("44AD Digital/Bank Turnover (6%)", min_value=0.0, value=0.0, step=10000.0)
            turn_cash = t_col2.number_input("44AD Cash Turnover (8%)", min_value=0.0, value=0.0, step=10000.0)
            min_44ad = round(turn_digital * 0.06 + turn_cash * 0.08)
            st.caption(f"Minimum Deemed Profit u/s 44AD: Rs. {fmt_inr(min_44ad)}")
            business_profit = st.number_input("3. Business Net Profit Declared (Rs.)", min_value=0.0, value=float(max(min_44ad, pl_np)), step=1000.0)
        else:
            turn_digital, turn_cash = 0.0, 0.0
            business_profit = st.number_input("3. Business Net Profit (Auto-synced from Tab 3 P&L)", min_value=0.0, value=pl_np, step=1000.0)

        stcg_111a = st.number_input("5a. Short Term Capital Gain - 111A (Rs.)", min_value=0.0, value=0.0, step=1000.0)
        ltcg_112a = st.number_input("5b. Long Term Capital Gain - 112A (Rs.)", min_value=0.0, value=0.0, step=1000.0)

    with ic2:
        with st.expander("2. House Property (Chapter IV C)", expanded=False):
            hp_address = st.text_input("Property Address", value="")
            hp_rent = st.number_input("Annual Rent Receivable (u/s 23)", min_value=0.0, value=0.0, step=1000.0)
            hp_muni_tax = st.number_input("Municipal Taxes Paid", min_value=0.0, value=0.0, step=500.0)
            hp_interest = st.number_input("Home Loan Interest u/s 24(b)", min_value=0.0, value=0.0, step=1000.0)

        st.markdown("**4. Income from Other Sources (Chapter IV F)**")
        os1, os2, os3 = st.columns(3)
        savings_int = os1.number_input("Savings Bank Int.", min_value=0.0, value=0.0, step=100.0)
        fd_int = os2.number_input("FD / Other Int.", min_value=0.0, value=0.0, step=100.0)
        dividend = os3.number_input("Dividend", min_value=0.0, value=0.0, step=10.0)
        other_sources = savings_int + fd_int + dividend

        st.markdown("**Chapter VI-A Deductions (Old Regime)**")
        d1, d2 = st.columns(2)
        ded_80c = d1.number_input("u/s 80C (LIC/ULIP/PPF)", min_value=0.0, value=0.0, step=1000.0)
        ded_80d = d2.number_input("u/s 80D (Health Ins.)", min_value=0.0, value=0.0, step=1000.0)
        d3, d4 = st.columns(2)
        ded_80tta = d3.number_input("u/s 80TTA (Savings Int.)", min_value=0.0, value=min(10000.0, savings_int), step=100.0)
        ded_other = d4.number_input("Other Deductions", min_value=0.0, value=0.0, step=500.0)

    # 3. Prepaid Taxes & Auto Interest u/s 234A/B/C/F
    with st.expander("Prepaid Taxes, Filing Dates (Auto 234A/B/C/F Interest) & Annexures", expanded=False):
        tx1, tx2, tx3 = st.columns(3)
        tds_paid = tx1.number_input("TDS / TCS Paid", min_value=0.0, value=0.0, step=500.0)
        advance_tax = tx2.number_input("Advance Tax Paid", min_value=0.0, value=0.0, step=1000.0)
        self_asst_tax = tx3.number_input("Self Assessment Tax (140A)", min_value=0.0, value=0.0, step=500.0)

        auto_interest = st.checkbox("Auto-Calculate Interest u/s 234A, 234B, 234C & Late Fee 234F", value=True)
        dt1, dt2 = st.columns(2)
        default_due = "31/08/2026" if ("ITR-3" in itr_sel or "ITR-4" in itr_sel) else "31/07/2026"
        due_date_str = dt1.text_input("Return Due Date (DD/MM/YYYY)", value=default_due)
        filing_date_str = dt2.text_input("Actual Filing Date (DD/MM/YYYY)", value=date.today().strftime("%d/%m/%Y"))

        int_234a = int_234b = int_234c = fee_234f = 0.0
        if not auto_interest:
            in1, in2, in3, in4 = st.columns(4)
            int_234a = in1.number_input("Interest 234A", min_value=0.0, value=0.0, step=10.0)
            int_234b = in2.number_input("Interest 234B", min_value=0.0, value=0.0, step=10.0)
            int_234c = in3.number_input("Interest 234C", min_value=0.0, value=0.0, step=10.0)
            fee_234f = in4.number_input("Late Fee 234F", min_value=0.0, value=0.0, step=500.0)

        st.markdown("**Challan Details (For Auto 234C Quarter Calculation & PDF)**")
        ch_df = st.data_editor(
            pd.DataFrame([{"bsr": "", "date": "", "challan_no": "", "bank": "", "amount": 0.0}]),
            num_rows="dynamic", key="ch_editor", use_container_width=True
        )

    if st.button("Calculate Tax (100% Auto), Generate PDF & Prepare JSON", type="primary"):
        if not name or not pan:
            st.error("Kripya Client Name aur PAN zaroor bharein.")
        else:
            final_itr = itr_sel
            if business_profit > 0 and final_itr == "ITR-1 (Sahaj)":
                final_itr = "ITR-4 (Sugam)" if is_44ad else "ITR-3"

            challan_list = [r for r in ch_df.to_dict("records") if clean_num(r.get("amount")) > 0]
            profile = {
                "name": name, "pan": pan, "father_name": father_name, "dob": dob,
                "gender": gender, "status": status, "res_status": "Resident",
                "mobile": mobile, "email": email, "ward": ward, "address": address,
                "gstin": gstin, "trade_name": trade_name, "bank_details": bank_details,
                "filing_status": "Original", "hp_address": hp_address
            }
            data = {
                "gross_salary": gross_salary, "hp_rent": hp_rent, "hp_muni_tax": hp_muni_tax,
                "hp_interest": hp_interest, "is_44ad": is_44ad, "turn_digital": turn_digital,
                "turn_cash": turn_cash, "business_profit": business_profit,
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
            res_old = compute_tax_for_regime(data, fy_rules["Old"], "Old", dob_str=dob, fy_str=fy_sel)
            res_new = compute_tax_for_regime(data, fy_rules["New"], "New", dob_str=dob, fy_str=fy_sel)

            comp_df = pd.DataFrame({
                "Particulars": [
                    "Gross Total Income",
                    "Allowable Chapter VI-A Deductions",
                    "Total Taxable Income (u/s 288A)",
                    "Normal Slab Tax",
                    "Capital Gains Tax",
                    "Rebate / Marginal Relief u/s 87A",
                    "Surcharge + Cess (4%)",
                    "Total Tax Liability",
                    "Auto Interest & Fee (234A/B/C/F)",
                    "Net Payable / (Refund) u/s 288B"
                ],
                "Old Regime (Rs.)": [
                    fmt_inr(res_old["gti"]), fmt_inr(res_old["allowable_ded"]),
                    fmt_inr(res_old["total_income_rounded"]), fmt_inr(res_old["normal_tax"]),
                    fmt_inr(res_old["cg_tax"]), fmt_inr(res_old["rebate"]),
                    fmt_inr(res_old["surcharge"] + res_old["cess"]), fmt_inr(res_old["total_tax_liability"]),
                    fmt_inr(res_old["total_interest"]), fmt_inr(res_old["net_payable_rounded"])
                ],
                "New Regime (Rs.)": [
                    fmt_inr(res_new["gti"]), fmt_inr(res_new["allowable_ded"]),
                    fmt_inr(res_new["total_income_rounded"]), fmt_inr(res_new["normal_tax"]),
                    fmt_inr(res_new["cg_tax"]), fmt_inr(res_new["rebate"]),
                    fmt_inr(res_new["surcharge"] + res_new["cess"]), fmt_inr(res_new["total_tax_liability"]),
                    fmt_inr(res_new["total_interest"]), fmt_inr(res_new["net_payable_rounded"])
                ]
            })
            st.table(comp_df)

            if pdf_regime == "Old":
                sel_res, oth_res = res_old, res_new
            elif pdf_regime == "New":
                sel_res, oth_res = res_new, res_old
            else:
                sel_res, oth_res = (res_old, res_new) if res_old["total_tax_liability"] < res_new["total_tax_liability"] else (res_new, res_old)

            st.session_state["last_computation"] = {
                "itr_form": final_itr, "fy_sel": fy_sel,
                "profile": profile, "data": data, "sel_res": sel_res
            }

            st.success(f"Selected Regime: **{sel_res['regime']} Regime** | Form: **{final_itr}** — Tab 5 mein Portal View & JSON ready hai!")

            pdf_bytes = generate_computax_pdf(profile, data, sel_res, oth_res, fy_sel, final_itr)
            st.download_button(
                label="Download CompuTax-Style Computation + Balance Sheet (PDF)",
                data=pdf_bytes,
                file_name=f"Computation_{name.replace(' ', '_')}_{fy_sel}.pdf",
                mime="application/pdf"
            )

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

# ==================== TAB 4: MULTI-YEAR HISTORY ====================
with tab4:
    st.subheader("Client Multi-Year History & Comparison")
    if clients_df.empty:
        st.info("Abhi `ITR_Clients` sheet mein koi saved client record nahi hai.")
    else:
        clients_df.columns = [str(c).strip() for c in clients_df.columns]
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
with tab5:
    st.subheader("ITD Portal Step-by-Step Filing Guide & Official JSON Export")
    last_comp = st.session_state.get("last_computation")
    if not last_comp:
        st.info("Pehle Tab 2 mein client ka data bhar kar **Calculate Tax** button dabayein.")
    else:
        c_form = last_comp["itr_form"]
        c_prof = last_comp["profile"]
        c_data = last_comp["data"]
        c_res = last_comp["sel_res"]
        c_fy = last_comp["fy_sel"]

        st.success(f"Ready for: **{c_prof['name'].upper()} ({c_prof['pan']})** | Form: **{c_form}** | FY: **{c_fy}**")
        json_str = generate_itr_json(c_form, c_prof, c_data, c_res)
        st.download_button(
            label=f"Download {c_form} Official JSON (AY 2026-27)",
            data=json_str.encode("utf-8"),
            file_name=f"{c_prof['pan']}_{c_form.split()[0]}_AY2026-27.json",
            mime="application/json",
            type="primary"
        )

        st.markdown("### ITD Portal Schedule-by-Schedule Filing View")
        steps = get_portal_mirror_steps(c_form, c_prof, c_data, c_res)
        for sec_title, rows in steps:
            with st.expander(sec_title, expanded=True):
                st.table(pd.DataFrame(rows, columns=["Portal Field / Schedule", "Value to Enter"]))

        with st.expander("Preview Generated JSON Code", expanded=False):
            st.code(json_str, language="json")
