from statements.text import contains
from statements.transactions import fmt_amount, txn

SECTIONS = ["INCOME", "EXPENSES", "TRANSFER IN", "TRANSFER OUT", "OTHER"]


def _apply_rules(description, rules, default):
    """First rule whose keyword (and optional second keyword) is in the description."""
    for rule in rules:
        keyword = rule.get("keyword", "")
        also = rule.get("also_requires", "")
        if keyword and keyword in description and (not also or also in description):
            return rule.get("category", "")
    return default


class AllyHandler:
    """Ally Bank checking. Columns: Date, Time, Amount, Type, Description

    Deposits and withdrawals are sorted into INCOME / EXPENSES / TRANSFER IN /
    TRANSFER OUT / OTHER using the source lists in settings.
    """

    @staticmethod
    def parse(rows, filename, settings):
        ally = settings["ally"]
        account = settings["account_names"]["ally"]
        by_section = {s: [] for s in SECTIONS}

        for row in rows:
            if len(row) < 5:
                continue
            date, amount, kind, description = row[0], row[2], row[3], row[4]

            if contains(kind, "Deposit"):
                # Transfers first: "Zelle payment from" is income, but from yourself it's a transfer.
                if any(contains(description, s) for s in ally["transfer_in_sources"]):
                    section = "TRANSFER IN"
                elif any(contains(description, s) for s in ally["income_sources"]):
                    section = "INCOME"
                else:
                    section = "OTHER"
            elif contains(kind, "Withdrawal"):
                if any(contains(description, s) for s in ally["transfer_out_sources"]):
                    section = "TRANSFER OUT"
                elif any(contains(description, s) for s in ally["expense_sources"]):
                    section = "EXPENSES"
                else:
                    section = "OTHER"
            else:
                continue

            if section == "INCOME":
                t = txn(date, fmt_amount(amount), description,
                        _apply_rules(description, ally["income_rules"], ally["income_default"]),
                        account, section)
            elif section == "TRANSFER IN":
                t = txn(date, fmt_amount(amount), description, "", account, section)
            elif section == "TRANSFER OUT":
                t = txn(date, fmt_amount(amount, make_positive=True), description, "", account, section)
            elif section == "EXPENSES":
                t = txn(date, fmt_amount(amount, make_positive=True), description,
                        _apply_rules(description, ally["expense_rules"], ally["expense_default"]),
                        account, section)
            else:  # OTHER: flip negatives to positive, leave category/account blank
                t = txn(date, fmt_amount(amount, make_positive="-" in amount), description, "", "", section)
            by_section[section].append(t)

        return [t for s in SECTIONS for t in by_section[s]]
