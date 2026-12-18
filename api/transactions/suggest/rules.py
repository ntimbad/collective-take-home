"""Well-known merchants, keyed by normalized name. Matches the whole name or its first words
("delta" matches "delta air lines"). Kept small on purpose: history is the stronger signal."""

MERCHANT_RULES = {
    # travel
    "delta": "travel",
    "united airlines": "travel",
    "american airlines": "travel",
    "southwest airlines": "travel",
    "airbnb": "travel",
    "uber": "travel",
    "lyft": "travel",
    # software
    "figma": "software",
    "github": "software",
    "notion": "software",
    "slack": "software",
    "zoom": "software",
    "adobe": "software",
    "dropbox": "software",
    # meals
    "blue bottle coffee": "meals",
    "starbucks": "meals",
    "doordash": "meals",
    # office
    "staples": "office",
    "office depot": "office",
    "wework": "office",
    # taxes
    "irs": "taxes",
}
