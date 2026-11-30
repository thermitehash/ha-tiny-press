"""Recipe prints: scale amounts, group ingredients and pick a recipe by name.

Pure functions (no Home Assistant), so they're easy to test.
"""

from __future__ import annotations

from dataclasses import dataclass
from difflib import SequenceMatcher
import math
import re

from ..tandoor import Ingredient, Recipe, RecipeHit, Step

# Fractions printed as a glyph, by value. The bundled fonts have ½ ¼ ¾; the
# page layout draws ⅓ ⅔ ⅛ ⅜ ⅝ ⅞ itself.
FRACTIONS: tuple[tuple[float, str], ...] = (
    (1 / 8, "⅛"),
    (1 / 4, "¼"),
    (1 / 3, "⅓"),
    (3 / 8, "⅜"),
    (1 / 2, "½"),
    (5 / 8, "⅝"),
    (2 / 3, "⅔"),
    (3 / 4, "¾"),
    (7 / 8, "⅞"),
)
# Units measured in metric weight or volume read better as plain numbers.
METRIC = {
    "g",
    "gram",
    "grams",
    "gr",
    "kg",
    "kilogram",
    "kilograms",
    "mg",
    "ml",
    "milliliter",
    "milliliters",
    "millilitre",
    "millilitres",
    "l",
    "liter",
    "liters",
    "litre",
    "litres",
    "cl",
    "dl",
}
# How close a value must be to a fraction to print as one.
FRACTION_TOLERANCE = 0.04


def scale_factor(recipe_servings: float, wanted: float | None) -> float:
    """How much to multiply amounts by (1 when no servings were asked for)."""
    if not wanted or wanted <= 0 or not recipe_servings or recipe_servings <= 0:
        return 1.0
    return wanted / recipe_servings


def _plain(value: float) -> str:
    """Return a number without needless decimals: 2, 2.5, 0.25."""
    text = f"{value:.2f}".rstrip("0").rstrip(".")
    return text or "0"


def format_amount(value: float, unit: str = "") -> str:
    """Round an amount the way a cook would write it.

    Metric weights and volumes: whole numbers from 10 up (to the nearest 5
    from 100, 10 from 1000), one decimal below. Everything else (cups,
    spoons, pieces): whole numbers plus ⅛ ¼ ⅓ ⅜ ½ ⅝ ⅔ ¾ ⅞ when close,
    otherwise one decimal; from 10 up, whole and halves only.
    """
    if value <= 0:
        return ""
    if unit.strip().lower().rstrip(".") in METRIC:
        if value >= 1000:
            return _plain(round(value / 10) * 10)
        if value >= 100:
            return _plain(round(value / 5) * 5)
        if value >= 10:
            return _plain(round(value))
        return _plain(round(value, 1)) if value >= 1 else _plain(round(value, 2))
    if value >= 10:
        rounded = round(value * 2) / 2
        whole = math.floor(rounded)
        return f"{whole}½" if rounded - whole else str(whole)
    whole = math.floor(value)
    rest = value - whole
    if rest < FRACTION_TOLERANCE:
        return str(whole) if whole else _plain(round(value, 2))
    if 1 - rest < FRACTION_TOLERANCE:
        return str(whole + 1)
    best = min(FRACTIONS, key=lambda f: abs(f[0] - rest))
    if abs(best[0] - rest) <= FRACTION_TOLERANCE:
        return f"{whole}{best[1]}" if whole else best[1]
    return _plain(round(value, 1))


def _plural(value: float, single: str, plural: str) -> str:
    return plural if plural and value > 1 else single


def ingredient_parts(item: Ingredient, factor: float = 1.0) -> tuple[str, str, str]:
    """``(amount, "unit food", note)`` for one ingredient, scaled."""
    if item.is_header:
        return "", item.note or item.food or item.original_text, ""
    amount = item.amount * factor
    shown = "" if item.no_amount or amount <= 0 else format_amount(amount, item.unit)
    unit = _plural(amount, item.unit, item.unit_plural) if shown else item.unit
    food = _plural(amount if item.unit == "" else 1, item.food, item.food_plural)
    name = " ".join(part for part in (unit, food) if part)
    if not name:
        name = item.original_text
    return shown, name, item.note


def ingredient_text(item: Ingredient, factor: float = 1.0) -> str:
    """One line of text: "1½ cups flour (sifted)"."""
    amount, name, note = ingredient_parts(item, factor)
    text = " ".join(p for p in (amount, name) if p)
    return f"{text} ({note})" if note else text


@dataclass(frozen=True, slots=True)
class IngredientGroup:
    """Ingredients under one heading (no heading: ``title`` is empty)."""

    title: str
    items: tuple[Ingredient, ...]


def ingredient_groups(recipe: Recipe) -> list[IngredientGroup]:
    """Group the recipe's ingredients by its sections.

    A section is a named step that has ingredients, or a header line inside
    an ingredient list ("For the sauce"). Unnamed steps' ingredients join the
    group before them, so a recipe without sections prints as one list.
    """
    groups: list[IngredientGroup] = []
    title = ""
    items: list[Ingredient] = []

    def close() -> None:
        if items:
            groups.append(IngredientGroup(title, tuple(items)))

    for step in recipe.steps:
        if not step.ingredients:
            continue
        if step.name and (items or groups or title):
            close()
            title, items = step.name, []
        elif step.name:
            title = step.name
        for item in step.ingredients:
            if item.is_header:
                close()
                title = item.note or item.food or item.original_text
                items = []
            else:
                items.append(item)
    close()
    return groups


def show_step_ingredients(recipe: Recipe) -> bool:
    """Repeat ingredients under each step only when more than one step has some."""
    return sum(1 for s in recipe.steps if s.ingredients) > 1


_TEMPLATE = re.compile(r"\{\{\s*(.*?)\s*\}\}")
_INGREDIENT_REF = re.compile(r"ingredients\[(\d+)\](?:\.(amount|unit|food|note))?$")
_SCALE = re.compile(r"scale\(\s*([0-9.]+)\s*\)$")


def fill_templates(step: Step, factor: float) -> str:
    """Fill Tandoor's step templates (``{{ ingredients[0] }}``, ``{{ scale(100) }}``).

    Anything else in ``{{ }}`` is dropped rather than printed raw.
    """

    def replace(match: re.Match[str]) -> str:
        expr = match.group(1).replace(" ", "")
        if found := _INGREDIENT_REF.match(expr):
            index = int(found.group(1))
            if index >= len(step.ingredients):
                return ""
            item = step.ingredients[index]
            amount, name, note = ingredient_parts(item, factor)
            part = found.group(2)
            if part == "amount":
                return amount
            if part == "unit":
                return item.unit
            if part == "food":
                return item.food
            if part == "note":
                return note
            return " ".join(p for p in (amount, name) if p)
        if found := _SCALE.match(expr):
            return format_amount(float(found.group(1)) * factor)
        return ""

    return _TEMPLATE.sub(replace, step.instruction)


def plain_text(markdown: str) -> str:
    """Strip Markdown so instructions read cleanly on paper."""
    text = markdown.replace("\r\n", "\n")
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", text)  # images
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)  # links
    text = re.sub(r"<[^>]+>", "", text)  # html tags
    text = re.sub(r"^\s{0,3}#{1,6}\s*", "", text, flags=re.MULTILINE)
    text = re.sub(r"^\s*[-*+]\s+", "• ", text, flags=re.MULTILINE)
    text = re.sub(r"(\*\*|__)(.+?)\1", r"\2", text)
    text = re.sub(r"(?<![\w*])[*_](?!\s)(.+?)(?<!\s)[*_](?![\w*])", r"\1", text)
    text = re.sub(r"`([^`]*)`", r"\1", text)
    text = re.sub(r"\n\s*\n+", "\n", text)  # paragraphs: one line apart
    return text.strip()


def minutes_text(minutes: int) -> str:
    """45 min, 1 h, 1 h 30 min."""
    if minutes <= 0:
        return ""
    hours, mins = divmod(int(minutes), 60)
    if not hours:
        return f"{mins} min"
    return f"{hours} h {mins} min" if mins else f"{hours} h"


def servings_label(servings: float, text: str = "") -> str:
    """6 servings, or 12 cookies when the recipe names its servings."""
    count = _plain(round(servings, 2))
    if text:
        return f"{count} {text}"
    return f"{count} serving" if servings == 1 else f"{count} servings"


def _norm(text: str) -> str:
    return " ".join(re.sub(r"[^\w\s]", " ", text.lower()).split())


def best_match(query: str, hits: list[RecipeHit]) -> RecipeHit | None:
    """Pick the search result that best fits what was asked for.

    Exact name first, then a name starting with the words asked for, then the
    most words in common, with string similarity as the tiebreak.
    """
    if not hits:
        return None
    wanted = _norm(query)
    words = set(wanted.split())

    def score(hit: RecipeHit) -> tuple[int, float, float]:
        name = _norm(hit.name)
        if name == wanted:
            rank = 3
        elif name.startswith(wanted):
            rank = 2
        elif wanted in name:
            rank = 1
        else:
            rank = 0
        shared = len(words & set(name.split())) / max(1, len(words))
        return rank, shared, SequenceMatcher(None, wanted, name).ratio()

    return max(hits, key=score)
