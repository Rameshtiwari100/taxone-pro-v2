import streamlit as st
import pandas as pd
import json
from datetime import datetime
import gspread
from google.oauth2.service_account import Credentials
from tax_engine import DEFAULT_TAX_RULES, recommend_itr, compute_regime_tax, generate_computation_pdf

st.set_page_config(page_title="Income Tax & Multi-Year Comparison", layout="wide")
st.title("Income Tax Recommender, Computation & History")

SHEET_NAME = "Income_Tax_Master"

# --- Session State Defaults (for Load Last Year Data feature) ---
defaults = {
    "in_name": "", "in_pan": "", "in_salary": 0.0, "in_hp": 0.0,
    "in_biz": 0.0, "in_other": 0.0, "in_stcg": 0.0, "in_ltcg": 0.0,
    "in_ded": 0.0, "in_tds": 0.0, "rec_itr": "ITR-1 (Sahaj)"
}
for k, v in defaults.items():
    if k not in st.session_state:
        st.session_state[k] = v

# --- Google Sheets Connection ---
@st.cache_resource
def get_gsheet_client():
    try:
        if "gcp_service_account" in st.secrets:
            scopes = ["https://www.googleapis.com/auth/spreadsheets", "https://www.googleapis.com/auth/drive"]
            creds = Credentials.from_service_account_info(st.secrets["gcp_service_account"], scopes=scopes)
            return gspread.authorize(creds)
    except Exception:
        pass
    return None

def load_tax_rules():
    client = get_gsheet_client()
    if client:
        try:
            ws = client.open_by_url("https://docs.google.com/spreadsheets/d/1__m6dwazI1kFu9E8e9imdaUIXVzRxkvU-20JSBaUbvU/edit?usp=sharing").worksheet("Tax_Rules_Master")
            records = ws.get_all_records()
            rules = {}
            for r in records:
                fy = str(r["FY"]).strip()
                reg = str(r["Regime"]).strip()
                rules.setdefault(fy, {})[reg] = {
                    "Std_Ded": float(r["Std_Ded"]),
                    "Rebate_Limit": float(r["Rebate_Limit"]),
                    "Max_Rebate": float(r["Max_Rebate"]),
                    "Cess_Pct": float(r["Cess_Pct"]),
                    "STCG_Rate": float(r.get("STCG_Rate", 20.0)),
                    "LTCG_Rate": float(r.get("LTCG_Rate", 12.5)),
                    "LTCG_Exemption": float(r.get("LTCG_Exemption", 125000)),
                    "Slabs": json.loads(r["Slabs_JSON"])
                }
            if rules:
                return rules, "Google Sheet (Live)"
        except Exception as e:
            st.sidebar.warning(f"Sheet read error: {e}")
    return DEFAULT_TAX_RULES, "Built-in Default"

def load_client_history():
    client = get_gsheet_client()
    if client:
        try:
            ws = client.open(SHEET_NAME).worksheet("ITR_Clients")
            data = ws.get_all_records()
            if data:
                return pd.DataFrame(data)
        except Exception:
            pass
    return pd.DataFrame()

tax_rules, rule_source = load_tax_rules()
st.sidebar.success(f"Tax Rules: {rule_source}")
if st.sidebar.button("Refresh Sheet Data"):
    st.rerun()

# --- 3 TABS ---
tab1, tab2, tab3 = st.tabs([
    "1. ITR Recommender",
    "2. Income Entry & PDF",
    "3. Multi-Year Comparison & History"
])

# ================= TAB 1: ITR RECOMMENDER =================
with tab1:
    st.subheader("Apni Income ke hisab se Sahi ITR Form Jaanein")
    col1, col2 = st.columns(2)
    with col1:
        has_business = st.checkbox("Business ya Profession se income hai?")
        is_presumptive = st.checkbox("Presumptive Tax (44AD / 44ADA) opt karna hai?", disabled=not has_business)
        has_cap_gains = st.checkbox("Share Market / Mutual Fund / Property (Capital Gains) hai?")
    with col2:
        multi_house = st.checkbox("1 se zyada Ghar (House Property) hain?")
        above_50l = st.checkbox("Total Income Rs. 50 Lakh se zyada hai?")
        is_director = st.checkbox("Kisi Company mein Director hain ya Unlisted Shares hain?")

    rec_itr, rec_reason = recommend_itr(has_business, is_presumptive, has_cap_gains, multi_house, above_50l, is_director)
    st.session_state["rec_itr"] = rec_itr
    st.info(f"**Recommended ITR Form: {rec_itr}**\n\n{rec_reason}")

# ================= TAB 2: INCOME ENTRY & PDF =================
with tab2:
    st.subheader("Client Details & 5 Heads of Income")
    c1, c2, c3 = st.columns(3)
    with c1:
        fy = st.selectbox("Financial Year (FY)", list(tax_rules.keys()), index=len(tax_rules)-1)
    with c2:
        client_name = st.text_input("Client Name", key="in_name", placeholder="e.g. Ramesh Kumar")
    with c3:
        client_pan = st.text_input("PAN Number", key="in_pan", placeholder="ABCDE1234F").upper()

    st.markdown("---")
    col_a, col_b = st.columns(2)
    with col_a:
        salary = st.number_input("1. Gross Salary (Rs.)", min_value=0.0, step=10000.0, key="in_salary")
        house_prop = st.number_input("2. House Property Income / Loss (-ve for loan interest)", step=5000.0, key="in_hp")
        business = st.number_input("3. Business / Profession Net Profit (Rs.)", min_value=0.0, step=10000.0, key="in_biz")
        other_sources = st.number_input("4. Other Sources (FD/Saving Interest, Dividend)", min_value=0.0, step=5000.0, key="in_other")
    with col_b:
        stcg = st.number_input("5a. Short Term Capital Gain - 111A", min_value=0.0, step=5000.0, key="in_stcg")
        ltcg = st.number_input("5b. Long Term Capital Gain - 112A", min_value=0.0, step=5000.0, key="in_ltcg")
        deductions = st.number_input("Chapter VI-A Deductions (80C, 80D - Old Regime)", min_value=0.0, step=5000.0, key="in_ded")
        tds_paid = st.number_input("TDS / Advance Tax Paid (Rs.)", min_value=0.0, step=1000.0, key="in_tds")

    if st.button("Calculate Tax, Generate PDF & Save", type="primary"):
        data = {
            "salary": salary, "house_property": house_prop, "business": business,
            "other_sources": other_sources, "stcg": stcg, "ltcg": ltcg,
            "deductions": deductions, "tds_advance_tax": tds_paid
        }
        res_old = compute_regime_tax(data, tax_rules[fy]["Old"], "Old")
        res_new = compute_regime_tax(data, tax_rules[fy]["New"], "New")
        best_regime = "New" if res_new["Total_Tax"] <= res_old["Total_Tax"] else "Old"
        savings = abs(res_old["Total_Tax"] - res_new["Total_Tax"])

        st.success(f"**Best Option: {best_regime} Regime** (Aapki bachat: **Rs. {savings:,.0f}**)")

        comp_df = pd.DataFrame({
            "Particulars": ["Gross Total Income", "Deductions (Ch VI-A)", "Total Taxable Income", "Total Tax (with Cess)", "TDS / Advance Tax", "Net Payable / (Refund)"],
            "Old Regime (Rs.)": [res_old["GTI"], res_old["Deductions"], res_old["Taxable_Income"], res_old["Total_Tax"], res_old["TDS_Paid"], res_old["Net_Payable"]],
            "New Regime (Rs.)": [res_new["GTI"], res_new["Deductions"], res_new["Taxable_Income"], res_new["Total_Tax"], res_new["TDS_Paid"], res_new["Net_Payable"]]
        })
        st.dataframe(comp_df, use_container_width=True, hide_index=True)

        client_info = {"name": client_name or "Client", "pan": client_pan or "N/A", "fy": fy}
        pdf_bytes = generate_computation_pdf(client_info, res_old, res_new, best_regime, st.session_state["rec_itr"])

        st.download_button(
            label="Download Computation of Income (PDF)",
            data=pdf_bytes,
            file_name=f"Computation_{client_info['name']}_{fy}.pdf",
            mime="application/pdf"
        )

        # Save complete row to Google Sheet
        gs_client = get_gsheet_client()
        if gs_client:
            try:
                ws_clients = gs_client.open(SHEET_NAME).worksheet("ITR_Clients")
                ws_clients.append_row([
                    datetime.now().strftime("%Y-%m-%d %H:%M"), fy, client_info["name"],
                    client_info["pan"], st.session_state["rec_itr"], salary, house_prop,
                    business, other_sources, stcg, ltcg, deductions, tds_paid,
                    res_new["GTI"], res_old["Total_Tax"], res_new["Total_Tax"], best_regime
                ])
                st.toast("Client record Google Sheet mein save ho gaya!")
            except Exception as e:
                st.warning(f"PDF ban gaya, lekin Google Sheet save nahi hua: {e}")

# ================= TAB 3: MULTI-YEAR COMPARISON =================
with tab3:
    st.subheader("Client History & 2-3 Saal ka Side-by-Side Comparison")
    df_hist = load_client_history()

    if df_hist.empty:
        st.info("Abhi `ITR_Clients` Google Sheet mein koi record nahi hai, ya Google Sheet connect nahi hui hai.")
    else:
        # Client selector by PAN & Name
        df_hist["Label"] = df_hist["PAN"].astype(str) + " - " + df_hist["Client_Name"].astype(str)
        selected_label = st.selectbox("Client Select Karein (PAN - Name)", sorted(df_hist["Label"].unique()))

        client_df = df_hist[df_hist["Label"] == selected_label].sort_values(by="FY")

        # Side-by-side comparison table (Years as Columns)
        compare_cols = [
            "Salary", "House_Property", "Business", "Other_Sources",
            "STCG", "LTCG", "Deductions", "GTI", "Old_Regime_Tax", "New_Regime_Tax", "TDS_Paid"
        ]
        # Agar same FY mein multiple entries hon toh latest wali lein
        latest_per_fy = client_df.drop_duplicates(subset=["FY"], keep="last").set_index("FY")[compare_cols].T
        st.markdown("### Year-wise Comparison Table")
        st.dataframe(latest_per_fy, use_container_width=True)

        # Load Last Year Data into Tab 2
        st.markdown("---")
        load_fy = st.selectbox("Kis saal ka data Tab 2 mein load karna hai?", client_df["FY"].unique())
        if st.button("Load Selected Year Data into Tab 2"):
            row = client_df[client_df["FY"] == load_fy].iloc[-1]
            st.session_state["in_name"] = str(row["Client_Name"])
            st.session_state["in_pan"] = str(row["PAN"])
            st.session_state["in_salary"] = float(row["Salary"])
            st.session_state["in_hp"] = float(row["House_Property"])
            st.session_state["in_biz"] = float(row["Business"])
            st.session_state["in_other"] = float(row["Other_Sources"])
            st.session_state["in_stcg"] = float(row["STCG"])
            st.session_state["in_ltcg"] = float(row["LTCG"])
            st.session_state["in_ded"] = float(row["Deductions"])
            st.session_state["in_tds"] = float(row["TDS_Paid"])
            st.success(f"FY {load_fy} ka data Tab 2 mein load ho gaya! Ab Tab 2 par jaakar naye saal ke numbers update karein.")
