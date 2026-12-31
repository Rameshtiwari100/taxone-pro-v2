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
        ded_dict = dict(usr_dict)
        ded_dict["Section80C"] = min(150000, c80)
        ded_dict["Section80D"] = min(100000, d80)
        ded_dict["Section80TTA"] = min(10000, tta80)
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
    """Generates AY 2026-27 ITD-schema-compliant JSON for ITR-1, ITR-2, ITR-3, ITR-4 (incl. 44AD, 44ADA, 44AE)."""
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
    bs = data.get("bs_pl", {}) or {}

    tds = int(round(res_sel["tds_paid"]))
    adv = int(round(res_sel["advance_tax"]))
    sat = int(round(res_sel["self_asst_tax"]))
    tot_paid = tds + adv + sat
    tot_int = int(round(res_sel["total_interest"]))
    tot_tax_int = int(round(res_sel["total_tax_liability"])) + tot_int
    bal_payable = max(0, int(round(res_sel["net_payable_rounded"])))
    refund_due = max(0, int(round(-res_sel["net_payable_rounded"])))

    intrst_block = {
        "IntrstPayUs234A": int(round(res_sel.get("int_234a", 0))),
        "IntrstPayUs234B": int(round(res_sel.get("int_234b", 0))),
        "IntrstPayUs234C": int(round(res_sel.get("int_234c", 0))),
        "LateFilingFee234F": int(round(res_sel.get("fee_234f", 0)))
    }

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
                        "AssesseeName": assessee_name, "PAN": pan, "Address": addr,
                        "SecondaryAdd": "N", "DOB": dob,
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
                        "IntrstPay": intrst_block,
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

    # -------------------- ITR-4 (AY 2026-27: 44AD / 44ADA / 44AE) --------------------
    if "ITR-4" in itr_form:
        usr_via, ded_via = _base_chap_via(data, res_sel, is_itr1=False)
        os_items = _other_sources_list(data)
        bp_inc = int(round(res_sel["business_profit"]))
        biz_type = data.get("biz_type", "44AD")
        biz_name = str(profile.get("trade_name", "") or "BUSINESS").upper()[:70]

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

        sched_bp = {}
        gst_turnover = 0

        if biz_type == "44ADA":
            ada_dig = int(round(clean_num(data.get("ada_digital", 0))))
            ada_cash = int(round(clean_num(data.get("ada_cash", 0))))
            ada_tot = ada_dig + ada_cash
            gst_turnover = ada_tot
            sched_bp["NatOfBus44ADA"] = [{
                "NameOfBusiness": biz_name,
                "CodeADA": str(data.get("ada_code", "16002"))
            }]
            sched_bp["PersumptiveInc44ADA"] = {
                "GrsReceipt": ada_tot,
                "GrsTrnOverBank44ADA": ada_dig,
                "GrsTotalTrnOverInCash44ADA": ada_cash,
                "GrsTrnOverAnyOthMode44ADA": 0,
                "TotPersumptiveInc44ADA": bp_inc
            }
        elif biz_type == "44AE":
            ae_vehicles = data.get("ae_vehicles", []) or []
            goods_dtls = []
            tot_ae = 0
            for v in ae_vehicles[:10]:
                reg_no = str(v.get("reg_no", "")).upper().replace(" ", "")[:11]
                if not reg_no:
                    continue
                status_flag = str(v.get("status", "OWN")).upper()
                if status_flag not in ("OWN", "LEASE", "HIRED"):
                    status_flag = "OWN"
                tonnage = int(max(0, min(100, round(clean_num(v.get("tonnage", 0))))))
                months = int(max(1, min(12, round(clean_num(v.get("months", 12))))))
                min_inc = (tonnage * 1000 * months) if tonnage > 12 else (7500 * months)
                decl_inc = int(max(min_inc, round(clean_num(v.get("income", min_inc)))))
                tot_ae += decl_inc
                goods_dtls.append({
                    "RegNumberGoodsCarriage": reg_no,
                    "OwnedLeasedHiredFlag": status_flag,
                    "TonnageCapacity": tonnage,
                    "HoldingPeriod": months,
                    "PresumptiveIncome": decl_inc
                })
            final_ae = max(bp_inc, tot_ae)
            sched_bp["NatOfBus44AE"] = [{
                "NameOfBusiness": biz_name,
                "CodeAE": "11008"
            }]
            if goods_dtls:
                sched_bp["GoodsDtlsUs44AE"] = goods_dtls
            sched_bp["PersumptiveInc44AE"] = {
                "TotPersumInc44AE": final_ae,
                "TotalPersumptiveInc": final_ae,
                "IncChargeableUnderBus": final_ae
            }
        else:
            t_dig = int(round(clean_num(data.get("turn_digital", 0))))
            t_cash = int(round(clean_num(data.get("turn_cash", 0))))
            t_tot = t_dig + t_cash
            gst_turnover = t_tot
            p6 = int(round(t_dig * 0.06))
            p8 = max(0, bp_inc - p6)
            sched_bp["NatOfBus44AD"] = [{
                "NameOfBusiness": biz_name,
                "CodeAD": "09028"
            }]
            sched_bp["PersumptiveInc44AD"] = {
                "GrsTotalTrnOver": t_tot,
                "GrsTrnOverBank": t_dig,
                "GrsTotalTrnOverInCash": t_cash,
                "GrsTrnOverAnyOthMode": 0,
                "PersumptiveInc44AD6Per": p6,
                "PersumptiveInc44AD8Per": p8,
                "TotPersumptiveInc44AD": bp_inc
            }

        sched_bp["FinanclPartclrOfBusiness"] = {
            "PartnerMemberOwnCapital": int(round(clean_num(bs.get("capital", 0)))),
            "SecuredLoans": int(round(clean_num(bs.get("secured_loans", 0)))),
            "UnSecuredLoans": int(round(clean_num(bs.get("unsecured_loans", 0)))),
            "Advances": 0,
            "SundryCreditors": int(round(clean_num(bs.get("creditors", 0)))),
            "OthrCurrLiab": int(round(clean_num(bs.get("other_liab", 0)))),
            "TotCapLiabilities": int(round(clean_num(bs.get("tot_liab", 0)))),
            "FixedAssets": int(round(clean_num(bs.get("fixed_assets", 0)))),
            "Investments": int(round(clean_num(bs.get("investments", 0)))),
            "Inventories": int(round(clean_num(bs.get("closing_stock", 0)))),
            "SundryDebtors": int(round(clean_num(bs.get("debtors", 0)))),
            "BalWithBanks": int(round(clean_num(bs.get("bank_bal", 0)))),
            "CashInHand": int(round(clean_num(bs.get("cash_in_hand", 0)))),
            "LoansAndAdvances": 0,
            "OtherAssets": int(round(clean_num(bs.get("other_assets", 0)))),
            "TotalAssets": int(round(clean_num(bs.get("tot_assets", 0))))
        }

        if str(profile.get("gstin", "")).strip() and gst_turnover > 0:
            sched_bp["TurnoverGrsRcptForGSTIN"] = [{
                "GSTINNo": str(profile.get("gstin")).upper().strip(),
                "AmtTurnGrossRcptGSTIN": gst_turnover
            }]
            sched_bp["TotalTurnoverGrsRcptGSTIN"] = gst_turnover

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
                        "AssesseeName": assessee_name, "PAN": pan, "Address": addr,
                        "SecondaryAdd": "N", "DOB": dob, "EmployerCategory": "NA",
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
                        "IntrstPay": intrst_block,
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

    # -------------------- ITR-2 / ITR-3 (AY 2026-27) --------------------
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

    root_obj = {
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

        root_obj["PARTA_BS_Summary"] = {
            "ProprietorCapital": int(round(clean_num(bs.get("capital", 0)))),
            "SecuredLoans": int(round(clean_num(bs.get("secured_loans", 0)))),
            "UnsecuredLoans": int(round(clean_num(bs.get("unsecured_loans", 0)))),
            "SundryCreditors": int(round(clean_num(bs.get("creditors", 0)))),
            "OtherLiabilities": int(round(clean_num(bs.get("other_liab", 0)))),
            "TotalSourcesOfFunds": int(round(clean_num(bs.get("tot_liab", 0)))),
            "FixedAssets": int(round(clean_num(bs.get("fixed_assets", 0)))),
            "Investments": int(round(clean_num(bs.get("investments", 0)))),
            "ClosingStock": int(round(clean_num(bs.get("closing_stock", 0)))),
            "SundryDebtors": int(round(clean_num(bs.get("debtors", 0)))),
            "CashInHand": int(round(clean_num(bs.get("cash_in_hand", 0)))),
            "BankBalance": int(round(clean_num(bs.get("bank_bal", 0)))),
            "OtherAssets": int(round(clean_num(bs.get("other_assets", 0)))),
            "TotalApplicationOfFunds": int(round(clean_num(bs.get("tot_assets", 0))))
        }
        root_obj["Trading_PL_Summary"] = {
            "Sales": int(round(clean_num(bs.get("sales", 0)))),
            "OpeningStock": int(round(clean_num(bs.get("opening_stock", 0)))),
            "Purchases": int(round(clean_num(bs.get("purchases", 0)))),
            "DirectExpenses": int(round(clean_num(bs.get("direct_exp", 0)))),
            "ClosingStock": int(round(clean_num(bs.get("closing_stock", 0)))),
            "GrossProfit": int(round(clean_num(bs.get("gross_profit", 0)))),
            "IndirectExpenses": int(round(clean_num(bs.get("indirect_exp", 0)))),
            "Depreciation": int(round(clean_num(bs.get("depreciation", 0)))),
            "NetProfit": int(round(clean_num(bs.get("net_profit", 0))))
        }
    else:
        part_b_ti["DeductionsUnderScheduleVIA"] = int(round(res_sel["allowable_ded"]))
        part_b_ti["IncChargeableTaxSplRates"] = int(round(res_sel["stcg"] + res_sel["ltcg"]))
        part_b_ti["NetAgricultureIncomeOrOtherIncomeForRate"] = 0
        part_b_ti["LossesOfCurrentYearCarriedFwd"] = 0

    return json.dumps({"ITR": {form_key: root_obj}}, indent=2)


def get_portal_mirror_steps(itr_form, profile, data, res_sel):
    """Returns ITD Portal Schedule-by-Schedule copy-paste guide for all 4 forms."""
    steps = []
    steps.append(("1. Personal Information & Filing Status", [
        ("Assessee Name / PAN", f"{profile.get('name', '').upper()} / {profile.get('pan', '').upper()}"),
        ("Filing Section", "139(1) - On or before due date"),
        ("Tax Regime (Sec 115BAC)", f"{res_sel['regime']} Tax Regime (Age: {res_sel.get('age', 35)} yrs)"),
        ("Form Applicable", itr_form)
    ]))

    inc_rows = []
    if res_sel["gross_salary"] > 0:
        inc_rows.append(("Schedule S — Gross Salary / Std. Ded. 16(ia)", f"Rs. {fmt_inr(res_sel['gross_salary'])} / Rs. {fmt_inr(res_sel['std_ded'])}"))
    if res_sel["hp_rent"] > 0 or res_sel["hp_interest"] > 0:
        inc_rows.append(("Schedule HP — Rent / 24(a) 30% / 24(b) Int.", f"Rs. {fmt_inr(res_sel['hp_rent'])} / Rs. {fmt_inr(res_sel['hp_24a'])} / Rs. {fmt_inr(res_sel['hp_interest'])}"))
    if res_sel["business_profit"] > 0:
        b_type = data.get("biz_type", "44AD")
        if b_type == "44AD":
            inc_rows.append(("Schedule BP (44AD) — Digital / Cash Turnover", f"Rs. {fmt_inr(data.get('turn_digital', 0))} / Rs. {fmt_inr(data.get('turn_cash', 0))}"))
            inc_rows.append(("Schedule BP (44AD) — Total Presumptive Income", f"Rs. {fmt_inr(res_sel['business_profit'])}"))
        elif b_type == "44ADA":
            inc_rows.append(("Schedule BP (44ADA) — Digital / Cash Receipts", f"Rs. {fmt_inr(data.get('ada_digital', 0))} / Rs. {fmt_inr(data.get('ada_cash', 0))}"))
            inc_rows.append(("Schedule BP (44ADA) — Presumptive Income (50%+)", f"Rs. {fmt_inr(res_sel['business_profit'])}"))
        elif b_type == "44AE":
            v_cnt = len([v for v in (data.get("ae_vehicles") or []) if str(v.get("reg_no", "")).strip()])
            inc_rows.append(("Schedule BP (44AE) — Goods Vehicles Declared", f"{v_cnt} Vehicle(s)"))
            inc_rows.append(("Schedule BP (44AE) — Total Presumptive Income", f"Rs. {fmt_inr(res_sel['business_profit'])}"))
        else:
            inc_rows.append(("Schedule BP / Part A-P&L — Net Business Profit", f"Rs. {fmt_inr(res_sel['business_profit'])}"))
    if res_sel["stcg"] > 0 or res_sel["ltcg"] > 0:
        inc_rows.append(("Schedule CG — STCG (111A @ 20%) / LTCG (112A @ 12.5%)", f"Rs. {fmt_inr(res_sel['stcg'])} / Rs. {fmt_inr(res_sel['ltcg'])}"))
    if res_sel["other_sources"] > 0:
        inc_rows.append(("Schedule OS — Savings Int. / FD Int. / Dividend", f"Rs. {fmt_inr(data.get('savings_int', 0))} / Rs. {fmt_inr(data.get('fd_int', 0))} / Rs. {fmt_inr(data.get('dividend', 0))}"))
    inc_rows.append(("Gross Total Income (GTI)", f"Rs. {fmt_inr(res_sel['gti'])}"))
    steps.append(("2. Gross Total Income (Schedules S, HP, BP, CG, OS)", inc_rows))

    bs = data.get("bs_pl", {}) or {}
    if clean_num(bs.get("tot_assets")) > 0 or clean_num(bs.get("sales")) > 0:
        steps.append(("3. Balance Sheet / Financial Particulars (ITR-3 Part A-BS / ITR-4 E20)", [
            ("Capital / Secured Loans / Unsecured Loans", f"Rs. {fmt_inr(bs.get('capital', 0))} / Rs. {fmt_inr(bs.get('secured_loans', 0))} / Rs. {fmt_inr(bs.get('unsecured_loans', 0))}"),
            ("Sundry Creditors / Other Liabilities", f"Rs. {fmt_inr(bs.get('creditors', 0))} / Rs. {fmt_inr(bs.get('other_liab', 0))}"),
            ("Fixed Assets / Investments / Closing Stock", f"Rs. {fmt_inr(bs.get('fixed_assets', 0))} / Rs. {fmt_inr(bs.get('investments', 0))} / Rs. {fmt_inr(bs.get('closing_stock', 0))}"),
            ("Sundry Debtors / Cash in Hand / Bank Balance", f"Rs. {fmt_inr(bs.get('debtors', 0))} / Rs. {fmt_inr(bs.get('cash_in_hand', 0))} / Rs. {fmt_inr(bs.get('bank_bal', 0))}"),
            ("Total Liabilities vs Total Assets", f"Rs. {fmt_inr(bs.get('tot_liab', 0))} vs Rs. {fmt_inr(bs.get('tot_assets', 0))}")
        ]))

    steps.append(("4. Deductions & Tax Computation (Part B-TTI)", [
        ("Allowable Chapter VI-A Deduction", f"Rs. {fmt_inr(res_sel['allowable_ded'])}"),
        ("Total Taxable Income (u/s 288A)", f"Rs. {fmt_inr(res_sel['total_income_rounded'])}"),
        ("Normal Tax + CG Tax - Rebate 87A + Surcharge + Cess", f"Rs. {fmt_inr(res_sel['total_tax_liability'])}"),
        ("Auto Interest & Fee (234A / 234B / 234C / 234F)", f"Rs. {fmt_inr(res_sel['int_234a'])} / Rs. {fmt_inr(res_sel['int_234b'])} / Rs. {fmt_inr(res_sel['int_234c'])} / Rs. {fmt_inr(res_sel['fee_234f'])}"),
        ("Taxes Paid (TDS + Advance + Self Asst.)", f"Rs. {fmt_inr(res_sel['tds_paid'] + res_sel['advance_tax'] + res_sel['self_asst_tax'])}"),
        ("Net Payable / (Refund) u/s 288B", f"Rs. {fmt_inr(res_sel['net_payable_rounded'])}")
    ]))
    return steps
