import io
import re
from datetime import datetime

import pandas as pd
import streamlit as st

from ai_core import norm_text, parse_date_str, parse_num, read_any_file, style_excel


def _extract_ledger(df: pd.DataFrame) -> tuple[pd.DataFrame, float, float]:
    opening, closing = 0.0, 0.0
    d_pat = re.compile(r"\b\d{1,2}[-/\.]\d{1,2}[-/\.]\d{2,4}\b")
    b_pat = re.compile(r"\b[A-Z]{1,6}[-/]?\d{3,14}\b|\b\d{5,12}\b")
    a_pat = re.compile(r"\b\d{1,3}(?:,\d{2,3})*\.\d{2}\b|\b\d+\.\d{2}\b")
    rows = []

    for _, r in df.iterrows():
        blob = " ".join(norm_text(x) for x in r.tolist() if norm_text(x))
        low = blob.lower()
        if not blob:
            continue
        amts = [parse_num(m.group(0)) for m in a_pat.finditer(blob) if parse_num(m.group(0)) > 0]
        if "opening balance" in low and amts:
            opening = amts[-1]
            continue
        if "closing balance" in low and amts:
            closing = amts[-1]
            continue
        if any(k in low for k in ["total", "page no", "ledger account", "particulars", "run date"]):
            continue
        if not amts:
            continue

        tx_amt = (amts[-2] if len(amts) == 2 else amts[0]) if (len(amts) >= 2 and (low.endswith(("cr", "dr")) or "balance" in low)) else amts[0]
        dm = d_pat.search(blob)
        date_val = parse_date_str(dm.group(0)) if dm else ""

        is_payment = any(w in low for w in ["payment", "receipt", "bank", "neft", "rtgs", "imps", "upi", "chq", "cheque", "cash", "dz"])
        if is_payment:
            rows.append({"type": "Payment", "date": date_val, "bill_no": "", "bill_key": "", "amount": round(tx_amt, 2), "raw": blob[:85]})
        else:
            bills = [m.group(0) for m in b_pat.finditer(blob.upper())]
            bno = bills[-1] if bills else ""
            bkey = re.sub(r"[^A-Z0-9]", "", bno.upper()).lstrip("0")
            rows.append({"type": "Bill", "date": date_val, "bill_no": bno, "bill_key": bkey, "amount": round(tx_amt, 2), "raw": blob[:85]})
    return pd.DataFrame(rows), round(opening, 2), round(closing, 2)


def render_ledger_reco_tab():
    st.subheader("1) Party Ledger Reconciliation")
    st.caption("Bill → Bill No + Amount + Date | Payment → सिर्फ़ Date + Amount | Opening & Closing Difference Check")

    c1, c2 = st.columns(2)
    f1 = c1.file_uploader("Ledger A (आपकी Books)", type=["xlsx", "xls", "csv", "pdf"], key="lr_a")
    f2 = c2.file_uploader("Ledger B (Party Statement)", type=["xlsx", "xls", "csv", "pdf"], key="lr_b")

    if f1 and f2 and st.button("🔍 Reconcile Ledgers", type="primary", use_container_width=True):
        la, op_a, cl_a = _extract_ledger(read_any_file(f1.name, f1.getvalue()))
        lb, op_b, cl_b = _extract_ledger(read_any_file(f2.name, f2.getvalue()))
        if la.empty or lb.empty:
            st.error("दोनों लेजर में से किसी एक में डेटा नहीं मिल सका।")
            return

        used_a, used_b, matched, unmatched = set(), set(), [], []

        # 1) Match Bills: Bill No + Amount + Date
        for i, ra in la[la["type"] == "Bill"].iterrows():
            for j, rb in lb[lb["type"] == "Bill"].iterrows():
                if j in used_b:
                    continue
                same_bill = ra["bill_key"] and rb["bill_key"] and (ra["bill_key"] == rb["bill_key"])
                same_amt = abs(ra["amount"] - rb["amount"]) <= 1.0
                same_dt = (not ra["date"] or not rb["date"] or ra["date"] == rb["date"])
                if same_bill and same_amt:
                    used_a.add(i); used_b.add(j)
                    diff = round(ra["amount"] - rb["amount"], 2)
                    st_lbl = "OK" if (abs(diff) < 0.01 and same_dt) else (f"Date Diff ({ra['date']} vs {rb['date']})" if not same_dt else f"Amt Diff ({diff:+.2f})")
                    matched.append({"Type": "Bill", "Date_A": ra["date"], "Date_B": rb["date"], "Bill_No": ra["bill_no"], "Amt_A": ra["amount"], "Amt_B": rb["amount"], "Diff": diff, "Status": st_lbl})
                    break

        # 2) Match Payments: ONLY Date + Amount
        for i, ra in la[la["type"] == "Payment"].iterrows():
            for j, rb in lb[lb["type"] == "Payment"].iterrows():
                if j in used_b:
                    continue
                if abs(ra["amount"] - rb["amount"]) < 0.01 and (ra["date"] == rb["date"] or not ra["date"] or not rb["date"]):
                    used_a.add(i); used_b.add(j)
                    matched.append({"Type": "Payment", "Date_A": ra["date"], "Date_B": rb["date"], "Bill_No": "-", "Amt_A": ra["amount"], "Amt_B": rb["amount"], "Diff": 0.0, "Status": "OK"})
                    break

        # 3) Unmatched / Difference Finder
        for i, ra in la.iterrows():
            if i not in used_a:
                unmatched.append({"Side": f"Only in {f1.name}", "Type": ra["type"], "Date": ra["date"], "Bill_No": ra["bill_no"], "Amount": ra["amount"], "Details": ra["raw"]})
        for j, rb in lb.iterrows():
            if j not in used_b:
                unmatched.append({"Side": f"Only in {f2.name}", "Type": rb["type"], "Date": rb["date"], "Bill_No": rb["bill_no"], "Amount": rb["amount"], "Details": rb["raw"]})

        df_m, df_u = pd.DataFrame(matched), pd.DataFrame(unmatched)
        sum_df = pd.DataFrame([
            {"Check": "Opening Balance", f1.name: op_a, f2.name: op_b, "Difference": round(op_a - op_b, 2)},
            {"Check": "Closing Balance", f1.name: cl_a, f2.name: cl_b, "Difference": round(cl_a - cl_b, 2)},
            {"Check": "Matched Entries", f1.name: len(df_m), f2.name: len(df_m), "Difference": 0},
            {"Check": "Unmatched / Diff Entries", f1.name: len(la) - len(used_a), f2.name: len(lb) - len(used_b), "Difference": round(df_u["Amount"].sum(), 2) if not df_u.empty else 0.0},
        ])

        t1, t2, t3 = st.tabs(["Opening/Closing Summary", "Matched (Bills & Payments)", "Unmatched / Diff Finder"])
        t1.dataframe(sum_df, use_container_width=True)
        t2.dataframe(df_m, use_container_width=True)
        t3.dataframe(df_u, use_container_width=True)

        buf = io.BytesIO()
        with pd.ExcelWriter(buf, engine="openpyxl") as w:
            sum_df.to_excel(w, sheet_name="Summary_Open_Close", index=False)
            df_m.to_excel(w, sheet_name="Matched_Entries", index=False)
            df_u.to_excel(w, sheet_name="Unmatched_Diff", index=False)
            style_excel(w)
        out_name = f"Party_Ledger_Reco_{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx"
        st.download_button(f"📥 Download Excel ({out_name})", buf.getvalue(), out_name, use_container_width=True)
