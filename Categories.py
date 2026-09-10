# Category keyword mappings for merchant classification
# Format: "Category": [list of keywords to match]

CATEGORIES = {
    "Groceries": [],
    
    "Transportation": [],
    
    "Healthcare": [],
    
    "Gaming/TCG": [],
    
    "Gifts": [],
    
    "Clothing": [],
    
    "Trip": [],
    
    "Anime + Kpop": [],
    
    "Rocks": [],
    
    "Fun": [],
    
    "Vacation": [],
    
    "Fitness": [],
    
    "Housing": [],
    
    "Eating Out": [],
    
    "Misc.": [],
}

def get_category(description):
    """Determine category based on description by checking keyword matches."""
    for category, keywords in CATEGORIES.items():
        if any(keyword in description for keyword in keywords):
            return category
    
    # Special cases
    if "Fronting The Check" in description:
        return "Fronting The Check"
    
    return ""
