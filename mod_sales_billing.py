import io
import random
from datetime import datetime

import pandas as pd
import streamlit as st

from ai_core import norm_text, parse_date_str, parse_num, read_any_file, style_excel


def render_sales_billing_tab():
    st.subheader("3) Automated Sales Billing Generator")
    st.caption("Payment-wise सीक्वेंस बिलिंग | कम Qty (1–2) + ज़्यादा Items | बचा हुआ अमाउंट Cash में")

    c1, c2 = st.columns(2)
    f_pay = c1.file_uploader("Payment Voucher / Day-wise Payment Ledger", type=["xlsx", "xls", "csv", "pdf"], key="sb_pay")
    f_stk = c2.file_uploader("Stock / Item Rate Sheet", type=["xlsx", "xls", "csv"], key="sb_stk")

    b1, b2, b3, b4 = st.columns(4)
    bill_start = b1.number_input("Start Bill No.", min_value=1, value=1, step=1)
    bill_end = b2.number_input("End Bill No.", min_value=1, value=100, step=1)
    max_qty = b3.number_input("Max Qty per Item", min_value=1, max_value=5, value=2, step=1)
    target_total = b4.number_input("Extra Cash Billing Target (₹)", min_value=0.0, value=0.0, step=500.0)

    if f_pay and f_stk and st.button("🧾 Generate Sales Bills", type="primary", use_container_width=True):
        df_p = read_any_file(f_pay.name, f_pay.getvalue())
        df_s = read_any_file(f_stk.name, f_stk.getvalue())

        # Detect payment columns
        pl = {c: str(c).lower() for c in df_p.columns}
        p_dt = next((c for c, l in pl.items() if "date" in l), df_p.columns[0])
        p_amt = next((c for c, l in pl.items() if any(k in l for k in ["amount", "credit", "deposit", "receipt", "amt"])), df_p.columns[-1])
        p_mode = next((c for c, l in pl.items() if any(k in l for k in ["mode", "bank", "party", "particular"])), None)

        # Detect stock columns
        sl = {c: str(c).lower() for c in df_s.columns}
        s_item = next((c for c, l in sl.items() if any(k in l for k in ["item", "product", "name", "particular"])), df_s.columns[0])
        s_rate = next((c for c, l in sl.items() if any(k in l for k in ["rate", "price", "mrp"])), df_s.columns[-1])
        s_gst = next((c for c, l in sl.items() if "gst" in l or "tax" in l), None)

        items = []
        for _, r in df_s.iterrows():
            nm, rt = norm_text(r[s_item]), parse_num(r[s_rate])
            if nm and rt > 0:
                gst = parse_num(r[s_gst]) if s_gst else 18.0
                items.append({"item": nm, "rate": round(rt, 2), "gst": gst if gst > 0 else 18.0})
        if not items:
            st.error("Stock शीट में valid Item और Rate नहीं मिले।")
            return

        bills_out = []
        cur_bill = int(bill_start)

        def build_bill_lines(bill_no: int, b_date: str, mode_name: str, target_amt: float):
            rem = target_amt
            used_items = random.sample(items, min(len(items), max(3, min(10, int(target_amt // 400) + 2))))
            for it in used_items:
                if rem <= 10:
                    break
                qty = random.randint(1, int(max_qty))
                base = round(it["rate"] * qty, 2)
                gross = round(base * (1 + it["gst"] / 100.0), 2)
                if gross <= rem * 1.15:
                    bills_out.append({
                        "Bill_No": bill_no, "Date": b_date, "Payment_Mode": mode_name,
                        "Item_Name": it["item"], "Qty": qty, "Rate": it["rate"],
                        "Taxable_Value": base, "GST_%": it["gst"], "GST_Amount": round(gross - base, 2), "Total_Amount": gross,
                    })
                    rem -= gross

        for _, r in df_p.iterrows():
            if cur_bill > int(bill_end):
                break
            amt = parse_num(r[p_amt])
            if amt <= 0:
                continue
            dt = parse_date_str(r[p_dt])
            mode = norm_text(r[p_mode]) if p_mode else "Bank/UPI"
            build_bill_lines(cur_bill, dt, mode, amt)
            cur_bill += 1

        # Extra remaining amount -> Cash Bills
        rem_cash = float(target_total)
        last_dt = parse_date_str(df_p[p_dt].iloc[-1]) if not df_p.empty else datetime.now().strftime("%Y-%m-%d")
        while rem_cash > 100 and cur_bill <= int(bill_end):
            chunk = min(rem_cash, round(random.uniform(800, 2800), 2))
            build_bill_lines(cur_bill, last_dt, "Cash", chunk)
            rem_cash -= chunk
            cur_bill += 1

        out_df = pd.DataFrame(bills_out)
        st.success(f"कुल **{out_df['Bill_No'].nunique()}** बिल ({len(out_df)} आइटम लाइन्स) तैयार!")
        st.dataframe(out_df, use_container_width=True)

        buf = io.BytesIO()
        with pd.ExcelWriter(buf, engine="openpyxl") as w:
            out_df.to_excel(w, sheet_name="Sales_Bills", index=False)
            style_excel(w)
        out_name = f"Sales_Bills_{bill_start}_to_{cur_bill-1}.xlsx"
        st.download_button(f"📥 Download Sales Excel ({out_name})", buf.getvalue(), out_name, use_container_width=True)
