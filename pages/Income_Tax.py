import json
from datetime import datetime
from fpdf import FPDF

# Built-in fallback rules (agar Google Sheet connect na ho)
DEFAULT_RULES = {
    "2025-26": {
        "New": {
            "Std_Ded": 75000,
            "Rebate_Limit": 1200000,
            "Max_Rebate": 60000,
            "Cess_Pct": 4.0,
            "STCG_Rate": 20.0,
            "LTCG_Rate": 12.5,
            "LTCG_Exemption": 125000,
            "Slabs": [
                [400000, 0], [800000, 5], [1200000, 10],
                [1600000, 15], [2000000, 20], [2400000, 25], [999999999, 30]
            ]
        },
        "Old": {
            "Std_Ded": 50000,
            "Rebate_Limit": 500000,
            "Max_Rebate": 12500,
            "Cess_Pct": 4.0,
            "STCG_Rate": 20.0,
            "LTCG_Rate": 12.5,
            "LTCG_Exemption": 125000,
            "Slabs": [
                [250000, 0], [500000, 5], [1000000, 20], [999999999, 30]
            ]
        }
    }
}


def clean_num(val, default=0.0):
    try:
        if val is None or val == "":
            return default
        return float(str(val).replace(",", "").strip())
    except Exception:
        return default


def round_10(val):
    """Section 288A / 288B rounding to nearest Rs. 10"""
    return int(round(val / 10.0) * 10)


def fmt_inr(val):
    """Format number in Indian Comma Style (e.g., 10,86,400)"""
    val = int(round(val))
    neg = val < 0
    s = str(abs(val))
    if len(s) <= 3:
        res = s
    else:
        last3 = s[-3:]
        rest = s[:-3]
        parts = []
        while len(rest) > 2:
            parts.append(rest[-2:])
            rest = rest[:-2]
        if rest:
            parts.append(rest)
        res = ",".join(reversed(parts)) + "," + last3
    return f"-{res}" if neg else res


def get_ay_from_fy(fy_str):
    try:
        y1 = int(fy_str.split("-")[0])
        return f"{y1 + 1}-{y1 + 2}", f"31.03.{y1 + 1}"
    except Exception:
        return "2026-2027", "31.03.2026"


def parse_sheet_rules(records):
    rules = {}
    for row in records:
        fy = str(row.get("FY", "")).strip()
        reg = str(row.get("Regime", "")).strip()
        if not fy or not reg:
            continue
        slabs_raw = row.get("Slabs_JSON", "[]")
        try:
            slabs = json.loads(slabs_raw) if isinstance(slabs_raw, str) else slabs_raw
        except Exception:
            slabs = [[400000, 0], [999999999, 30]]
        rules.setdefault(fy, {})[reg] = {
            "Std_Ded": clean_num(row.get("Std_Ded"), 0),
            "Rebate_Limit": clean_num(row.get("Rebate_Limit"), 0),
            "Max_Rebate": clean_num(row.get("Max_Rebate"), 0),
            "Cess_Pct": clean_num(row.get("Cess_Pct"), 4.0),
            "STCG_Rate": clean_num(row.get("STCG_Rate"), 20.0),
            "LTCG_Rate": clean_num(row.get("LTCG_Rate"), 12.5),
            "LTCG_Exemption": clean_num(row.get("LTCG_Exemption"), 125000),
            "Slabs": slabs
        }
    return rules if rules else DEFAULT_RULES


def calculate_slab_tax_detailed(income, slabs):
    """Returns total slab tax and CompuTax-style line-by-line slab breakdown"""
    tax = 0.0
    prev_limit = 0.0
    breakdown = []
    exemption_limit = slabs[0][0] if slabs else 0

    for upper, rate in slabs:
        if income <= prev_limit:
            break
        taxable_in_slab = min(income, upper) - prev_limit
        if taxable_in_slab > 0:
            slab_tax = taxable_in_slab * (rate / 100.0)
            tax += slab_tax
            if rate > 0:
                start_disp = prev_limit + 1 if prev_limit > 0 else 0
                end_disp = min(income, upper)
                breakdown.append({
                    "from": start_disp,
                    "to": end_disp,
                    "amount": taxable_in_slab,
                    "rate": rate,
                    "tax": slab_tax
                })
        prev_limit = upper
    return round(tax), exemption_limit, breakdown


def compute_tax_for_regime(data, rule, regime_name):
    gross_salary = clean_num(data.get("gross_salary", 0))
    std_ded = min(gross_salary, rule["Std_Ded"]) if gross_salary > 0 else 0
    net_salary = max(0, gross_salary - std_ded)

    # House Property (Chapter IV C)
    rent_received = clean_num(data.get("hp_rent", 0))
    muni_tax = clean_num(data.get("hp_muni_tax", 0))
    hp_interest = clean_num(data.get("hp_interest", 0))
    nav = max(0, rent_received - muni_tax)
    ded_24a = round(nav * 0.30) if nav > 0 else 0
    net_hp = nav - ded_24a - hp_interest
    # In New Regime, self-occupied/let-out HP loss cannot be set off against other heads
    if regime_name == "New" and net_hp < 0:
        net_hp_effective = 0
    else:
        net_hp_effective = max(-200000, net_hp)

    # Business (Chapter IV D)
    business_profit = clean_num(data.get("business_profit", 0))

    # Capital Gains (Chapter IV E)
    stcg = clean_num(data.get("stcg_111a", 0))
    ltcg = clean_num(data.get("ltcg_112a", 0))

    # Other Sources (Chapter IV F)
    other_sources = clean_num(data.get("other_sources", 0))

    gti = net_salary + net_hp_effective + business_profit + stcg + ltcg + other_sources

    # Deductions (Chapter VI-A)
    ded_80c = clean_num(data.get("ded_80c", 0))
    ded_80d = clean_num(data.get("ded_80d", 0))
    ded_80tta = clean_num(data.get("ded_80tta", 0))
    ded_other = clean_num(data.get("ded_other", 0))
    total_claimed_ded = ded_80c + ded_80d + ded_80tta + ded_other

    if regime_name == "New":
        allowable_ded = 0.0
    else:
        # Cap deductions at normal income (excluding special rate CG)
        normal_gti = max(0, gti - stcg - ltcg)
        allowable_ded = min(total_claimed_ded, normal_gti)

    total_income_exact = max(0, gti - allowable_ded)
    total_income_rounded = round_10(total_income_exact)

    normal_income = max(0, total_income_rounded - stcg - ltcg)
    normal_tax, exemption_limit, slab_breakdown = calculate_slab_tax_detailed(normal_income, rule["Slabs"])

    # Special Rate Tax
    stcg_tax = round(stcg * (rule["STCG_Rate"] / 100.0))
    taxable_ltcg = max(0, ltcg - rule["LTCG_Exemption"])
    ltcg_tax = round(taxable_ltcg * (rule["LTCG_Rate"] / 100.0))
    cg_tax = stcg_tax + ltcg_tax

    # Rebate u/s 87A (applicable on normal income if total income <= limit)
    rebate = 0
    if normal_income <= rule["Rebate_Limit"]:
        rebate = min(normal_tax, rule["Max_Rebate"])

    tax_after_rebate = max(0, normal_tax - rebate) + cg_tax
    cess = round(tax_after_rebate * (rule["Cess_Pct"] / 100.0))
    total_tax_liability = tax_after_rebate + cess

    # Prepaid Taxes & Interest
    tds_paid = clean_num(data.get("tds_paid", 0))
    advance_tax = clean_num(data.get("advance_tax", 0))
    self_asst_tax = clean_num(data.get("self_asst_tax", 0))
    int_234a = clean_num(data.get("int_234a", 0))
    int_234b = clean_num(data.get("int_234b", 0))
    int_234c = clean_num(data.get("int_234c", 0))
    total_interest = int_234a + int_234b + int_234c

    tax_before_self_asst = total_tax_liability - tds_paid - advance_tax + total_interest
    net_payable_exact = tax_before_self_asst - self_asst_tax
    net_payable_rounded = round_10(net_payable_exact)

    return {
        "regime": regime_name,
        "gross_salary": gross_salary,
        "std_ded": std_ded,
        "net_salary": net_salary,
        "hp_rent": rent_received,
        "hp_muni_tax": muni_tax,
        "hp_nav": nav,
        "hp_24a": ded_24a,
        "hp_interest": hp_interest,
        "net_hp": net_hp_effective,
        "business_profit": business_profit,
        "stcg": stcg,
        "ltcg": ltcg,
        "other_sources": other_sources,
        "gti": gti,
        "claimed_ded": total_claimed_ded,
        "allowable_ded": allowable_ded,
        "total_income_exact": total_income_exact,
        "total_income_rounded": total_income_rounded,
        "normal_income": normal_income,
        "exemption_limit": exemption_limit,
        "slab_breakdown": slab_breakdown,
        "normal_tax": normal_tax,
        "cg_tax": cg_tax,
        "rebate": rebate,
        "tax_after_rebate": tax_after_rebate,
        "cess": cess,
        "total_tax_liability": total_tax_liability,
        "tds_paid": tds_paid,
        "advance_tax": advance_tax,
        "self_asst_tax": self_asst_tax,
        "total_interest": total_interest,
        "int_234a": int_234a,
        "int_234b": int_234b,
        "int_234c": int_234c,
        "net_payable_rounded": net_payable_rounded,
    }


def safe_txt(s):
    return str(s if s is not None else "").encode("latin-1", "replace").decode("latin-1")


class CompuTaxPDF(FPDF):
    def __init__(self, assessee_name, ay_str, pan_no, software_label="TaxOne Pro Computation"):
        super().__init__()
        self.assessee_name = safe_txt(assessee_name).upper()
        self.ay_str = safe_txt(ay_str)
        self.pan_no = safe_txt(pan_no).upper()
        self.software_label = safe_txt(software_label)
        self.set_auto_page_break(auto=True, margin=18)

    def header(self):
        if self.page_no() > 1:
            self.set_font("Helvetica", "B", 8.5)
            self.cell(
                0, 6,
                f"NAME OF ASSESSEE: {self.assessee_name}    A.Y. {self.ay_str}    PAN: {self.pan_no}",
                border="B", ln=1, align="L"
            )
            self.ln(2)

    def footer(self):
        self.set_y(-12)
        self.set_font("Helvetica", "I", 8)
        self.cell(95, 6, f"{self.software_label} [{self.assessee_name}]", align="L")
        self.cell(95, 6, f"Page {self.page_no()}", align="R")


def generate_computax_pdf(profile, data, res_selected, res_other, fy_str, itr_form):
    ay_str, year_ended = get_ay_from_fy(fy_str)
    pdf = CompuTaxPDF(profile.get("name", ""), ay_str, profile.get("pan", ""))
    pdf.add_page()
    pdf.set_margins(10, 10, 10)

    # --- 1. TOP ASSESSEE PROFILE GRID (CompuTax Style) ---
    pdf.set_font("Helvetica", "B", 11)
    pdf.cell(0, 6, safe_txt(profile.get("name", "")).upper(), ln=1, align="L")
    pdf.set_font("Helvetica", "", 8.5)

    def info_row(l1, v1, l2="", v2=""):
        pdf.set_font("Helvetica", "B", 8)
        pdf.cell(32, 5, safe_txt(l1), border=0)
        pdf.set_font("Helvetica", "", 8)
        if l2:
            pdf.cell(72, 5, safe_txt(v1)[:44], border=0)
            pdf.set_font("Helvetica", "B", 8)
            pdf.cell(36, 5, safe_txt(l2), border=0)
            pdf.set_font("Helvetica", "", 8)
            pdf.cell(50, 5, safe_txt(v2)[:30], border=0, ln=1)
        else:
            pdf.multi_cell(158, 4.5, safe_txt(v1), border=0)

    pdf.line(10, pdf.get_y(), 200, pdf.get_y())
    pdf.ln(1.5)
    info_row("Name of Assessee", profile.get("name", "").upper(), "Assessment Year", ay_str)
    info_row("Father's Name", profile.get("father_name", ""), "Year Ended", year_ended)
    info_row("Address", profile.get("address", ""))
    info_row("PAN", profile.get("pan", "").upper(), "Date of Birth", profile.get("dob", ""))
    info_row("Status", profile.get("status", "Individual"), "Residential Status", profile.get("res_status", "Resident"))
    info_row("Gender", profile.get("gender", ""), "Ward / A.O. Code", profile.get("ward", ""))
    info_row("E-Mail", profile.get("email", ""), "Mobile No.", profile.get("mobile", ""))
    if profile.get("trade_name") or profile.get("gstin"):
        info_row("Trade / Business", profile.get("trade_name", ""), "GSTIN No.", profile.get("gstin", ""))
    info_row("ITR Form", itr_form, "Filing Status", profile.get("filing_status", "Original"))
    if profile.get("bank_details"):
        info_row("Bank Details", profile.get("bank_details", ""))

    pdf.ln(1)
    pdf.line(10, pdf.get_y(), 200, pdf.get_y())
    pdf.ln(3)

    # --- 2. COMPUTATION HEADING ---
    regime_title = (
        "Computation of Total Income [As per Section 115BAC (New Tax Regime)]"
        if res_selected["regime"] == "New"
        else "Computation of Total Income [As per Old Tax Regime]"
    )
    pdf.set_fill_color(235, 240, 248)
    pdf.set_font("Helvetica", "B", 9.5)
    pdf.cell(190, 7, regime_title, border=1, ln=1, align="C", fill=True)
    pdf.ln(2)

    def comp_line(label, col1="", col2="", bold=False, indent=0, top_line=False):
        pdf.set_font("Helvetica", "B" if bold else "", 8.5)
        pdf.cell(indent, 5, "")
        pdf.cell(130 - indent, 5, safe_txt(label), border=0)
        b1 = "T" if top_line and col1 != "" else 0
        b2 = "T" if top_line and col2 != "" else 0
        pdf.cell(30, 5, safe_txt(col1), border=b1, align="R")
        pdf.cell(30, 5, safe_txt(col2), border=b2, align="R", ln=1)

    # Chapter IV A - Salary
    if res_selected["gross_salary"] > 0:
        comp_line("Income from Salaries (Chapter IV A)", bold=True)
        comp_line("Gross Salary", col1=fmt_inr(res_selected["gross_salary"]), indent=5)
        comp_line("Less: Standard Deduction u/s 16(ia)", col1=fmt_inr(res_selected["std_ded"]), indent=5)
        comp_line("Net Taxable Salary", col2=fmt_inr(res_selected["net_salary"]), bold=True, indent=5, top_line=True)
        pdf.ln(1)

    # Chapter IV C - House Property
    if res_selected["hp_rent"] > 0 or res_selected["hp_interest"] > 0:
        comp_line("Income from House Property (Chapter IV C)", bold=True)
        if profile.get("hp_address"):
            comp_line(profile.get("hp_address"), indent=5)
        comp_line("Annual Rental Value u/s 23", col1=fmt_inr(res_selected["hp_rent"]), indent=5)
        if res_selected["hp_muni_tax"] > 0:
            comp_line("Less: Municipal Taxes Paid", col1=fmt_inr(res_selected["hp_muni_tax"]), indent=5)
        comp_line("Less: Deduction u/s 24(a) @ 30%", col1=fmt_inr(res_selected["hp_24a"]), indent=5)
        if res_selected["hp_interest"] > 0:
            comp_line("Less: Interest on Borrowed Capital u/s 24(b)", col1=fmt_inr(res_selected["hp_interest"]), indent=5)
        comp_line("Net Income from House Property", col2=fmt_inr(res_selected["net_hp"]), bold=True, indent=5, top_line=True)
        pdf.ln(1)

    # Chapter IV D - Business or Profession
    if res_selected["business_profit"] > 0:
        comp_line("Income from Business or Profession (Chapter IV D)", bold=True)
        b_label = "Income u/s 44AD / 44ADA (Presumptive)" if data.get("is_44ad") else "Net Business / Profession Profit"
        comp_line(b_label, col1=fmt_inr(res_selected["business_profit"]), col2=fmt_inr(res_selected["business_profit"]), indent=5)
        pdf.ln(1)

    # Chapter IV E - Capital Gains
    if res_selected["stcg"] > 0 or res_selected["ltcg"] > 0:
        comp_line("Income from Capital Gains (Chapter IV E)", bold=True)
        if res_selected["stcg"] > 0:
            comp_line("Short Term Capital Gain u/s 111A", col1=fmt_inr(res_selected["stcg"]), indent=5)
        if res_selected["ltcg"] > 0:
            comp_line("Long Term Capital Gain u/s 112A", col1=fmt_inr(res_selected["ltcg"]), indent=5)
        comp_line("Total Capital Gains", col2=fmt_inr(res_selected["stcg"] + res_selected["ltcg"]), bold=True, indent=5)
        pdf.ln(1)

    # Chapter IV F - Other Sources
    if res_selected["other_sources"] > 0:
        comp_line("Income from Other Sources (Chapter IV F)", bold=True)
        if data.get("savings_int", 0) > 0:
            comp_line("Interest from Savings Bank A/c (as per Annexure)", col1=fmt_inr(data.get("savings_int", 0)), indent=5)
        if data.get("fd_int", 0) > 0:
            comp_line("Interest from FD / Others", col1=fmt_inr(data.get("fd_int", 0)), indent=5)
        if data.get("dividend", 0) > 0:
            comp_line("Dividend Income", col1=fmt_inr(data.get("dividend", 0)), indent=5)
        comp_line("Total Income from Other Sources", col2=fmt_inr(res_selected["other_sources"]), bold=True, indent=5, top_line=True)
        pdf.ln(1)

    # Gross Total Income
    comp_line("Gross Total Income", col2=fmt_inr(res_selected["gti"]), bold=True, top_line=True)
    pdf.ln(1)

    # Chapter VI-A Deductions
    comp_line("Less: Deductions (Chapter VI-A)", bold=True)
    if data.get("ded_80c", 0) > 0:
        comp_line("u/s 80C (LIC / ULIP / PPF / ELSS)", col1=fmt_inr(data.get("ded_80c", 0)), indent=5)
    if data.get("ded_80d", 0) > 0:
        comp_line("u/s 80D (Mediclaim / Health Insurance)", col1=fmt_inr(data.get("ded_80d", 0)), indent=5)
    if data.get("ded_80tta", 0) > 0:
        comp_line("u/s 80TTA (Savings Bank Interest)", col1=fmt_inr(data.get("ded_80tta", 0)), indent=5)
    if data.get("ded_other", 0) > 0:
        comp_line("Other Chapter VI-A Deductions", col1=fmt_inr(data.get("ded_other", 0)), indent=5)

    if res_selected["regime"] == "New":
        comp_line(
            "Allowable Deduction (Opted New Tax Regime u/s 115BAC - Ch. VI-A not allowed)",
            col2="0", indent=5
        )
    else:
        comp_line("Allowable Chapter VI-A Deduction", col2=fmt_inr(res_selected["allowable_ded"]), bold=True, indent=5)

    pdf.ln(1)
    comp_line("Total Income", col2=fmt_inr(res_selected["total_income_exact"]), bold=True, top_line=True)
    comp_line("Round off u/s 288A", col2=fmt_inr(res_selected["total_income_rounded"]), bold=True)
    pdf.ln(2)
    pdf.line(10, pdf.get_y(), 200, pdf.get_y())
    pdf.ln(2)

    # --- 3. TAX CALCULATION SUMMARY ---
    comp_line(f"Tax Due (Exemption Limit Rs. {fmt_inr(res_selected['exemption_limit'])})", col2=fmt_inr(res_selected["normal_tax"]))
    if res_selected["cg_tax"] > 0:
        comp_line("Tax on Capital Gains (Special Rates 111A / 112A)", col2=fmt_inr(res_selected["cg_tax"]))
    if res_selected["rebate"] > 0:
        comp_line("Less: Rebate u/s 87A", col2=fmt_inr(-res_selected["rebate"]))
    comp_line("Add: Health & Education Cess (HEC) @ 4.00%", col2=fmt_inr(res_selected["cess"]))
    comp_line("Total Tax Liability", col2=fmt_inr(res_selected["total_tax_liability"]), bold=True, top_line=True)

    if res_selected["tds_paid"] > 0:
        comp_line("Less: TDS / TCS Credit", col2=fmt_inr(res_selected["tds_paid"]))
    if res_selected["advance_tax"] > 0:
        comp_line("Less: Advance Tax Paid", col2=fmt_inr(res_selected["advance_tax"]))
    if res_selected["total_interest"] > 0:
        comp_line("Add: Interest u/s 234A / 234B / 234C", col2=fmt_inr(res_selected["total_interest"]))
    if res_selected["self_asst_tax"] > 0:
        comp_line("Less: Self Assessment Tax u/s 140A", col2=fmt_inr(res_selected["self_asst_tax"]))

    final_amt = res_selected["net_payable_rounded"]
    if final_amt < 0:
        comp_line("Refundable (Round off u/s 288B)", col2=fmt_inr(abs(final_amt)), bold=True, top_line=True)
    else:
        comp_line("Net Tax Payable (Round off u/s 288B)", col2=fmt_inr(final_amt), bold=True, top_line=True)

    pdf.ln(3)

    # --- 4. SLAB-WISE TAX BREAKDOWN BOX ---
    pdf.set_font("Helvetica", "B", 8.5)
    pdf.cell(0, 5, f"Tax calculation on Normal Income of Rs. {fmt_inr(res_selected['normal_income'])}/-", ln=1)
    pdf.set_font("Helvetica", "", 8)
    pdf.cell(0, 4.5, f"Exemption Limit : {fmt_inr(res_selected['exemption_limit'])}", ln=1)
    if res_selected["slab_breakdown"]:
        for sb in res_selected["slab_breakdown"]:
            line_txt = (
                f"Tax on {fmt_inr(sb['from'])} to {fmt_inr(sb['to'])} = "
                f"{fmt_inr(sb['amount'])} @ {sb['rate']}% = {fmt_inr(sb['tax'])}"
            )
            pdf.cell(0, 4.5, line_txt, ln=1)
    else:
        pdf.cell(0, 4.5, "Total Normal Income is within basic exemption limit. Tax = 0", ln=1)
    pdf.set_font("Helvetica", "B", 8)
    pdf.cell(0, 5, f"Total Normal Tax = {fmt_inr(res_selected['normal_tax'])}", ln=1)

    # Regime Comparison Note
    diff = res_other["total_tax_liability"] - res_selected["total_tax_liability"]
    pdf.set_font("Helvetica", "I", 8)
    pdf.cell(
        0, 5,
        f"Note: Alternate ({res_other['regime']} Regime) Total Tax Liability = Rs. {fmt_inr(res_other['total_tax_liability'])} "
        f"(Difference: Rs. {fmt_inr(abs(diff))})",
        ln=1
    )
    pdf.ln(2)

    # --- 5. SECTION 44AD SCHEDULE (if applicable) ---
    if data.get("is_44ad") and (data.get("turn_digital", 0) > 0 or data.get("turn_cash", 0) > 0):
        t_dig = clean_num(data.get("turn_digital", 0))
        t_cash = clean_num(data.get("turn_cash", 0))
        t_tot = t_dig + t_cash
        deem_dig = round(t_dig * 0.06, 2)
        deem_cash = round(t_cash * 0.08, 2)
        np_decl = clean_num(data.get("business_profit", 0))
        np_pct = (np_decl / t_tot * 100.0) if t_tot > 0 else 0

        pdf.set_font("Helvetica", "B", 8.5)
        pdf.cell(0, 6, "Income Declared u/s 44AD - Income From Business", border="T", ln=1)
        pdf.set_font("Helvetica", "", 8)
        rows_44ad = [
            ("Gross Receipts / Turnover (Digital / Banking Mode)", f"{t_dig:,.2f}", ""),
            ("Gross Receipts / Turnover (Cash Mode)", f"{t_cash:,.2f}", ""),
            ("Gross Receipts / Turnover (Total)", f"{t_tot:,.2f}", ""),
            ("Deemed Profit (Digital Mode @ 6.00%)", f"{deem_dig:,.2f}", "6.00%"),
            ("Deemed Profit (Cash Mode @ 8.00%)", f"{deem_cash:,.2f}", "8.00%"),
            ("Net Profit Declared", f"{np_decl:,.2f}", f"{np_pct:.2f}%"),
        ]
        for lbl, v1, v2 in rows_44ad:
            pdf.cell(110, 4.5, lbl)
            pdf.cell(45, 4.5, v1, align="R")
            pdf.cell(35, 4.5, v2, align="R", ln=1)
        pdf.ln(2)

    # --- 6. ANNEXURES: BANK INTEREST, CHALLANS, GST, TIS ---
    bank_int_list = data.get("bank_int_list", [])
    if bank_int_list:
        pdf.set_font("Helvetica", "B", 8.5)
        pdf.cell(0, 6, "Details of Interest From Bank (Annexure)", border="T", ln=1)
        pdf.set_font("Helvetica", "B", 8)
        pdf.cell(20, 5, "S.NO.", border=1, align="C")
        pdf.cell(130, 5, "PARTICULARS (BANK NAME)", border=1)
        pdf.cell(40, 5, "AMOUNT (Rs.)", border=1, align="R", ln=1)
        pdf.set_font("Helvetica", "", 8)
        tot_bi = 0
        for idx, item in enumerate(bank_int_list, 1):
            amt = clean_num(item.get("amount", 0))
            tot_bi += amt
            pdf.cell(20, 5, str(idx), border=1, align="C")
            pdf.cell(130, 5, safe_txt(item.get("bank", "")), border=1)
            pdf.cell(40, 5, fmt_inr(amt), border=1, align="R", ln=1)
        pdf.set_font("Helvetica", "B", 8)
        pdf.cell(150, 5, "TOTAL", border=1, align="R")
        pdf.cell(40, 5, fmt_inr(tot_bi), border=1, align="R", ln=1)
        pdf.ln(2)

    challan_list = data.get("challan_list", [])
    if challan_list:
        pdf.set_font("Helvetica", "B", 8.5)
        pdf.cell(0, 6, "Prepaid Taxes (Advance Tax / Self Assessment Tax / TDS)", border="T", ln=1)
        pdf.set_font("Helvetica", "B", 8)
        pdf.cell(15, 5, "Sr.", border=1, align="C")
        pdf.cell(30, 5, "BSR Code", border=1, align="C")
        pdf.cell(30, 5, "Date", border=1, align="C")
        pdf.cell(35, 5, "Challan No", border=1, align="C")
        pdf.cell(45, 5, "Bank / Type", border=1)
        pdf.cell(35, 5, "Amount", border=1, align="R", ln=1)
        pdf.set_font("Helvetica", "", 8)
        tot_ch = 0
        for idx, ch in enumerate(challan_list, 1):
            amt = clean_num(ch.get("amount", 0))
            tot_ch += amt
            pdf.cell(15, 5, str(idx), border=1, align="C")
            pdf.cell(30, 5, safe_txt(ch.get("bsr", "")), border=1, align="C")
            pdf.cell(30, 5, safe_txt(ch.get("date", "")), border=1, align="C")
            pdf.cell(35, 5, safe_txt(ch.get("challan_no", "")), border=1, align="C")
            pdf.cell(45, 5, safe_txt(ch.get("bank", ""))[:24], border=1)
            pdf.cell(35, 5, fmt_inr(amt), border=1, align="R", ln=1)
        pdf.set_font("Helvetica", "B", 8)
        pdf.cell(155, 5, "TOTAL", border=1, align="R")
        pdf.cell(35, 5, fmt_inr(tot_ch), border=1, align="R", ln=1)
        pdf.ln(2)

    tis_list = data.get("tis_list", [])
    if tis_list:
        pdf.set_font("Helvetica", "B", 8.5)
        pdf.cell(0, 6, "Details of Taxpayer Information Summary (TIS) Reconciliation", border="T", ln=1)
        pdf.set_font("Helvetica", "B", 8)
        pdf.cell(12, 5, "S.No", border=1, align="C")
        pdf.cell(78, 5, "INFORMATION CATEGORY", border=1)
        pdf.cell(35, 5, "TIS VALUE", border=1, align="R")
        pdf.cell(35, 5, "AS PER COMP.", border=1, align="R")
        pdf.cell(30, 5, "DIFFERENCE", border=1, align="R", ln=1)
        pdf.set_font("Helvetica", "", 8)
        for idx, t in enumerate(tis_list, 1):
            tv = clean_num(t.get("tis_val", 0))
            cv = clean_num(t.get("comp_val", 0))
            diff_v = tv - cv
            pdf.cell(12, 5, str(idx), border=1, align="C")
            pdf.cell(78, 5, safe_txt(t.get("category", ""))[:42], border=1)
            pdf.cell(35, 5, fmt_inr(tv), border=1, align="R")
            pdf.cell(35, 5, fmt_inr(cv), border=1, align="R")
            pdf.cell(30, 5, "NIL" if diff_v == 0 else fmt_inr(diff_v), border=1, align="R", ln=1)
        pdf.ln(3)

    # --- 7. SIGNATURE BLOCK ---
    pdf.ln(6)
    pdf.set_font("Helvetica", "", 8.5)
    pdf.cell(95, 5, f"Date: {datetime.now().strftime('%d.%m.%Y')}", align="L")
    pdf.set_font("Helvetica", "B", 8.5)
    pdf.cell(95, 5, "Signature", align="R", ln=1)
    pdf.ln(5)
    pdf.cell(190, 5, f"({safe_txt(profile.get('name', '')).upper()})", align="R", ln=1)

    return bytes(pdf.output())
