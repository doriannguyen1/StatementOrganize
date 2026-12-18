from statements.categories import get_category
from statements.transactions import fmt_amount, txn


class AmexHandler:
    """American Express. Columns: Date, Description, Amount"""

    @staticmethod
    def parse(rows, filename, settings):
        account = settings["account_names"]["amex"]
        out = []
        for row in rows:
            if len(row) < 3 or row[0].strip().lower() == "date":
                continue
            description = row[1]
            out.append(txn(
                row[0],
                fmt_amount(row[2]),
                description,
                get_category(description, settings),
                account,
                "CREDIT" if row[2].strip().startswith("-") else "",
            ))
        return out
