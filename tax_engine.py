import json
import math
from datetime import datetime, date
from fpdf import FPDF

# Built-in fallback rules (FY 2025-26 / AY 2026-27)
DEFAULT_SURCHARGE = [[5000000, 0], [10000000, 10], [20000000, 15], [999999999, 25]]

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
            "Int_234A_Pct": 1.0,
            "Int_234B_Pct": 1.0,
            "Int_234C_Pct": 1.0,
            "Fee_234F_Low": 1000,
            "Fee_234F_High": 5000,
            "Surcharge_Slabs": DEFAULT_SURCHARGE,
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
            "Int_234A_Pct": 1.0,
            "Int_234B_Pct": 1.0,
            "Int_234C_Pct": 1.0,
            "Fee_234F_Low": 1000,
            "Fee_234F_High": 5000,
            "Surcharge_Slabs": DEFAULT_SURCHARGE,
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


def floor_100(val):
    """Round down to nearest Rs. 100 for Section 234A/B/C interest"""
    return int(max(0, math.floor(val / 100.0) * 100))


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


def parse_date_safe(d_str):
    s = str(d_str or "").strip()
    for fmt in ("%d/%m/%Y", "%d-%m-%Y", "%Y-%m-%d", "%d.%m.%Y"):
        try:
            return datetime.strptime(s, fmt).date()
        except Exception:
            continue
    return None


def get_age_at_fy_end(dob_str, fy_str="2025-26"):
    dob = parse_date_safe(dob_str)
    if not dob:
        return 35
    try:
        y_end = int(fy_str.split("-")[0]) + 1
    except Exception:
        y_end = 2026
    fy_end = date(y_end, 3, 31)
    age = fy_end.year - dob.year - ((fy_end.month, fy_end.day) < (dob.month, dob.day))
    return max(0, age)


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

        surch_raw = row.get("Surcharge_JSON", "")
        try:
            surch_slabs = json.loads(surch_raw) if (isinstance(surch_raw, str) and surch_raw.strip()) else DEFAULT_SURCHARGE
        except Exception:
            surch_slabs = DEFAULT_SURCHARGE

        rules.setdefault(fy, {})[reg] = {
            "Std_Ded": clean_num(row.get("Std_Ded"), 0),
            "Rebate_Limit": clean_num(row.get("Rebate_Limit"), 0),
            "Max_Rebate": clean_num(row.get("Max_Rebate"), 0),
            "Cess_Pct": clean_num(row.get("Cess_Pct"), 4.0),
            "STCG_Rate": clean_num(row.get("STCG_Rate"), 20.0),
            "LTCG_Rate": clean_num(row.get("LTCG_Rate"), 12.5),
            "LTCG_Exemption": clean_num(row.get("LTCG_Exemption"), 125000),
            "Int_234A_Pct": clean_num(row.get("Int_234A_Pct"), 1.0),
            "Int_234B_Pct": clean_num(row.get("Int_234B_Pct"), 1.0),
            "Int_234C_Pct": clean_num(row.get("Int_234C_Pct"), 1.0),
            "Fee_234F_Low": clean_num(row.get("Fee_234F_Low"), 1000),
            "Fee_234F_High": clean_num(row.get("Fee_234F_High"), 5000),
            "Surcharge_Slabs": surch_slabs,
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


def get_surcharge_rate(total_income, surch_slabs):
    """Returns applicable surcharge rate (%) from Google Sheet Surcharge_JSON."""
    for upper, rate in (surch_slabs or DEFAULT_SURCHARGE):
        if total_income <= upper:
            return clean_num(rate, 0.0)
    return 0.0


def calculate_auto_interest(total_tax_liability, tds_paid, advance_tax, total_income,
                            exemption_limit, fy_str, filing_date_str, due_date_str,
                            rule, is_44ad=False, challan_list=None):
    """Auto-calculates Section 234A, 234B, 234C Interest and Section 234F Late Fee using Google Sheet rates."""
    try:
        y1 = int(fy_str.split("-")[0])
    except Exception:
        y1 = 2025
    ay_start = date(y1 + 1, 4, 1)

    due_dt = parse_date_safe(due_date_str) or date(y1 + 1, 7, 31)
    file_dt = parse_date_safe(filing_date_str) or date.today()

    rate_a = clean_num(rule.get("Int_234A_Pct"), 1.0) / 100.0
    rate_b = clean_num(rule.get("Int_234B_Pct"), 1.0) / 100.0
    rate_c = clean_num(rule.get("Int_234C_Pct"), 1.0) / 100.0
    fee_low = int(round(clean_num(rule.get("Fee_234F_Low"), 1000)))
    fee_high = int(round(clean_num(rule.get("Fee_234F_High"), 5000)))

    assessed_tax = max(0.0, total_tax_liability - tds_paid)
    unpaid_for_234a = max(0.0, total_tax_liability - tds_paid - advance_tax)

    # 1. Section 234F (Late Filing Fee)
    fee_234f = 0
    if file_dt > due_dt and total_income > exemption_limit:
        fee_234f = fee_low if total_income <= 500000 else fee_high

    # 2. Section 234A (Late Filing Interest)
    int_234a = 0
    if file_dt > due_dt and unpaid_for_234a > 0:
        months_a = (file_dt.year - due_dt.year) * 12 + (file_dt.month - due_dt.month)
        if file_dt.day > due_dt.day:
            months_a += 1
        months_a = max(1, months_a)
        int_234a = round(floor_100(unpaid_for_234a) * rate_a * months_a)

    # 3. Section 234B (Default in Advance Tax)
    int_234b = 0
    if assessed_tax >= 10000 and advance_tax < (0.90 * assessed_tax):
        shortfall_b = max(0.0, assessed_tax - advance_tax)
        if file_dt >= ay_start:
            months_b = (file_dt.year - ay_start.year) * 12 + (file_dt.month - ay_start.month) + 1
        else:
            months_b = 1
        months_b = max(1, months_b)
        int_234b = round(floor_100(shortfall_b) * rate_b * months_b)

    # 4. Section 234C (Deferment of Advance Tax Installments)
    int_234c = 0
    if assessed_tax >= 10000:
        q1_paid = q2_paid = q3_paid = q4_paid = 0.0
        d_q1 = date(y1, 6, 15)
        d_q2 = date(y1, 9, 15)
        d_q3 = date(y1, 12, 15)
        d_q4 = date(y1 + 1, 3, 15)
        has_adv_challans = False
        for ch in (challan_list or []):
            ch_dt = parse_date_safe(ch.get("date", ""))
            amt = clean_num(ch.get("amount", 0))
            if ch_dt and amt > 0 and ch_dt <= date(y1 + 1, 3, 31):
                has_adv_challans = True
                if ch_dt <= d_q1:
                    q1_paid += amt
                if ch_dt <= d_q2:
                    q2_paid += amt
                if ch_dt <= d_q3:
                    q3_paid += amt
                if ch_dt <= d_q4:
                    q4_paid += amt
        if not has_adv_challans:
            q4_paid = advance_tax

        if is_44ad:
            sf4 = max(0.0, assessed_tax - q4_paid)
            int_234c = round(floor_100(sf4) * rate_c)
        else:
            c1 = round(floor_100(assessed_tax * 0.15 - q1_paid) * (rate_c * 3)) if q1_paid < assessed_tax * 0.12 else 0
            c2 = round(floor_100(assessed_tax * 0.45 - q2_paid) * (rate_c * 3)) if q2_paid < assessed_tax * 0.36 else 0
            c3 = round(floor_100(assessed_tax * 0.75 - q3_paid) * (rate_c * 3)) if q3_paid < assessed_tax * 0.75 else 0
            c4 = round(floor_100(assessed_tax * 1.00 - q4_paid) * rate_c) if q4_paid < assessed_tax else 0
            int_234c = c1 + c2 + c3 + c4

    return int_234a, int_234b, int_234c, fee_234f


def compute_tax_for_regime(data, rule, regime_name, dob_str="", fy_str="2025-26"):
    age = get_age_at_fy_end(dob_str, fy_str)
    slabs = [list(s) for s in rule["Slabs"]]

    # Auto Senior / Super Senior Citizen Slabs for Old Regime
    if regime_name == "Old":
        if age >= 80:
            slabs = [[500000, 0], [1000000, 20], [999999999, 30]]
        elif age >= 60:
            slabs = [[300000, 0], [500000, 5], [1000000, 20], [999999999, 30]]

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
        normal_gti = max(0, gti - stcg - ltcg)
        allowable_ded = min(total_claimed_ded, normal_gti)

    total_income_exact = max(0, gti - allowable_ded)
    total_income_rounded = round_10(total_income_exact)

    normal_income = max(0, total_income_rounded - stcg - ltcg)
    normal_tax, exemption_limit, slab_breakdown = calculate_slab_tax_detailed(normal_income, slabs)

    # Special Rate Tax
    stcg_tax = round(stcg * (rule["STCG_Rate"] / 100.0))
    taxable_ltcg = max(0, ltcg - rule["LTCG_Exemption"])
    ltcg_tax = round(taxable_ltcg * (rule["LTCG_Rate"] / 100.0))
    cg_tax = stcg_tax + ltcg_tax

    # Auto Rebate u/s 87A + Marginal Relief (New Regime)
    rebate = 0
    if normal_income <= rule["Rebate_Limit"]:
        rebate = min(normal_tax, rule["Max_Rebate"])
    elif regime_name == "New":
        excess_inc = normal_income - rule["Rebate_Limit"]
        if normal_tax > excess_inc:
            rebate = round(normal_tax - excess_inc)

    tax_after_rebate = max(0, normal_tax - rebate) + cg_tax

    # Auto Surcharge from Google Sheet Surcharge_JSON
    sr_pct = get_surcharge_rate(total_income_rounded, rule.get("Surcharge_Slabs", DEFAULT_SURCHARGE))
    surcharge = round(tax_after_rebate * (sr_pct / 100.0))

    cess = round((tax_after_rebate + surcharge) * (rule["Cess_Pct"] / 100.0))
    total_tax_liability = tax_after_rebate + surcharge + cess

    # Prepaid Taxes & Auto Interest u/s 234A/B/C/F
    tds_paid = clean_num(data.get("tds_paid", 0))
    advance_tax = clean_num(data.get("advance_tax", 0))
    self_asst_tax = clean_num(data.get("self_asst_tax", 0))

    if data.get("auto_interest", True):
        int_234a, int_234b, int_234c, fee_234f = calculate_auto_interest(
            total_tax_liability=total_tax_liability,
            tds_paid=tds_paid,
            advance_tax=advance_tax,
            total_income=total_income_rounded,
            exemption_limit=exemption_limit,
            fy_str=fy_str,
            filing_date_str=data.get("filing_date", ""),
            due_date_str=data.get("due_date", ""),
            rule=rule,
            is_44ad=data.get("is_44ad", False),
            challan_list=data.get("challan_list", [])
        )
    else:
        int_234a = clean_num(data.get("int_234a", 0))
        int_234b = clean_num(data.get("int_234b", 0))
        int_234c = clean_num(data.get("int_234c", 0))
        fee_234f = clean_num(data.get("fee_234f", 0))

    total_interest = int_234a + int_234b + int_234c + fee_234f
    tax_before_self_asst = total_tax_liability - tds_paid - advance_tax + total_interest
    net_payable_exact = tax_before_self_asst - self_asst_tax
    net_payable_rounded = round_10(net_payable_exact)

    return {
        "regime": regime_name,
        "age": age,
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
        "surcharge": surcharge,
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
        "fee_234f": fee_234f,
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

    # --- 1. TOP ASSESSEE PROFILE GRID ---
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
        if indent > 0:
            pdf.cell(indent, 5, "")
        pdf.cell(130 - indent, 5, safe_txt(label), border=0)
        b1 = "T" if top_line and col1 != "" else 0
        b2 = "T" if top_line and col2 != "" else 0
        pdf.cell(30, 5, safe_txt(col1), border=b1, align="R")
        pdf.cell(30, 5, safe_txt(col2), border=b2, align="R", ln=1)

    if res_selected["gross_salary"] > 0:
        comp_line("Income from Salaries (Chapter IV A)", bold=True)
        comp_line("Gross Salary", col1=fmt_inr(res_selected["gross_salary"]), indent=5)
        comp_line("Less: Standard Deduction u/s 16(ia)", col1=fmt_inr(res_selected["std_ded"]), indent=5)
        comp_line("Net Taxable Salary", col2=fmt_inr(res_selected["net_salary"]), bold=True, indent=5, top_line=True)
        pdf.ln(1)

    if res_selected["hp_rent"] > 0 or res_selected["hp_interest"] > 0:
        comp_line("Income from House Property (Chapter IV C)", bold=True)
        comp_line("Annual Rental Value u/s 23", col1=fmt_inr(res_selected["hp_rent"]), indent=5)
        if res_selected["hp_muni_tax"] > 0:
            comp_line("Less: Municipal Taxes Paid", col1=fmt_inr(res_selected["hp_muni_tax"]), indent=5)
        comp_line("Less: Deduction u/s 24(a) @ 30%", col1=fmt_inr(res_selected["hp_24a"]), indent=5)
        if res_selected["hp_interest"] > 0:
            comp_line("Less: Interest on Borrowed Capital u/s 24(b)", col1=fmt_inr(res_selected["hp_interest"]), indent=5)
        comp_line("Net Income from House Property", col2=fmt_inr(res_selected["net_hp"]), bold=True, indent=5, top_line=True)
        pdf.ln(1)

    if res_selected["business_profit"] > 0:
        comp_line("Income from Business or Profession (Chapter IV D)", bold=True)
        b_label = "Income u/s 44AD / 44ADA (Presumptive)" if data.get("is_44ad") else "Net Profit as per P&L Account"
        comp_line(b_label, col1=fmt_inr(res_selected["business_profit"]), col2=fmt_inr(res_selected["business_profit"]), indent=5)
        pdf.ln(1)

    if res_selected["stcg"] > 0 or res_selected["ltcg"] > 0:
        comp_line("Income from Capital Gains (Chapter IV E)", bold=True)
        if res_selected["stcg"] > 0:
            comp_line("Short Term Capital Gain u/s 111A", col1=fmt_inr(res_selected["stcg"]), indent=5)
        if res_selected["ltcg"] > 0:
            comp_line("Long Term Capital Gain u/s 112A", col1=fmt_inr(res_selected["ltcg"]), indent=5)
        comp_line("Total Capital Gains", col2=fmt_inr(res_selected["stcg"] + res_selected["ltcg"]), bold=True, indent=5)
        pdf.ln(1)

    if res_selected["other_sources"] > 0:
        comp_line("Income from Other Sources (Chapter IV F)", bold=True)
        if data.get("savings_int", 0) > 0:
            comp_line("Interest from Savings Bank A/c", col1=fmt_inr(data.get("savings_int", 0)), indent=5)
        if data.get("fd_int", 0) > 0:
            comp_line("Interest from FD / Others", col1=fmt_inr(data.get("fd_int", 0)), indent=5)
        if data.get("dividend", 0) > 0:
            comp_line("Dividend Income", col1=fmt_inr(data.get("dividend", 0)), indent=5)
        comp_line("Total Income from Other Sources", col2=fmt_inr(res_selected["other_sources"]), bold=True, indent=5, top_line=True)
        pdf.ln(1)

    comp_line("Gross Total Income", col2=fmt_inr(res_selected["gti"]), bold=True, top_line=True)
    pdf.ln(1)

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
        comp_line("Allowable Deduction (New Regime u/s 115BAC - Ch. VI-A not allowed)", col2="0", indent=5)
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
        comp_line("Tax on Capital Gains (111A / 112A)", col2=fmt_inr(res_selected["cg_tax"]))
    if res_selected["rebate"] > 0:
        comp_line("Less: Rebate / Marginal Relief u/s 87A", col2=fmt_inr(-res_selected["rebate"]))
    if res_selected["surcharge"] > 0:
        comp_line("Add: Surcharge", col2=fmt_inr(res_selected["surcharge"]))
    comp_line("Add: Health & Education Cess (HEC) @ 4.00%", col2=fmt_inr(res_selected["cess"]))
    comp_line("Total Tax Liability", col2=fmt_inr(res_selected["total_tax_liability"]), bold=True, top_line=True)

    if res_selected["tds_paid"] > 0:
        comp_line("Less: TDS / TCS Credit", col2=fmt_inr(res_selected["tds_paid"]))
    if res_selected["advance_tax"] > 0:
        comp_line("Less: Advance Tax Paid", col2=fmt_inr(res_selected["advance_tax"]))
    if res_selected["total_interest"] > 0:
        comp_line(
            f"Add: Interest & Fee (234A:{fmt_inr(res_selected['int_234a'])}, "
            f"234B:{fmt_inr(res_selected['int_234b'])}, 234C:{fmt_inr(res_selected['int_234c'])}, "
            f"234F:{fmt_inr(res_selected['fee_234f'])})",
            col2=fmt_inr(res_selected["total_interest"])
        )
    if res_selected["self_asst_tax"] > 0:
        comp_line("Less: Self Assessment Tax u/s 140A", col2=fmt_inr(res_selected["self_asst_tax"]))

    final_amt = res_selected["net_payable_rounded"]
    if final_amt < 0:
        comp_line("Refundable (Round off u/s 288B)", col2=fmt_inr(abs(final_amt)), bold=True, top_line=True)
    else:
        comp_line("Net Tax Payable (Round off u/s 288B)", col2=fmt_inr(final_amt), bold=True, top_line=True)

    pdf.ln(3)

    # --- 4. SLAB-WISE BREAKDOWN ---
    pdf.set_font("Helvetica", "B", 8.5)
    pdf.cell(0, 5, f"Tax calculation on Normal Income of Rs. {fmt_inr(res_selected['normal_income'])}/-", ln=1)
    pdf.set_font("Helvetica", "", 8)
    pdf.cell(0, 4.5, f"Exemption Limit : {fmt_inr(res_selected['exemption_limit'])} (Age: {res_selected.get('age', 35)} yrs)", ln=1)
    if res_selected["slab_breakdown"]:
        for sb in res_selected["slab_breakdown"]:
            pdf.cell(0, 4.5, f"Tax on {fmt_inr(sb['from'])} to {fmt_inr(sb['to'])} = {fmt_inr(sb['amount'])} @ {sb['rate']}% = {fmt_inr(sb['tax'])}", ln=1)
    else:
        pdf.cell(0, 4.5, "Total Normal Income is within basic exemption limit. Tax = 0", ln=1)
    pdf.set_font("Helvetica", "B", 8)
    pdf.cell(0, 5, f"Total Normal Tax = {fmt_inr(res_selected['normal_tax'])}", ln=1)
    pdf.ln(2)

    # --- 5. BALANCE SHEET & P&L ANNEXURE (if filled) ---
    bs = data.get("bs_pl", {})
    if bs and (clean_num(bs.get("tot_assets")) > 0 or clean_num(bs.get("sales")) > 0):
        pdf.add_page()
        pdf.set_font("Helvetica", "B", 9.5)
        pdf.cell(190, 7, f"TRADING, PROFIT & LOSS ACCOUNT AND BALANCE SHEET (FY {fy_str})", border=1, ln=1, align="C", fill=True)
        pdf.ln(2)

        if clean_num(bs.get("sales")) > 0 or clean_num(bs.get("purchases")) > 0:
            pdf.set_font("Helvetica", "B", 8.5)
            pdf.cell(0, 6, "Trading & Profit & Loss Summary", ln=1)
            pl_rows = [
                ("Sales / Gross Receipts", fmt_inr(bs.get("sales", 0))),
                ("Closing Stock", fmt_inr(bs.get("closing_stock", 0))),
                ("Less: Opening Stock", fmt_inr(bs.get("opening_stock", 0))),
                ("Less: Purchases", fmt_inr(bs.get("purchases", 0))),
                ("Less: Direct Expenses", fmt_inr(bs.get("direct_exp", 0))),
                ("Gross Profit", fmt_inr(bs.get("gross_profit", 0))),
                ("Add: Other Business Income", fmt_inr(bs.get("other_biz_inc", 0))),
                ("Less: Indirect Expenses (Rent, Salary, Admin, etc.)", fmt_inr(bs.get("indirect_exp", 0))),
                ("Less: Depreciation", fmt_inr(bs.get("depreciation", 0))),
                ("Net Profit", fmt_inr(bs.get("net_profit", 0))),
            ]
            pdf.set_font("Helvetica", "", 8)
            for lbl, val in pl_rows:
                is_b = lbl in ("Gross Profit", "Net Profit")
                pdf.set_font("Helvetica", "B" if is_b else "", 8)
                pdf.cell(140, 5, lbl, border=1)
                pdf.cell(50, 5, val, border=1, align="R", ln=1)
            pdf.ln(3)

        if clean_num(bs.get("tot_assets")) > 0 or clean_num(bs.get("tot_liab")) > 0:
            pdf.set_font("Helvetica", "B", 8.5)
            pdf.cell(0, 6, "Balance Sheet / Financial Particulars as on 31st March", ln=1)
            pdf.set_font("Helvetica", "B", 8)
            pdf.cell(65, 5, "LIABILITIES", border=1)
            pdf.cell(30, 5, "AMOUNT", border=1, align="R")
            pdf.cell(65, 5, "ASSETS", border=1)
            pdf.cell(30, 5, "AMOUNT", border=1, align="R", ln=1)

            liab_items = [
                ("Proprietor Capital", bs.get("capital", 0)),
                ("Secured Loans", bs.get("secured_loans", 0)),
                ("Unsecured Loans", bs.get("unsecured_loans", 0)),
                ("Sundry Creditors", bs.get("creditors", 0)),
                ("Advances / Other Liabilities", bs.get("other_liab", 0)),
            ]
            asset_items = [
                ("Fixed Assets (Net)", bs.get("fixed_assets", 0)),
                ("Investments (MF / Shares / FD)", bs.get("investments", 0)),
                ("Closing Stock / Inventories", bs.get("closing_stock", 0)),
                ("Sundry Debtors", bs.get("debtors", 0)),
                ("Cash & Bank Balance", clean_num(bs.get("cash_in_hand", 0)) + clean_num(bs.get("bank_bal", 0))),
                ("Loans, Advances & Other Assets", bs.get("other_assets", 0)),
            ]
            pdf.set_font("Helvetica", "", 8)
            max_len = max(len(liab_items), len(asset_items))
            for i in range(max_len):
                l_lbl, l_val = liab_items[i] if i < len(liab_items) else ("", "")
                a_lbl, a_val = asset_items[i] if i < len(asset_items) else ("", "")
                pdf.cell(65, 5, l_lbl, border=1)
                pdf.cell(30, 5, fmt_inr(l_val) if l_lbl else "", border=1, align="R")
                pdf.cell(65, 5, a_lbl, border=1)
                pdf.cell(30, 5, fmt_inr(a_val) if a_lbl else "", border=1, align="R", ln=1)

            pdf.set_font("Helvetica", "B", 8)
            pdf.cell(65, 5, "TOTAL LIABILITIES", border=1)
            pdf.cell(30, 5, fmt_inr(bs.get("tot_liab", 0)), border=1, align="R")
            pdf.cell(65, 5, "TOTAL ASSETS", border=1)
            pdf.cell(30, 5, fmt_inr(bs.get("tot_assets", 0)), border=1, align="R", ln=1)

    # --- 6. SIGNATURE BLOCK ---
    pdf.ln(8)
    pdf.set_font("Helvetica", "", 8.5)
    pdf.cell(95, 5, f"Date: {datetime.now().strftime('%d.%m.%Y')}", align="L")
    pdf.set_font("Helvetica", "B", 8.5)
    pdf.cell(95, 5, "Signature", align="R", ln=1)
    pdf.ln(5)
    pdf.cell(190, 5, f"({safe_txt(profile.get('name', '')).upper()})", align="R", ln=1)

    return bytes(pdf.output())
