from statements.categories import get_category
from statements.transactions import card_name_from_last4, fmt_amount, txn


def _num(value):
    try:
        return float(value)
    except ValueError:
        return 0.0


class ChaseHandler:
    """Chase credit cards.

    Columns: Transaction Date, Post Date, Description, Category, Type, Amount, Memo
    The card is identified by the last 4 digits in the file name (e.g. Chase1234_...).
    """

    @staticmethod
    def parse(rows, filename, settings):
        account = card_name_from_last4(filename, settings, settings["account_names"]["chase"])
        out = []
        for row in rows:
            if len(row) < 6 or row[0].strip().lower() == "transaction date":
                continue
            description = row[2]
            out.append(txn(
                row[0],
                fmt_amount(row[5], make_positive=True),
                description,
                get_category(description, settings),
                account,
                "CREDIT" if _num(row[5]) > 0 else "",
            ))
        return out
