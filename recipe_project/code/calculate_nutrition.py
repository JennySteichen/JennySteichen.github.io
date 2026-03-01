UNIT_TO_GRAMS = {
    ("cup", "peanut butter"): 258,
    ("cup", "puffed amaranth"): 50,
    ("tbsp", "peanut butter"): 16,
}

LOW_CARB_THRESHOLD = 20    # net carbs per serving (g)
LOW_FAT_THRESHOLD = 10     # fat per serving (g)

net_carbs = carbs - fiber - sugar_alcohols

if nutrition["net_carbs_g"] <= LOW_CARB_THRESHOLD:
    tags.add("low-carb")

if nutrition["fat_g"] <= LOW_FAT_THRESHOLD:
    tags.add("low-fat")