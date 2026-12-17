"""Organization labels; these are not access-control boundaries."""
CATEGORIES = {"personal": "Personal", "climate_central": "Climate Central"}
CATEGORY_FILTERS = {"": "All", **CATEGORIES, "unclassified": "Needs classification"}


def normalize_category(value):
    if not isinstance(value, str) or value not in {"", *CATEGORIES}:
        raise ValueError("category must be personal, climate_central or empty")
    return value


def normalize_category_filter(value):
    if not isinstance(value, str) or value not in CATEGORY_FILTERS:
        raise ValueError("unknown category filter")
    return value


def matches_category(metadata, category_filter):
    category_filter = normalize_category_filter(category_filter)
    value = metadata.get("category", "")
    return (not category_filter or (value not in CATEGORIES if category_filter == "unclassified"
                                    else value == category_filter))
