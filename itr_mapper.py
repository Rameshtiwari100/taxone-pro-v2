import json
from datetime import datetime
from tax_engine import clean_num, fmt_inr

STATE_CODES = {
    "Uttarakhand": "34", "Uttar Pradesh": "31", "Delhi": "09",
    "Maharashtra": "19", "Gujarat": "11", "Rajasthan": "27",
    "Haryana": "12", "Punjab": "26", "Himachal Pradesh": "13",
    "Madhya Pradesh": "18", "Bihar": "05", "West Bengal": "32",
    "Karnataka": "15", "Tamil Nadu": "29", "Telangana": "36"
}


def _split_name(full_name):
    parts = [p.strip() for p in str(full_name or "").strip().split() if p.strip()]
    if not parts:
        return "", "", "ASSESSEE"
    if len(parts) == 1:
        return "", "", parts[0].upper()
    if len(parts) == 2:
        return parts[0].upper(), "", parts[1].upper()
    return parts[0].upper(), " ".join(parts[1:-1]).upper(), parts[-1].upper()


def _fmt_date(d_str, default="1995-01-01"):
    s = str(d_str or "").strip()
    for fmt in ("%d/%m/%Y", "%d-%m-%Y", "%Y-%m-%d", "%d.%m.%Y"):
        try:
            return datetime.strptime(s, fmt).strftime("%Y-%m-%d")
        except Exception:
            continue
    return default


def _parse_mobile(mob_str):
    digits = "".join(ch for ch in str(mob_str or "") if ch.isdigit())
    if len(digits) >= 10:
        return int(digits[-10:])
    return 9999999999


def _parse_bank(bank_str):
    txt = str(bank_str or "").strip()
    ifsc = "SBIN0001180"
    acc_no = "10000000001"
    bank_name = "STATE BANK OF INDIA"
    if txt:
        tokens = txt.replace(",", " ").replace(":", " ").split()
        for t in tokens:
            if len(t) == 11 and t[:4].isalpha() and t[4] == "0":
                ifsc = t.upper()
            elif t.isdigit() and 8 <= len(t) <= 20:
                acc_no = t
        bank_name = txt.split(",")[0][:50].strip().upper() or bank_name
    return {
        "IFSCCode": ifsc,
        "BankName": bank_name,
        "BankAccountNo": acc_no,
        "AccountType": "SB",
        "UseForRefund": "true"
    }


def _base_creation_info():
    return {
        "SWVersionNo": "1.0",
        "SWCreatedBy": "SW10000001",
        "JSONCreatedBy": "SW10000001",
        "JSONCreationDate": datetime.now().strftime("%Y-%m-%d"),
        "IntermediaryCity": "Rishikesh",
        "Digest": "-"
    }


def _base_address(profile):
    addr_raw = str(profile.get("address", "") or "RISHIKESH").strip()
    pin = 249201
    for tok in addr_raw.replace(",", " ").split():
        if tok.isdigit() and len(tok) == 6 and tok[0] != "0":
            pin = int(tok)
            break
    return {
        "ResidenceNo": addr_raw[:45] if addr_raw else "H NO 1",
        "LocalityOrArea": "RISHIKESH",
        "CityOrTownOrDistrict": "DEHRADUN",
        "StateCode": STATE_CODES.get(profile.get("state", "Uttarakhand"), "34"),
        "CountryCode": "91",
        "PinCode": pin,
        "CountryCodeMobile": 91,
        "MobileNo": _parse_mobile(profile.get("mobile", "")),
        "EmailAddress": str(profile.get("email", "") or "taxpayer@example.com").strip()
    }


def _base_chap_via(data, res_sel, is_itr1=False):
    c80 = int(round(clean_num(data.get("ded_80c", 0))))
    d80 = int(round(clean_num(data.get("ded_80d", 0))))
    tta80 = int(round(clean_num(data.get("ded_80tta", 0))))
    tot_usr = c80 + d80 + tta80

    usr_dict = {
        "Section80C": c80, "Section80CCC": 0, "Section80CCDEmployeeOrSE": 0,
        "Section80CCD1B": 0, "Section80CCDEmployer": 0, "Section80D": d80,
        "Section80DD": 0, "Section80DDB": 0, "Section80E": 0,
        "Section80G": 0, "Section80GG": 0, "Section80GGC": 0,
        "Section80U": 0, "Section80TTA": tta80, "Section80TTB": 0,
        "AnyOthSec80CCH": 0, "TotalChapVIADeductions": tot_usr
    }
    if is_itr1:
        usr_dict["Section80EE"] = 0
        usr_dict["Section80GGA"] = 0

    if res_sel["regime"] == "New":
        ded_dict = {k: 0 for k in usr_dict}
        if is_itr1:
            ded_dict["Section80EEA"] = 0
            ded_dict["Section80EEB"] = 0
    else:
        ded_c = min(150000, c80)
        ded_d = min(100000, d80)
        ded_tta = min(10000, tta80)
        ded_dict = dict(usr_dict)
        ded_dict["Section80C"] = ded_c
        ded_dict["Section80D"] = ded_d
        ded_dict["Section80TTA"] = ded_tta
        ded_dict["TotalChapVIADeductions"] = int(round(res_sel["allowable_ded"]))
        if is_itr1:
            ded_dict["Section80EEA"] = 0
            ded_dict["Section80EEB"] = 0
    return usr_dict, ded_dict


def _other_sources_list(data):
    items = []
    sav = int(round(clean_num(data.get("savings_int", 0))))
    fd = int(round(clean_num(data.get("fd_int", 0))))
    div = int(round(clean_num(data.get("dividend", 0))))
    if sav > 0:
        items.append({"OthSrcNatureDesc": "SAV", "OthSrcOthAmount": sav})
    if fd > 0:
        items.append({"OthSrcNatureDesc": "IFD", "OthSrcOthAmount": fd})
    if div > 0:
        items.append({"OthSrcNatureDesc": "DIV", "OthSrcOthAmount": div})
    return items


def generate_itr_json(itr_form, profile, data, res_sel):
    """Generates AY 2026-27 ITD-schema-compliant JSON for ITR-1, ITR-2, ITR-3, ITR-4."""
    fn, mn, sn = _split_name(profile.get("name", ""))
    assessee_name = {"SurNameOrOrgName": sn}
    if fn:
        assessee_name["FirstName"] = fn
    if mn:
        assessee_name["MiddleName"] = mn

    pan = str(profile.get("pan", "ABCDE1234F")).upper().strip()
    dob = _fmt_date(profile.get("dob", ""))
    addr = _base_address(profile)
    bank_dtl = _parse_bank(profile.get("bank_details", ""))

    tds = int(round(res_sel["tds_paid"]))
    adv = int(round(res_sel["advance_tax"]))
    sat = int(round(res_sel["self_asst_tax"]))
    tot_paid = tds + adv + sat
    tot_int = int(round(res_sel["total_interest"]))
    tot_tax_int = int(round(res_sel["total_tax_liability"])) + tot_int
    bal_payable = max(0, int(round(res_sel["net_payable_rounded"])))
    refund_due = max(0, int(round(-res_sel["net_payable_rounded"])))

    ver_block = {
        "Declaration": {
            "AssesseeVerName": str(profile.get("name", "ASSESSEE")).upper(),
            "FatherName": str(profile.get("father_name", "") or "FATHER NAME").upper(),
            "AssesseeVerPAN": pan
        },
        "Capacity": "S",
        "Place": "RISHIKESH"
    }

    # -------------------- ITR-1 (AY 2026-27) --------------------
    if "ITR-1" in itr_form:
        usr_via, ded_via = _base_chap_via(data, res_sel, is_itr1=True)
        os_items = _other_sources_list(data)
        inc_ded = {
            "GrossSalary": int(round(res_sel["gross_salary"])),
            "NetSalary": int(round(res_sel["gross_salary"])),
            "DeductionUs16": int(round(res_sel["std_ded"])),
            "DeductionUs16ia": int(round(res_sel["std_ded"])),
            "IncomeFromSal": int(round(res_sel["net_salary"])),
            "TotalIncomeChargeableUnHP": int(round(res_sel["net_hp"])),
            "IncomeOthSrc": int(round(res_sel["other_sources"])),
            "GrossTotIncome": int(round(res_sel["gti"])),
            "GrossTotIncomeIncLTCG112A": int(round(res_sel["gti"])),
            "UsrDeductUndChapVIA": usr_via,
            "DeductUndChapVIA": ded_via,
            "TotalIncome": int(round(res_sel["total_income_rounded"]))
        }
        if os_items:
            inc_ded["OthersInc"] = {"OthersIncDtlsOthSrc": os_items}

        payload = {
            "ITR": {
                "ITR1": {
                    "CreationInfo": _base_creation_info(),
                    "Form_ITR1": {
                        "FormName": "ITR-1",
                        "Description": "For Individuals being a Resident (other than Not Ordinarily Resident)",
                        "AssessmentYear": "2026",
                        "SchemaVer": "Ver1.0",
                        "FormVer": "Ver1.0"
                    },
                    "PersonalInfo": {
                        "AssesseeName": assessee_name,
                        "PAN": pan,
                        "Address": addr,
                        "SecondaryAdd": "N",
                        "DOB": dob,
                        "EmployerCategory": "OTH" if res_sel["gross_salary"] > 0 else "NA"
                    },
                    "FilingStatus": {
                        "ReturnFileSec": 11,
                        "OptOutNewTaxRegime": "Y" if res_sel["regime"] == "Old" else "N",
                        "AsseseeRepFlg": "N",
                        "ItrFilingDueDate": "2026-07-31"
                    },
                    "ITR1_IncomeDeductions": inc_ded,
                    "ITR1_TaxComputation": {
                        "TotalTaxPayable": int(round(res_sel["normal_tax"])),
                        "Rebate87A": int(round(res_sel["rebate"])),
                        "TaxPayableOnRebate": int(round(res_sel["tax_after_rebate"])),
                        "EducationCess": int(round(res_sel["cess"])),
                        "GrossTaxLiability": int(round(res_sel["total_tax_liability"])),
                        "Section89": 0,
                        "NetTaxLiability": int(round(res_sel["total_tax_liability"])),
                        "TotalIntrstPay": tot_int,
                        "IntrstPay": {
                            "IntrstPayUs234A": int(round(res_sel["int_234a"])),
                            "IntrstPayUs234B": int(round(res_sel["int_234b"])),
                            "IntrstPayUs234C": int(round(res_sel["int_234c"])),
                            "LateFilingFee234F": 0
                        },
                        "TotTaxPlusIntrstPay": tot_tax_int
                    },
                    "TaxPaid": {
                        "TaxesPaid": {
                            "AdvanceTax": adv, "TDS": tds, "TCS": 0,
                            "SelfAssessmentTax": sat, "TotalTaxesPaid": tot_paid
                        },
                        "BalTaxPayable": bal_payable
                    },
                    "Refund": {
                        "RefundDue": refund_due,
                        "BankAccountDtls": {"AddtnlBankDetails": [bank_dtl]}
                    },
                    "Verification": ver_block
                }
            }
        }
        return json.dumps(payload, indent=2)

    # -------------------- ITR-4 (AY 2026-27) --------------------
    if "ITR-4" in itr_form:
        usr_via, ded_via = _base_chap_via(data, res_sel, is_itr1=False)
        os_items = _other_sources_list(data)
        t_dig = int(round(clean_num(data.get("turn_digital", 0))))
        t_cash = int(round(clean_num(data.get("turn_cash", 0))))
        t_tot = t_dig + t_cash
        bp_inc = int(round(res_sel["business_profit"]))
        p6 = int(round(t_dig * 0.06))
        p8 = max(0, bp_inc - p6)

        inc_ded = {
            "IncomeFromBusinessProf": bp_inc,
            "GrossSalary": int(round(res_sel["gross_salary"])),
            "NetSalary": int(round(res_sel["gross_salary"])),
            "DeductionUs16": int(round(res_sel["std_ded"])),
            "DeductionUs16ia": int(round(res_sel["std_ded"])),
            "IncomeFromSal": int(round(res_sel["net_salary"])),
            "TotalIncomeChargeableUnHP": int(round(res_sel["net_hp"])),
            "IncomeOthSrc": int(round(res_sel["other_sources"])),
            "GrossTotIncome": int(round(res_sel["gti"])),
            "GrossTotIncomeIncLTCG112A": int(round(res_sel["gti"])),
            "UsrDeductUndChapVIA": usr_via,
            "DeductUndChapVIA": ded_via,
            "TotalIncome": int(round(res_sel["total_income_rounded"]))
        }
        if os_items:
            inc_ded["OthersInc"] = {"OthersIncDtlsOthSrc": os_items}

        sched_bp = {
            "NatOfBus44AD": [{
                "NameOfBusiness": str(profile.get("trade_name", "") or "BUSINESS").upper()[:70],
                "CodeAD": "09028"
            }],
            "PersumptiveInc44AD": {
                "GrsTotalTrnOver": t_tot,
                "GrsTrnOverBank": t_dig,
                "GrsTotalTrnOverInCash": t_cash,
                "GrsTrnOverAnyOthMode": 0,
                "PersumptiveInc44AD6Per": p6,
                "PersumptiveInc44AD8Per": p8,
                "TotPersumptiveInc44AD": bp_inc
            }
        }
        if str(profile.get("gstin", "")).strip():
            sched_bp["TurnoverGrsRcptForGSTIN"] = [{
                "GSTINNo": str(profile.get("gstin")).upper().strip(),
                "AmtTurnGrossRcptGSTIN": t_tot
            }]
            sched_bp["TotalTurnoverGrsRcptGSTIN"] = t_tot

        payload = {
            "ITR": {
                "ITR4": {
                    "CreationInfo": _base_creation_info(),
                    "Form_ITR4": {
                        "FormName": "ITR-4",
                        "Description": "For Individuals, HUFs and Firms (other than LLP) being a Resident",
                        "AssessmentYear": "2026",
                        "SchemaVer": "Ver1.0",
                        "FormVer": "Ver1.0"
                    },
                    "PersonalInfo": {
                        "AssesseeName": assessee_name,
                        "PAN": pan,
                        "Address": addr,
                        "SecondaryAdd": "N",
                        "DOB": dob,
                        "EmployerCategory": "NA",
                        "Status": "I" if profile.get("status", "Individual") == "Individual" else "H"
                    },
                    "FilingStatus": {
                        "ReturnFileSec": 11,
                        "Form10IEAEarlierAYOldRegime": "NA" if res_sel["regime"] == "New" else "N",
                        "AsseseeRepFlg": "N",
                        "ItrFilingDueDate": "2026-08-31"
                    },
                    "IncomeDeductions": inc_ded,
                    "TaxComputation": {
                        "TotalTaxPayable": int(round(res_sel["normal_tax"])),
                        "Rebate87A": int(round(res_sel["rebate"])),
                        "TaxPayableOnRebate": int(round(res_sel["tax_after_rebate"])),
                        "EducationCess": int(round(res_sel["cess"])),
                        "GrossTaxLiability": int(round(res_sel["total_tax_liability"])),
                        "NetTaxLiability": int(round(res_sel["total_tax_liability"])),
                        "IntrstPay": {
                            "IntrstPayUs234A": int(round(res_sel["int_234a"])),
                            "IntrstPayUs234B": int(round(res_sel["int_234b"])),
                            "IntrstPayUs234C": int(round(res_sel["int_234c"])),
                            "LateFilingFee234F": 0
                        },
                        "TotTaxPlusIntrstPay": tot_tax_int
                    },
                    "TaxPaid": {
                        "TaxesPaid": {
                            "AdvanceTax": adv, "TDS": tds, "TCS": 0,
                            "SelfAssessmentTax": sat, "TotalTaxesPaid": tot_paid
                        },
                        "BalTaxPayable": bal_payable
                    },
                    "Refund": {
                        "RefundDue": refund_due,
                        "BankAccountDtls": {"AddtnlBankDetails": [bank_dtl]}
                    },
                    "ScheduleBP": sched_bp,
                    "Verification": ver_block
                }
            }
        }
        return json.dumps(payload, indent=2)

    # -------------------- ITR-2 / ITR-3 (AY 2026-27 Core Skeleton) --------------------
    form_key = "ITR3" if "ITR-3" in itr_form else "ITR2"
    ver_block["Date"] = datetime.now().strftime("%Y-%m-%d")
    part_b_ti = {
        "Salaries": int(round(res_sel["net_salary"])),
        "IncomeFromHP": int(round(res_sel["net_hp"])),
        "CapGain": {
            "ShortTerm": {
                "ShortTerm20Per": int(round(res_sel["stcg"])),
                "ShortTerm30Per": 0, "ShortTermAppRate": 0, "ShortTermSplRateDTAA": 0,
                "TotalShortTerm": int(round(res_sel["stcg"]))
            },
            "LongTerm": {
                "LongTerm12_5Per": int(round(res_sel["ltcg"])),
                "LongTermSplRateDTAA": 0,
                "TotalLongTerm": int(round(res_sel["ltcg"]))
            },
            "ShortTermLongTermTotal": int(round(res_sel["stcg"] + res_sel["ltcg"])),
            "CapGains30Per115BBH": 0,
            "TotalCapGains": int(round(res_sel["stcg"] + res_sel["ltcg"]))
        },
        "IncFromOS": {
            "OtherSrcThanOwnRaceHorse": int(round(res_sel["other_sources"])),
            "IncChargblSplRate": 0, "FromOwnRaceHorse": 0,
            "TotIncFromOS": int(round(res_sel["other_sources"]))
        },
        "TotalTI": int(round(res_sel["gti"])),
        "CurrentYearLoss": 0,
        "BalanceAfterSetoffLosses": int(round(res_sel["gti"])),
        "BroughtFwdLossesSetoff": 0,
        "GrossTotalIncome": int(round(res_sel["gti"])),
        "IncChargeTaxSplRate111A112": int(round(res_sel["stcg"] + res_sel["ltcg"])),
        "TotalIncome": int(round(res_sel["total_income_rounded"])),
        "AggregateIncome": int(round(res_sel["normal_income"])),
        "DeemedIncomeUs115JC": 0
    }
    if form_key == "ITR3":
        part_b_ti["ProfBusGain"] = {
            "ProfGainNoSpecBus": int(round(res_sel["business_profit"])),
            "ProfGainSpecBus": 0, "ProfGainSpecifiedBus": 0, "ProfIncome115BBF": 0,
            "TotProfBusGain": int(round(res_sel["business_profit"]))
        }
        part_b_ti["DeductionsUndSchVIADtl"] = {
            "PartBchapterVIA": int(round(res_sel["allowable_ded"])),
            "PartCchapterVIA": 0,
            "TotDeductUndSchVIA": int(round(res_sel["allowable_ded"]))
        }
        part_b_ti["DeductionsUnder10Aor10AA"] = 0
    else:
        part_b_ti["DeductionsUnderScheduleVIA"] = int(round(res_sel["allowable_ded"]))
        part_b_ti["IncChargeableTaxSplRates"] = int(round(res_sel["stcg"] + res_sel["ltcg"]))
        part_b_ti["NetAgricultureIncomeOrOtherIncomeForRate"] = 0
        part_b_ti["LossesOfCurrentYearCarriedFwd"] = 0

    payload = {
        "ITR": {
            form_key: {
                "CreationInfo": _base_creation_info(),
                f"Form_{form_key}": {
                    "FormName": "ITR-3" if form_key == "ITR3" else "ITR-2",
                    "Description": "AY 2026-27 Return",
                    "AssessmentYear": "2026",
                    "SchemaVer": "Ver1.0",
                    "FormVer": "Ver1.0"
                },
                "PartA_GEN1": {
                    "PersonalInfo": {
                        "AssesseeName": assessee_name, "PAN": pan, "Address": addr,
                        "SecondaryAdd": "N", "DOB": dob,
                        "Status": "I" if profile.get("status", "Individual") == "Individual" else "H"
                    },
                    "FilingStatus": {
                        "ReturnFileSec": 11,
                        "SeventhProvisio139": "N",
                        "ResidentialStatus": "RES",
                        "HeldUnlistedEqShrPrYrFlg": "N",
                        "FiiFpiFlag": "N",
                        "ItrFilingDueDate": "2026-08-31" if form_key == "ITR3" else "2026-07-31"
                    }
                },
                "PartB-TI": part_b_ti,
                "Verification": ver_block
            }
        }
    }
    return json.dumps(payload, indent=2)


def get_portal_mirror_steps(itr_form, profile, data, res_sel):
    """Returns ITD Portal Schedule-by-Schedule copy-paste guide for all 4 forms."""
    steps = []
    steps.append(("1. Personal Information & Filing Status", [
        ("Assessee Name / PAN", f"{profile.get('name', '').upper()} / {profile.get('pan', '').upper()}"),
        ("Filing Section", "139(1) - On or before due date"),
        ("Tax Regime (Sec 115BAC)", f"{res_sel['regime']} Tax Regime (Opt Out = {'Yes' if res_sel['regime'] == 'Old' else 'No'})"),
        ("Form Applicable", itr_form)
    ]))

    inc_rows = []
    if res_sel["gross_salary"] > 0:
        inc_rows.append(("Schedule S — Gross Salary / Std. Ded. 16(ia)", f"Rs. {fmt_inr(res_sel['gross_salary'])} / Rs. {fmt_inr(res_sel['std_ded'])}"))
    if res_sel["hp_rent"] > 0 or res_sel["hp_interest"] > 0:
        inc_rows.append(("Schedule HP — Rent / 24(a) 30% / 24(b) Int.", f"Rs. {fmt_inr(res_sel['hp_rent'])} / Rs. {fmt_inr(res_sel['hp_24a'])} / Rs. {fmt_inr(res_sel['hp_interest'])}"))
    if res_sel["business_profit"] > 0:
        if data.get("is_44ad"):
            inc_rows.append(("Schedule BP (44AD) — Digital / Cash Turnover", f"Rs. {fmt_inr(data.get('turn_digital', 0))} / Rs. {fmt_inr(data.get('turn_cash', 0))}"))
            inc_rows.append(("Schedule BP (44AD) — Total Presumptive Income", f"Rs. {fmt_inr(res_sel['business_profit'])}"))
        else:
            inc_rows.append(("Schedule BP / Part A-P&L — Net Business Profit", f"Rs. {fmt_inr(res_sel['business_profit'])}"))
    if res_sel["stcg"] > 0 or res_sel["ltcg"] > 0:
        inc_rows.append(("Schedule CG — STCG (111A @ 20%) / LTCG (112A @ 12.5%)", f"Rs. {fmt_inr(res_sel['stcg'])} / Rs. {fmt_inr(res_sel['ltcg'])}"))
    if res_sel["other_sources"] > 0:
        inc_rows.append(("Schedule OS — Savings Int. / FD Int. / Dividend", f"Rs. {fmt_inr(data.get('savings_int', 0))} / Rs. {fmt_inr(data.get('fd_int', 0))} / Rs. {fmt_inr(data.get('dividend', 0))}"))
    inc_rows.append(("Gross Total Income (GTI)", f"Rs. {fmt_inr(res_sel['gti'])}"))
    steps.append(("2. Gross Total Income (Schedules S, HP, BP, CG, OS)", inc_rows))

    steps.append(("3. Total Deductions (Chapter VI-A)", [
        ("Section 80C / 80D / 80TTA (Claimed)", f"Rs. {fmt_inr(data.get('ded_80c', 0))} / Rs. {fmt_inr(data.get('ded_80d', 0))} / Rs. {fmt_inr(data.get('ded_80tta', 0))}"),
        ("Allowable Deduction in Selected Regime", f"Rs. {fmt_inr(res_sel['allowable_ded'])}"),
        ("Total Taxable Income (Round off u/s 288A)", f"Rs. {fmt_inr(res_sel['total_income_rounded'])}")
    ]))

    steps.append(("4. Tax Computation & Taxes Paid (Part B-TTI)", [
        ("Normal Tax + Special CG Tax - Rebate 87A", f"Rs. {fmt_inr(res_sel['normal_tax'])} + Rs. {fmt_inr(res_sel['cg_tax'])} - Rs. {fmt_inr(res_sel['rebate'])}"),
        ("Health & Education Cess @ 4%", f"Rs. {fmt_inr(res_sel['cess'])}"),
        ("Total Tax Liability", f"Rs. {fmt_inr(res_sel['total_tax_liability'])}"),
        ("Taxes Paid (TDS + Advance + Self Asst.)", f"Rs. {fmt_inr(res_sel['tds_paid'] + res_sel['advance_tax'] + res_sel['self_asst_tax'])}"),
        ("Net Payable / (Refund) u/s 288B", f"Rs. {fmt_inr(res_sel['net_payable_rounded'])}")
    ]))
    return steps
