from statements.legacy_helpers import cleanBilt, cleanC1
from statements.transactions import txn


def _legacy_parse(rows, clean):
    """Old column-shuffling cleaners. Output rows are written exactly as cleaned."""
    out = []
    for row in rows:
        try:
            cleaned = clean(list(row))
        except IndexError:
            continue
        padded = cleaned + [""] * 3
        out.append(txn(padded[0], padded[1], padded[2], raw=cleaned))
    return out


class C1Handler:
    """Capital One (older export format)."""

    @staticmethod
    def parse(rows, filename, settings):
        return _legacy_parse(rows, cleanC1)


class BiltHandler:
    """Bilt (older export format)."""

    @staticmethod
    def parse(rows, filename, settings):
        return _legacy_parse(rows, cleanBilt)
