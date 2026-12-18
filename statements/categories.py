"""Merchant categorization based on the keyword lists in settings.

Matching is a case-sensitive "contains" check, and categories are tried in
order: the first category with a matching keyword wins.
"""


def match_category(description, settings):
    """Return (category, keyword) for the first match, or ("", "")."""
    for category in settings["categories"]:
        for keyword in category["keywords"]:
            if keyword and keyword in description:
                return category["name"], keyword
    return "", ""


def get_category(description, settings):
    return match_category(description, settings)[0]


def category_names(settings):
    return [c["name"] for c in settings["categories"]]
