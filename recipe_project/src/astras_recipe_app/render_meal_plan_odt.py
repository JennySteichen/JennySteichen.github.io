"""Render a selected, scaled meal plan as an OpenDocument Text file."""

import re
from collections import OrderedDict
from datetime import date
from pathlib import Path
from typing import Any, Protocol

from odf.opendocument import OpenDocumentText
from odf.style import ParagraphProperties, Style, TextProperties
from odf.table import Table, TableCell, TableColumn, TableRow
from odf.text import A, Bookmark, H, P

from astras_recipe_app.meal_plan import (
    AS_WRITTEN,
    GroceryItem,
    MenuManifest,
    ScaledIngredient,
    ScaledRecipe,
    format_quantity,
)
from astras_recipe_app.render_recipe_html import build_instruction_blocks


class _Document(Protocol):
    styles: Any
    text: Any


def _styled_paragraph(
    doc: _Document,
    name: str,
    *,
    size: str,
    bold: bool = False,
    margin_left: str | None = None,
    text_indent: str | None = None,
    margin_top: str | None = None,
    margin_bottom: str | None = None,
    break_before: str | None = None,
    keep_with_next: bool = False,
) -> str:
    style = Style(name=name, family="paragraph")
    style.addElement(TextProperties(fontsize=size, fontweight="bold" if bold else "normal"))
    paragraph_properties = {}
    if margin_left:
        paragraph_properties["marginleft"] = margin_left
    if text_indent:
        paragraph_properties["textindent"] = text_indent
    if margin_top:
        paragraph_properties["margintop"] = margin_top
    if margin_bottom:
        paragraph_properties["marginbottom"] = margin_bottom
    if break_before:
        paragraph_properties["breakbefore"] = break_before
    if keep_with_next:
        paragraph_properties["keepwithnext"] = "always"
    if paragraph_properties:
        style.addElement(ParagraphProperties(**paragraph_properties))
    doc.styles.addElement(style)
    return name


def _ingredient_text(ingredient: ScaledIngredient) -> str:
    if ingredient.kind == "heading":
        return ingredient.name
    amount = ""
    if ingredient.quantity is not None:
        amount = format_quantity(ingredient.quantity)
        if ingredient.quantity_max is not None:
            amount += f"–{format_quantity(ingredient.quantity_max)}"
        if ingredient.unit:
            amount += (
                f" {_plural_unit(ingredient.quantity_max or ingredient.quantity, ingredient.unit)}"
            )
        amount += " "

    text = f"{amount}{ingredient.name}"
    notes = ingredient.notes
    if notes:  # "chopped pecans" with note "chopped" isn't "chopped pecans (chopped)"
        name_words = set(re.findall(r"[\w-]+", ingredient.name.casefold()))
        kept = [
            part
            for part in notes.split(", ")
            if not set(re.findall(r"[\w-]+", part.casefold())) <= name_words
        ]
        notes = ", ".join(kept) or None
    if (
        ingredient.kind == "to_taste"
        and ingredient.quantity is None
        and not (notes and "to taste" in notes.casefold())
    ):
        notes = ", ".join(filter(None, ["to taste", notes]))
    if notes:
        text += f" ({notes})"
    return text


def _grocery_text(item: GroceryItem) -> str:
    """'5 avocados', 'avocado, sliced (optional, to taste)', '1 (15 ounce) can black beans'."""
    if item.quantity is None:
        text = item.name
    else:
        text = format_quantity(item.quantity)
        if item.unit:
            text += f" {_plural_unit(item.quantity, item.unit)}"
        if item.package:  # "2 (15 ounce) cans"
            size, _, container = item.package.rpartition(" ")
            text += f" {size} {_plural_unit(item.quantity, container)}".rstrip()
        name = item.name if item.package else _plural_name(item.name, item.quantity, item.unit)
        text += f" {name}"
    if item.quantity is None and item.package:
        text = f"{item.package} {text}"
    if item.details:
        text += ", " + ", ".join(item.details)
    flags = [flag for flag, on in (("optional", item.optional), ("to taste", item.to_taste)) if on]
    if flags:
        text += f" ({', '.join(flags)})"
    return text


# How a unit is written for people: "l" alone looks like the number 1 or a capital I.
_UNIT_WORDS = {"l": ("liter", "liters")}


def _plural_unit(quantity: float, unit: str) -> str:
    if unit in _UNIT_WORDS:
        return _UNIT_WORDS[unit][quantity > 1]
    if quantity <= 1:
        return unit
    return {
        "bunch": "bunches",
        "can": "cans",
        "clove": "cloves",
        "cup": "cups",
        "jar": "jars",
        "package": "packages",
        "pint": "pints",
        "quart": "quarts",
        "stalk": "stalks",
        "stick": "sticks",
    }.get(unit, unit)


def _plural_name(name: str, quantity: float, unit: str | None) -> str:
    if quantity <= 1 or unit or "(" in name or "," in name:
        if quantity > 1 and unit is None:
            return re.sub(r"\)\s+can\b", ") cans", name, count=1, flags=re.IGNORECASE)
        return name
    if name.endswith("s"):
        return name
    if name.endswith(("x", "z", "ch", "sh")):
        return f"{name}es"
    if name.endswith("y") and len(name) > 1 and name[-2] not in "aeiou":
        return f"{name[:-1]}ies"
    return f"{name}s"


def _add_note_lines(
    doc: _Document, lines: list[str], empty_text: str, paragraph_style: str
) -> None:
    for line in lines or [empty_text]:
        doc.text.addElement(P(stylename=paragraph_style, text=f"• {line}"))


def _grocery_columns(items: list[GroceryItem]) -> tuple[list[tuple[str, list[GroceryItem]]], ...]:
    """
    Two columns read top to bottom, then left to right, in store-section order:
    the first takes whole sections until about half the lines are in it.
    """
    grouped: OrderedDict[str, list[GroceryItem]] = OrderedDict()
    for item in items:
        grouped.setdefault(item.category, []).append(item)
    if len(grouped) == 1:  # one group (a single recipe, no sections): split it in two
        ((category, category_items),) = grouped.items()
        half = (len(category_items) + 1) // 2
        second = [("", category_items[half:])] if category_items[half:] else []
        return [(category, category_items[:half])], second

    first: list[tuple[str, list[GroceryItem]]] = []
    second: list[tuple[str, list[GroceryItem]]] = []
    lines = sum(len(group) + 1 for group in grouped.values())  # +1 for each heading
    filled = 0
    for category, category_items in grouped.items():
        size = len(category_items) + 1
        # Move to the second column once adding this section would pass the middle
        # by more than leaving it out falls short.
        if second or (first and abs(filled + size - lines / 2) > abs(filled - lines / 2)):
            second.append((category, category_items))
        else:
            first.append((category, category_items))
            filled += size
    return first, second


def render_meal_plan_odt(
    manifest: MenuManifest,
    recipes: list[ScaledRecipe],
    groceries: list[GroceryItem],
    printed_date: date,
    output_path: Path,
    recipe_links: dict[str, str] | None = None,
) -> None:
    """
    Create the ODT output, including a two-column aggregated grocery list.
    recipe_links maps menu item labels to the recipe ids they link to.
    """
    recipe_links = recipe_links or {}
    doc = OpenDocumentText()
    title_style = _styled_paragraph(doc, "MealPlanTitle", size="20pt", bold=True)
    body_style = _styled_paragraph(doc, "MealPlanBody", size="12pt", margin_bottom="0.04in")
    section_style = _styled_paragraph(
        doc,
        "MealPlanSection",
        size="14pt",
        bold=True,
        margin_top="0.18in",
        margin_bottom="0.12in",
        keep_with_next=True,
    )
    page_break_style = _styled_paragraph(
        doc,
        "MealPlanPageBreakSection",
        size="14pt",
        bold=True,
        margin_top="0.18in",
        margin_bottom="0.12in",
        break_before="page",
        keep_with_next=True,
    )
    recipe_style = _styled_paragraph(
        doc,
        "MealPlanRecipe",
        size="13pt",
        bold=True,
        margin_top="0.2in",
        margin_bottom="0.08in",
        keep_with_next=True,
    )
    subsection_style = _styled_paragraph(
        doc,
        "MealPlanSubsection",
        size="12pt",
        bold=True,
        margin_top="0.12in",
        margin_bottom="0.05in",
        keep_with_next=True,
    )
    meal_heading_style = _styled_paragraph(
        doc,
        "MealPlanMealHeading",
        size="12pt",
        bold=True,
        margin_left="0.25in",
        margin_top="0.1in",
        margin_bottom="0.04in",
        keep_with_next=True,
    )
    menu_bullet_style = _styled_paragraph(
        doc,
        "MealPlanMenuBullet",
        size="12pt",
        margin_left="0.55in",
        text_indent="-0.2in",
        margin_bottom="0.03in",
    )
    ingredient_bullet_style = _styled_paragraph(
        doc,
        "MealPlanIngredientBullet",
        size="12pt",
        margin_left="0.5in",
        text_indent="-0.2in",
        margin_bottom="0.03in",
    )
    direction_style = _styled_paragraph(
        doc,
        "MealPlanDirection",
        size="12pt",
        margin_left="0.5in",
        text_indent="-0.24in",
        margin_bottom="0.06in",
    )
    instruction_note_style = _styled_paragraph(
        doc,
        "MealPlanInstructionNote",
        size="12pt",
        margin_left="0.5in",
        margin_bottom="0.07in",
    )
    note_bullet_style = _styled_paragraph(
        doc,
        "MealPlanNoteBullet",
        size="12pt",
        margin_left="0.32in",
        text_indent="-0.16in",
        margin_bottom="0.04in",
    )
    grocery_heading_style = _styled_paragraph(
        doc,
        "GrocerySection",
        size="12pt",
        bold=True,
        margin_top="0.08in",
        margin_bottom="0.03in",
        keep_with_next=True,
    )
    grocery_bullet_style = _styled_paragraph(
        doc,
        "GroceryBullet",
        size="12pt",
        margin_left="0.22in",
        text_indent="-0.15in",
        margin_bottom="0.02in",
    )

    def add_recipe_body(scaled: ScaledRecipe) -> None:
        """Yield line, ingredients, scale notes and directions of one recipe."""
        if scaled.yield_source == AS_WRITTEN:
            yield_text = "Amounts as written (the recipe gives no servings)"
        else:
            factor = f"{scaled.scale_factor:.2f}".rstrip("0").rstrip(".")
            yield_note = ""
            if scaled.yield_source != "recipe":
                yield_note = f" ({scaled.yield_source}"
                if scaled.yield_note:
                    yield_note += f": {scaled.yield_note}"
                yield_note += ")"
            yield_text = (
                f"Original: {format_quantity(scaled.original_servings)} servings{yield_note} | "
                f"Planned: {scaled.target_servings} servings | Scale factor: {factor}x"
            )
        doc.text.addElement(P(stylename=body_style, text=yield_text))
        doc.text.addElement(P(stylename=subsection_style, text="Ingredients"))
        for ingredient in scaled.ingredients:
            text = _ingredient_text(ingredient)
            if ingredient.kind == "heading":
                doc.text.addElement(P(stylename=subsection_style, text=text))
            else:
                doc.text.addElement(P(stylename=ingredient_bullet_style, text=f"• {text}"))
        if scaled.scale_notes:
            doc.text.addElement(P(stylename=subsection_style, text="Scale notes"))
            _add_note_lines(doc, scaled.scale_notes, "", note_bullet_style)
        doc.text.addElement(P(stylename=subsection_style, text="Directions"))
        instructions = scaled.recipe.get("instructions", [])
        if not isinstance(instructions, list):
            instructions = []
        step_number = 0
        for block in build_instruction_blocks(instructions):
            if block["type"] == "heading":
                doc.text.addElement(P(stylename=subsection_style, text=block["text"]))
            elif block["type"] == "note":
                doc.text.addElement(P(stylename=instruction_note_style, text=block["text"]))
            else:
                step_number += 1
                doc.text.addElement(
                    P(stylename=direction_style, text=f"{step_number}. {block['text']}")
                )

    printed_label = printed_date.strftime("%B %d, %Y").replace(" 0", " ")
    if manifest.is_single_recipe and len(recipes) == 1:
        # One recipe: the recipe, then its grocery list. No menu page.
        heading = H(outlinelevel=1, stylename=title_style)
        heading.addElement(Bookmark(name=str(recipes[0].recipe["id"])))
        heading.addText(str(recipes[0].recipe.get("title", "Untitled recipe")))
        doc.text.addElement(heading)
        doc.text.addElement(P(stylename=body_style, text=f"Printed: {printed_label}"))
        add_recipe_body(recipes[0])
        doc.text.addElement(H(outlinelevel=2, stylename=page_break_style, text="Grocery List"))
        _add_grocery_table(doc, groceries, grocery_heading_style, grocery_bullet_style)
        _save(doc, output_path)
        return

    title = "Weekly Meal Plan" if manifest.duration_days == 7 else "Meal Plan"
    doc.text.addElement(H(outlinelevel=1, stylename=title_style, text=title))
    days = f"{manifest.duration_days}-day menu · " if manifest.duration_days else ""
    doc.text.addElement(
        P(
            stylename=body_style,
            text=f"{days}{manifest.target_servings} servings · Printed: {printed_label}",
        )
    )

    doc.text.addElement(H(outlinelevel=2, stylename=section_style, text="1. Menu"))
    for meal, entries in manifest.menu.items():
        doc.text.addElement(P(stylename=meal_heading_style, text=meal))
        if not entries:
            doc.text.addElement(P(stylename=menu_bullet_style, text="• No menu items supplied."))
        for entry in entries:
            paragraph = P(stylename=menu_bullet_style)
            paragraph.addText("• ")
            recipe_id = recipe_links.get(entry)
            if recipe_id:
                link = A(href=f"#{recipe_id}")
                link.addText(entry)
                paragraph.addElement(link)
            else:
                paragraph.addText(entry)
            doc.text.addElement(paragraph)

    doc.text.addElement(H(outlinelevel=2, stylename=page_break_style, text="2. Recipes"))
    for scaled in recipes:
        title = scaled.recipe.get("title", "Untitled recipe")
        recipe_heading = H(outlinelevel=3, stylename=recipe_style)
        recipe_heading.addElement(Bookmark(name=str(scaled.recipe["id"])))
        recipe_heading.addText(str(title))
        doc.text.addElement(recipe_heading)
        add_recipe_body(scaled)

    doc.text.addElement(H(outlinelevel=2, stylename=page_break_style, text="3. Grocery List"))
    _add_grocery_table(doc, groceries, grocery_heading_style, grocery_bullet_style)
    _save(doc, output_path)


def _add_grocery_table(
    doc: _Document, groceries: list[GroceryItem], heading_style: str, bullet_style: str
) -> None:
    table = Table(name="GroceryList")
    table.addElement(TableColumn())
    table.addElement(TableColumn())
    row = TableRow()
    for categories in _grocery_columns(groceries):
        cell = TableCell()
        if not categories:
            cell.addElement(P(text=""))
        for category, category_items in categories:
            if category:
                cell.addElement(P(stylename=heading_style, text=category))
            for item in category_items:
                cell.addElement(P(stylename=bullet_style, text=f"• {_grocery_text(item)}"))
        row.addElement(cell)
    table.addElement(row)
    doc.text.addElement(table)


def _save(doc: Any, output_path: Path) -> None:
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(output_path))
