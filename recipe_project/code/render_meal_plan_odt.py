"""Render a selected, scaled meal plan as an OpenDocument Text file."""

from collections import OrderedDict
from datetime import date
from pathlib import Path
from typing import Any, Protocol

from odf.opendocument import OpenDocumentText
from odf.style import ParagraphProperties, Style, TextProperties
from odf.table import Table, TableCell, TableColumn, TableRow
from odf.text import H, P, Span

from meal_plan import (
    GroceryItem,
    MenuManifest,
    ScaledIngredient,
    ScaledRecipe,
    format_quantity,
)
from render_recipe_html import build_instruction_blocks


class _Document(Protocol):
    styles: Any
    text: Any


def _styled_paragraph(doc: _Document, name: str, *, size: str, bold: bool = False) -> str:
    style = Style(name=name, family="paragraph")
    style.addElement(TextProperties(fontsize=size, fontweight="bold" if bold else "normal"))
    doc.styles.addElement(style)
    return name


def _ingredient_text(ingredient: ScaledIngredient) -> str:
    if ingredient.kind == "heading":
        return ingredient.name
    amount = ""
    if ingredient.quantity is not None:
        amount = format_quantity(ingredient.quantity)
        if ingredient.unit:
            amount += f" {ingredient.unit}"
        amount += " "

    text = f"{amount}{ingredient.name}"
    notes = ingredient.notes
    if (
        ingredient.kind == "to_taste"
        and ingredient.quantity is None
        and not (notes and "to taste" in notes.casefold())
    ):
        notes = ", ".join(filter(None, ["to taste", notes]))
    if notes:
        text += f" ({notes})"
    if ingredient.adjustment:
        text += f" ({ingredient.adjustment})"
    return text


def _grocery_text(item: GroceryItem) -> str:
    if item.quantity is None:
        text = f"{item.name} (to taste)" if item.to_taste else item.name
    else:
        text = format_quantity(item.quantity)
        if item.unit:
            text += f" {item.unit}"
        text += f" {item.name}"
    if item.optional:
        text += " (optional)"
    return text


def _add_note_lines(doc: _Document, lines: list[str], empty_text: str) -> None:
    for line in lines or [empty_text]:
        doc.text.addElement(P(text=f"• {line}"))


def _grocery_columns(items: list[GroceryItem]) -> tuple[list[tuple[str, list[GroceryItem]]], ...]:
    grouped: OrderedDict[str, list[GroceryItem]] = OrderedDict()
    for item in items:
        grouped.setdefault(item.category, []).append(item)

    columns: tuple[list[tuple[str, list[GroceryItem]]], list[tuple[str, list[GroceryItem]]]] = (
        [],
        [],
    )
    counts = [0, 0]
    for category, category_items in grouped.items():
        column = 0 if counts[0] <= counts[1] else 1
        columns[column].append((category, category_items))
        counts[column] += len(category_items)
    return columns


def render_meal_plan_odt(
    manifest: MenuManifest,
    recipes: list[ScaledRecipe],
    groceries: list[GroceryItem],
    printed_date: date,
    output_path: Path,
) -> None:
    """Create the ODT output, including a two-column aggregated grocery list."""
    doc = OpenDocumentText()
    title_style = _styled_paragraph(doc, "MealPlanTitle", size="20pt", bold=True)
    section_style = _styled_paragraph(doc, "MealPlanSection", size="15pt", bold=True)
    recipe_style = _styled_paragraph(doc, "MealPlanRecipe", size="13pt", bold=True)
    grocery_heading_style = _styled_paragraph(doc, "GrocerySection", size="11pt", bold=True)
    page_break_style = Style(name="MealPlanPageBreak", family="paragraph")
    page_break_style.addElement(ParagraphProperties(breakbefore="page"))
    page_break_style.addElement(TextProperties(fontsize="15pt", fontweight="bold"))
    doc.styles.addElement(page_break_style)

    title = "Weekly Meal Plan" if manifest.duration_days == 7 else "Meal Plan"
    doc.text.addElement(H(outlinelevel=1, stylename=title_style, text=title))
    doc.text.addElement(
        P(text=f"{manifest.duration_days}-day menu | {manifest.target_servings} servings")
    )
    doc.text.addElement(P(text=f"Printed: {printed_date.isoformat()}"))

    doc.text.addElement(H(outlinelevel=2, stylename=section_style, text="1. Menu"))
    for meal, entries in manifest.menu.items():
        doc.text.addElement(P(stylename=grocery_heading_style, text=meal))
        _add_note_lines(doc, entries, "No menu items supplied.")

    doc.text.addElement(H(outlinelevel=2, stylename=page_break_style, text="2. Recipes"))
    for scaled in recipes:
        title = scaled.recipe.get("title", "Untitled recipe")
        doc.text.addElement(H(outlinelevel=3, stylename=recipe_style, text=str(title)))
        factor = f"{scaled.scale_factor:.2f}".rstrip("0").rstrip(".")
        yield_note = f" ({scaled.yield_source})" if scaled.yield_source != "recipe" else ""
        doc.text.addElement(
            P(
                text=(
                    f"Original: {format_quantity(scaled.original_servings)} servings{yield_note} | "
                    f"Planned: {scaled.target_servings} servings | Scale factor: {factor}x"
                )
            )
        )
        doc.text.addElement(P(stylename=grocery_heading_style, text="Ingredients"))
        for ingredient in scaled.ingredients:
            text = _ingredient_text(ingredient)
            if ingredient.kind == "heading":
                paragraph = P()
                paragraph.addElement(Span(text=text, stylename=grocery_heading_style))
                doc.text.addElement(paragraph)
            else:
                doc.text.addElement(P(text=f"• {text}"))
        if scaled.scale_notes:
            doc.text.addElement(P(text="Scale notes:"))
            _add_note_lines(doc, scaled.scale_notes, "")
        doc.text.addElement(P(stylename=grocery_heading_style, text="Directions"))
        instructions = scaled.recipe.get("instructions", [])
        if not isinstance(instructions, list):
            instructions = []
        step_number = 0
        for block in build_instruction_blocks(instructions):
            if block["type"] == "heading":
                doc.text.addElement(P(stylename=grocery_heading_style, text=block["text"]))
            else:
                step_number += 1
                doc.text.addElement(P(text=f"{step_number}. {block['text']}"))

    doc.text.addElement(H(outlinelevel=2, stylename=section_style, text="3. Weekend Batch Prep"))
    _add_note_lines(doc, manifest.batch_prep, "No batch-prep notes supplied.")

    doc.text.addElement(H(outlinelevel=2, stylename=section_style, text="Daily Assembly"))
    _add_note_lines(doc, manifest.daily_assembly, "No daily-assembly notes supplied.")

    doc.text.addElement(H(outlinelevel=2, stylename=section_style, text="4. Grocery List"))
    table = Table(name="GroceryList")
    table.addElement(TableColumn())
    table.addElement(TableColumn())
    row = TableRow()
    for categories in _grocery_columns(groceries):
        cell = TableCell()
        if not categories:
            cell.addElement(P(text=""))
        for category, category_items in categories:
            cell.addElement(P(stylename=grocery_heading_style, text=category))
            for item in category_items:
                cell.addElement(P(text=f"• {_grocery_text(item)}"))
        row.addElement(cell)
    table.addElement(row)
    doc.text.addElement(table)

    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(output_path))
