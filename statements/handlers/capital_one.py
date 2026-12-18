from statements.categories import get_category
from statements.transactions import card_name_from_last4, fmt_amount, txn


class C1VentureHandler:
    """Capital One cards (new export format).

    Columns: Transaction Date, Posted Date, Card No., Description, Category, Debit, Credit
    """

    @staticmethod
    def parse(rows, filename, settings):
        default = settings["account_names"]["c1_venture"]
        out = []
        for row in rows:
            if len(row) < 7 or row[0].strip().lower() == "transaction date":
                continue
            description = row[3]
            amount = row[5] if row[5] else row[6]
            account = card_name_from_last4(row[2].strip(), settings, default) if row[2].strip() else default
            out.append(txn(
                row[0],
                fmt_amount(amount),
                description,
                get_category(description, settings),
                account,
                "" if row[5] else "CREDIT",
            ))
        return out
