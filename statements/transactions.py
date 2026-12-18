"""Shared helpers for building transaction rows."""


def txn(date, amount, description, category="", account="", section="", raw=None):
    """A processed transaction. Keys match the columns shown in the app."""
    return {
        "Date": date,
        "Amount": amount,
        "Description": description,
        "Category": category,
        "Account": account,
        "Section": section,
        "_raw": raw,
    }


def fmt_amount(value, make_positive=False, negate=False):
    """Format an amount string to 2 decimals; leave it alone if it isn't a number."""
    try:
        number = float(str(value).replace(",", "").replace("$", ""))
    except (TypeError, ValueError):
        return value
    if negate:
        number = -number
    if make_positive:
        number = abs(number)
    return f"{number:.2f}"


def card_name_from_last4(text, settings, default):
    """Card name for the first configured last-4 that appears in text."""
    for last4, name in settings.get("cards_by_last4", {}).items():
        if last4 and last4 in text:
            return name
    return default
