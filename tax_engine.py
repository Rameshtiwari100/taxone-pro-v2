from fpdf import FPDF

# Built-in fallback rules (agar Google Sheet connected na ho tab bhi app chalega)
DEFAULT_TAX_RULES = {
    "2025-26": {
        "New": {
            "Std_Ded": 75000, "Rebate_Limit": 1200000, "Max_Rebate": 60000, "Cess_Pct": 4,
            "STCG_Rate": 20.0, "LTCG_Rate": 12.5, "LTCG_Exemption": 125000,
            "Slabs": [[400000, 0], [800000, 5], [1200000, 10], [1600000, 15], [2000000, 20], [2400000, 25], [999999999, 30]]
        },
        "Old": {
            "Std_Ded": 50000, "Rebate_Limit": 500000, "Max_Rebate": 12500, "Cess_Pct": 4,
            "STCG_Rate": 20.0, "LTCG_Rate": 12.5, "LTCG_Exemption": 125000,
            "Slabs": [[250000, 0], [500000, 5], [1000000, 20], [999999999, 30]]
        }
    },
    "2026-27": {
        "New": {
            "Std_Ded": 75000, "Rebate_Limit": 1200000, "Max_Rebate": 60000, "Cess_Pct": 4,
            "STCG_Rate": 20.0, "LTCG_Rate": 12.5, "LTCG_Exemption": 125000,
            "Slabs": [[400000, 0], [800000, 5], [1200000, 10], [1600000, 15], [2000000, 20], [2400000, 25], [999999999, 30]]
        },
        "Old": {
            "Std_Ded": 50000, "Rebate_Limit": 500000, "Max_Rebate": 12500, "Cess_Pct": 4,
            "STCG_Rate": 20.0, "LTCG_Rate": 12.5, "LTCG_Exemption": 125000,
            "Slabs": [[250000, 0], [500000, 5], [1000000, 20], [999999999, 30]]
        }
    }
}

def recommend_itr(has_business, is_presumptive, has_cap_gains, multi_house, above_50l, is_director_or_unlisted):
    if has_business and not is_presumptive:
        return "ITR-3", "Normal Business/Profession (P&L aur Balance Sheet) ya F&O trading ke liye ITR-3 zaroori hai."
    if has_business and is_presumptive:
        if has_cap_gains or multi_house or above_50l or is_director_or_unlisted:
            return "ITR-3", "Presumptive business ke saath Capital Gains / 1 se zyada ghar / 50L se zyada income hone par ITR-3 lagega."
        return "ITR-4 (Sugam)", "Presumptive Business/Profession (Sec 44AD/44ADA) aur total income 50 Lakh tak ke liye ITR-4 best hai."
    if has_cap_gains or multi_house or above_50l or is_director_or_unlisted:
        return "ITR-2", "Capital Gains (Shares/Property), 1 se zyada ghar, ya 50 Lakh se zyada income (bina business) ke liye ITR-2 lagega."
    return "ITR-1 (Sahaj)", "Salary, 1 House Property aur Other Sources (50 Lakh tak) ke liye sabse simple form ITR-1 hai."

def calc_slab_tax(taxable_income, slabs):
    tax = 0.0
    prev_limit = 0.0
    for limit, rate in slabs:
        if taxable_income > prev_limit:
            taxable_part = min(taxable_income, limit) - prev_limit
            tax += taxable_part * (rate / 100.0)
            prev_limit = limit
        else:
            break
    return round(tax)

def compute_regime_tax(data, rule, regime_name):
    std_ded = min(data["salary"], rule["Std_Ded"]) if data["salary"] > 0 else 0
    net_salary = max(0, data["salary"] - std_ded)

    hp_income = data["house_property"]
    if regime_name == "New" and hp_income < 0:
        hp_income = 0

    normal_income = max(0, net_salary + hp_income + data["business"] + data["other_sources"])
    stcg = data["stcg"]
    ltcg = data["ltcg"]
    gti = normal_income + stcg + ltcg

    deductions = data["deductions"] if regime_name == "Old" else 0
    taxable_normal = max(0, normal_income - deductions)
    total_taxable_income = taxable_normal + stcg + ltcg

    normal_tax = calc_slab_tax(taxable_normal, rule["Slabs"])
    stcg_tax = round(stcg * (rule.get("STCG_Rate", 20.0) / 100.0))
    ltcg_taxable = max(0, ltcg - rule.get("LTCG_Exemption", 125000))
    ltcg_tax = round(ltcg_taxable * (rule.get("LTCG_Rate", 12.5) / 100.0))

    rebate = 0
    if taxable_normal <= rule["Rebate_Limit"]:
        rebate = min(normal_tax, rule["Max_Rebate"])

    tax_after_rebate = max(0, normal_tax - rebate) + stcg_tax + ltcg_tax
    cess = round(tax_after_rebate * (rule["Cess_Pct"] / 100.0))
    total_tax = tax_after_rebate + cess
    net_payable = total_tax - data["tds_advance_tax"]

    return {
        "Regime": regime_name,
        "Net_Salary": net_salary,
        "House_Property": hp_income,
        "Business": data["business"],
        "Other_Sources": data["other_sources"],
        "STCG": stcg,
        "LTCG": ltcg,
        "GTI": gti,
        "Deductions": deductions,
        "Taxable_Income": total_taxable_income,
        "Normal_Tax": normal_tax,
        "Cap_Gain_Tax": stcg_tax + ltcg_tax,
        "Rebate_87A": rebate,
        "Cess": cess,
        "Total_Tax": total_tax,
        "TDS_Paid": data["tds_advance_tax"],
        "Net_Payable": net_payable
    }

def generate_computation_pdf(client_info, res_old, res_new, best_regime, rec_itr):
    pdf = FPDF()
    pdf.add_page()
    pdf.set_auto_page_break(auto=True, margin=15)

    pdf.set_font("Helvetica", "B", 15)
    pdf.cell(0, 10, "STATEMENT OF TOTAL INCOME & TAX COMPUTATION", ln=True, align="C")
    pdf.set_font("Helvetica", "", 10)
    pdf.cell(0, 6, f"Financial Year: {client_info['fy']}  |  Recommended Form: {rec_itr}", ln=True, align="C")
    pdf.ln(5)

    pdf.set_fill_color(240, 240, 240)
    pdf.set_font("Helvetica", "B", 10)
    pdf.cell(95, 8, f" Name: {client_info['name']}", border=1, fill=True)
    pdf.cell(95, 8, f" PAN: {client_info['pan']}", border=1, ln=True, fill=True)
    pdf.ln(5)

    pdf.set_font("Helvetica", "B", 10)
    pdf.set_fill_color(220, 230, 241)
    pdf.cell(90, 8, "Particulars", border=1, fill=True)
    pdf.cell(50, 8, "Old Regime (Rs.)", border=1, align="R", fill=True)
    pdf.cell(50, 8, "New Regime (Rs.)", border=1, align="R", ln=True, fill=True)

    rows = [
        ("1. Income from Salary (Net)", res_old["Net_Salary"], res_new["Net_Salary"]),
        ("2. Income from House Property", res_old["House_Property"], res_new["House_Property"]),
        ("3. Business & Profession", res_old["Business"], res_new["Business"]),
        ("4. Capital Gains (STCG + LTCG)", res_old["STCG"] + res_old["LTCG"], res_new["STCG"] + res_new["LTCG"]),
        ("5. Income from Other Sources", res_old["Other_Sources"], res_new["Other_Sources"]),
        ("Gross Total Income (GTI)", res_old["GTI"], res_new["GTI"]),
        ("Less: Chapter VI-A Deductions", res_old["Deductions"], res_new["Deductions"]),
        ("Total Taxable Income", res_old["Taxable_Income"], res_new["Taxable_Income"]),
        ("Tax on Normal Income", res_old["Normal_Tax"], res_new["Normal_Tax"]),
        ("Tax on Capital Gains", res_old["Cap_Gain_Tax"], res_new["Cap_Gain_Tax"]),
        ("Less: Rebate u/s 87A", res_old["Rebate_87A"], res_new["Rebate_87A"]),
        ("Add: Health & Education Cess", res_old["Cess"], res_new["Cess"]),
        ("Total Tax Liability", res_old["Total_Tax"], res_new["Total_Tax"]),
        ("Less: TDS / Advance Tax Paid", res_old["TDS_Paid"], res_new["TDS_Paid"]),
        ("Net Tax Payable / (Refund)", res_old["Net_Payable"], res_new["Net_Payable"]),
    ]

    for label, v_old, v_new in rows:
        is_bold = label in ["Gross Total Income (GTI)", "Total Taxable Income", "Total Tax Liability", "Net Tax Payable / (Refund)"]
        pdf.set_font("Helvetica", "B" if is_bold else "", 9.5)
        pdf.cell(90, 7, f" {label}", border=1)
        pdf.cell(50, 7, f"{v_old:,.0f} ", border=1, align="R")
        pdf.cell(50, 7, f"{v_new:,.0f} ", border=1, align="R", ln=True)

    pdf.ln(6)
    savings = abs(res_old["Total_Tax"] - res_new["Total_Tax"])
    pdf.set_font("Helvetica", "B", 11)
    pdf.cell(0, 8, f"Recommendation: {best_regime} Regime is better (Tax Saving: Rs. {savings:,.0f})", ln=True)

    return bytes(pdf.output())
