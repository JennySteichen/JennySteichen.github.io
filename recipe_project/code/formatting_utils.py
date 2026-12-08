def normalize_meal_type(name: str) -> str:
    """
    Normalize meal directory names:
    - Trim whitespace
    - Title-case
    - Remove a single trailing 's' (plural) where appropriate
    """
    if not name:
        return "Uncategorized"

    name = name.strip().title()

    # Remove a single trailing 's' if it looks like a plural
    if name.endswith("s") and not name.endswith(("Ss", "Us")):
        name = name[:-1]

    return name
