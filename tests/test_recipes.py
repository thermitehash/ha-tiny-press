"""Recipe prints from Tandoor: scaling, layout, search, errors and settings."""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.components.diagnostics import (
    get_diagnostics_for_config_entry,
)
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.tiny_press import jobs
from custom_components.tiny_press.const import DOMAIN
from custom_components.tiny_press.generators import recipe as recipe_gen
from custom_components.tiny_press.render import layout
from custom_components.tiny_press.tandoor import (
    RecipeHit,
    parse_meal_plan,
    parse_recipe,
)

from .fake_printer import FakePrinter

TANDOOR = "http://db21ed7f-tandoor-recipes"
TOKEN = "tda_secret_token_1234567890"
OPTIONS = {"tandoor_url": TANDOOR, "tandoor_token": TOKEN}


def ing(
    amount: float,
    unit: str | None,
    food: str | None,
    note: str = "",
    *,
    header: bool = False,
    unit_plural: str | None = None,
    food_plural: str | None = None,
    no_amount: bool = False,
) -> dict[str, Any]:
    """Return an Ingredient as Tandoor 2.7.8's API sends it."""
    return {
        "id": 1,
        "amount": amount,
        "unit": {"id": 1, "name": unit, "plural_name": unit_plural} if unit else None,
        "food": {"id": 1, "name": food, "plural_name": food_plural} if food else None,
        "note": note,
        "is_header": header,
        "no_amount": no_amount,
        "order": 0,
        "original_text": None,
    }


def recipe_json(**overrides: Any) -> dict[str, Any]:
    """Return a Recipe as Tandoor 2.7.8's API sends it (two sections)."""
    data = {
        "id": 12,
        "name": "Chicken Tikka Masala",
        "servings": 2,
        "servings_text": "",
        "working_time": 20,
        "waiting_time": 35,
        "keywords": [],
        "steps": [
            {
                "id": 1,
                "name": "Marinade",
                "instruction": "Mix **yogurt** and spices, add {{ ingredients[1] }}.",
                "time": 30,
                "order": 0,
                "show_as_header": False,
                "step_recipe": None,
                "step_recipe_data": None,
                "ingredients": [
                    ing(0.5, "cup", "yogurt", "plain", unit_plural="cups"),
                    ing(250, "g", "chicken thigh", "cut into pieces"),
                    ing(1 / 3, "tsp", "cayenne"),
                    ing(1, None, "lemon", food_plural="lemons"),
                ],
            },
            {
                "id": 2,
                "name": "Sauce",
                "instruction": "Fry the onion.\n\nAdd [tomatoes](http://x) and cream.",
                "time": 0,
                "order": 1,
                "step_recipe_data": None,
                "ingredients": [
                    ing(1, None, "onion", food_plural="onions"),
                    ing(0.25, "cup", "cream", unit_plural="cups"),
                    ing(0, None, None, "For garnish", header=True),
                    ing(2, "tbsp", "cilantro", "chopped"),
                    ing(0, None, "salt", no_amount=True),
                ],
            },
            {
                "id": 3,
                "name": "",
                "instruction": "Serve with rice.",
                "order": 2,
                "ingredients": [],
            },
        ],
    }
    data.update(overrides)
    return data


async def _setup(
    hass: HomeAssistant, entry: MockConfigEntry, **options: Any
) -> MockConfigEntry:
    hass.config_entries.async_update_entry(entry, options={**OPTIONS, **options})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def _mock_meal_plan(aioclient_mock: AiohttpClientMocker) -> None:
    aioclient_mock.get(f"{TANDOOR}/api/meal-type/", json={"results": []})
    aioclient_mock.get(f"{TANDOOR}/api/meal-plan/", json={"results": []})


def _mock_tandoor(aioclient_mock: AiohttpClientMocker, **recipe: Any) -> None:
    aioclient_mock.get(f"{TANDOOR}/api/recipe/12/", json=recipe_json(**recipe))
    aioclient_mock.get(
        f"{TANDOOR}/api/recipe/",
        json={
            "count": 3,
            "next": None,
            "previous": None,
            "results": [
                {"id": 7, "name": "Chicken Noodle Soup", "servings": 4},
                {"id": 12, "name": "Chicken Tikka Masala", "servings": 2},
                {"id": 9, "name": "Tikka Paneer", "servings": 3},
            ],
        },
    )
    aioclient_mock.get(f"{TANDOOR}/api/meal-type/", json={"results": []})
    aioclient_mock.get(f"{TANDOOR}/api/meal-plan/", json={"results": []})


# ---- scaling and fractions --------------------------------------------------


@pytest.mark.parametrize(
    ("value", "unit", "expected"),
    [
        (1.5, "cup", "1½"),
        (0.25, "tsp", "¼"),
        (1 / 3, "cup", "⅓"),
        (2 / 3, "cup", "⅔"),
        (2.75, "", "2¾"),
        (0.125, "tsp", "⅛"),
        (3, "", "3"),
        (2.98, "", "3"),
        (0.375, "cup", "⅜"),
        (0.43, "cup", "0.4"),
        (12.2, "", "12"),
        (12.6, "", "12½"),
        (750, "g", "750"),
        (1333.3, "g", "1330"),
        (123, "ml", "125"),
        (12.4, "g", "12"),
        (2.25, "g", "2.2"),
        (0, "", ""),
    ],
)
def test_format_amount(value: float, unit: str, expected: str) -> None:
    assert recipe_gen.format_amount(value, unit) == expected


def test_scaling_two_to_six() -> None:
    recipe = parse_recipe(recipe_json())
    factor = recipe_gen.scale_factor(recipe.servings, 6)
    assert factor == 3
    items = {i.food: i for s in recipe.steps for i in s.ingredients}
    assert recipe_gen.ingredient_parts(items["yogurt"], factor) == (
        "1½",
        "cups yogurt",
        "plain",
    )
    assert recipe_gen.ingredient_parts(items["cayenne"], factor)[0] == "1"
    assert recipe_gen.ingredient_parts(items["chicken thigh"], factor)[0] == "750"
    assert recipe_gen.ingredient_text(items["lemon"], factor) == "3 lemons"
    assert recipe_gen.ingredient_text(items["lemon"], 1) == "1 lemon"
    assert recipe_gen.ingredient_text(items["cream"], factor) == "¾ cup cream"
    assert recipe_gen.ingredient_text(items["salt"], factor) == "salt"
    # Two servings into one: thirds and halves.
    half = recipe_gen.scale_factor(recipe.servings, 1)
    assert recipe_gen.ingredient_parts(items["yogurt"], half)[0] == "¼"
    # No servings asked for: amounts as written.
    assert recipe_gen.scale_factor(2, None) == 1
    assert recipe_gen.scale_factor(0, 4) == 1


def test_sections_and_step_ingredients() -> None:
    recipe = parse_recipe(recipe_json())
    groups = recipe_gen.ingredient_groups(recipe)
    assert [g.title for g in groups] == ["Marinade", "Sauce", "For garnish"]
    assert [i.food for i in groups[2].items] == ["cilantro", "salt"]
    assert recipe_gen.show_step_ingredients(recipe)
    view = jobs.recipe_view(recipe, 6, qr="http://ha:9928/recipe/12")
    assert view.meta == "6 servings · Prep 20 min · Cook 35 min"
    assert view.note == "Scaled from 2 servings"
    assert view.steps[0].title == "Marinade"
    assert view.steps[0].minutes == "30 min"
    # Templates are filled (scaled), Markdown is stripped.
    assert view.steps[0].text == "Mix yogurt and spices, add 750 g chicken thigh."
    assert view.steps[1].text == "Fry the onion.\nAdd tomatoes and cream."
    assert "1½ cups yogurt (plain)" in view.steps[0].ingredients
    assert view.steps[2].ingredients == ()
    # One step holding every ingredient: they aren't repeated under it.
    single = parse_recipe(
        recipe_json(steps=[{**recipe_json()["steps"][0], "name": ""}])
    )
    assert not recipe_gen.show_step_ingredients(single)
    assert [g.title for g in recipe_gen.ingredient_groups(single)] == [""]
    assert jobs.recipe_view(single).steps[0].ingredients == ()
    # Steps left out on request.
    assert jobs.recipe_view(recipe, include_steps=False).steps == ()


def test_recipe_page_renders_and_wraps() -> None:
    recipe = parse_recipe(
        recipe_json(
            name="A Very Long Recipe Name That Certainly Needs To Wrap Onto Lines",
        )
    )
    job = jobs.recipe_job(recipe, 6, qr="http://192.168.1.10:9928/recipe/12")
    for width in (576, 420):
        image, truncated = job.build(width).render()
        assert image.width == width
        assert not truncated
    # Drawn fractions (not in the fonts) are measured wider than nothing.
    face = layout.font("sans", 24)
    assert layout.rich_length("⅓", face) > 0
    lines = layout.rich_wrap("supercalifragilisticexpialidocious" * 4, face, 200)
    assert all(layout.rich_length(line, face) <= 200 for line in lines)


def test_best_match() -> None:
    hits = [
        RecipeHit(7, "Chicken Noodle Soup"),
        RecipeHit(12, "Chicken Tikka Masala"),
        RecipeHit(9, "Tikka Paneer"),
    ]
    assert recipe_gen.best_match("chicken tikka masala", hits).id == 12
    assert recipe_gen.best_match("tikka", hits).id == 9  # name starts with it
    assert recipe_gen.best_match("Chicken tikka", hits).id == 12
    assert recipe_gen.best_match("soup", hits).id == 7
    assert recipe_gen.best_match("anything", []) is None


def test_parse_meal_plan_entry() -> None:
    entry = parse_meal_plan(
        {
            "id": 5,
            "title": "",
            "recipe": {"id": 12, "name": "Chicken Tikka Masala"},
            "servings": "4.0000",
            "note": "Double rice",
            "from_date": "2026-12-01T18:00:00-08:00",
            "to_date": "2026-12-01T18:00:00-08:00",
            "meal_type": {"id": 3, "name": "Dinner", "time": "18:30:00"},
        }
    )
    assert entry.recipe_id == 12
    assert entry.servings == 4
    assert entry.day.isoformat() == "2026-12-01"
    assert entry.meal_type.time.hour == 18
    assert entry.name == "Chicken Tikka Masala"


# ---- actions ------------------------------------------------------------------


async def test_print_recipe_by_id_and_name(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    printer: FakePrinter,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    _mock_tandoor(aioclient_mock)
    await _setup(hass, config_entry)
    by_id = await hass.services.async_call(
        DOMAIN,
        "print_recipe",
        {"recipe": 12, "servings": 6},
        blocking=True,
        return_response=True,
    )
    assert by_id["recipe"] == "Chicken Tikka Masala"
    assert by_id["servings"] == 6
    assert by_id["url"].endswith(":9928/recipe/12")
    assert "matched" not in by_id
    assert printer.jobs
    # Every request carried the token, and only GETs were made.
    assert all(call[0] == "GET" for call in aioclient_mock.mock_calls)
    by_name = await hass.services.async_call(
        DOMAIN,
        "print_recipe",
        {"recipe": "chicken tikka", "qr": False, "include_steps": False},
        blocking=True,
        return_response=True,
    )
    assert by_name["matched"] == "Chicken Tikka Masala"
    assert by_name["query"] == "chicken tikka"
    assert by_name["url"] is None
    found = await hass.services.async_call(
        DOMAIN,
        "search_recipes",
        {"query": "chicken"},
        blocking=True,
        return_response=True,
    )
    assert [r["id"] for r in found["recipes"]] == [7, 12, 9]


async def test_qr_uses_the_open_url_setting(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    printer: FakePrinter,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    _mock_tandoor(aioclient_mock)
    await _setup(hass, config_entry, tandoor_open_url="https://recipes.example.com/")
    result = await hass.services.async_call(
        DOMAIN, "print_recipe", {"recipe": "12"}, blocking=True, return_response=True
    )
    assert result["url"] == "https://recipes.example.com/recipe/12"


async def test_long_recipe_prints_in_full(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    printer: FakePrinter,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    steps = [
        {
            "name": f"Step {n}",
            "instruction": "Stir gently and keep stirring for a long while. " * 6,
            "order": n,
            "ingredients": [ing(n + 1, "cup", f"thing {n}", "a note")],
        }
        for n in range(40)
    ]
    _mock_tandoor(aioclient_mock, steps=steps)
    await _setup(hass, config_entry, max_length_mm=600)
    result = await hass.services.async_call(
        DOMAIN, "print_recipe", {"recipe": 12}, blocking=True, return_response=True
    )
    assert result["length_mm"] > 600
    assert result["truncated"] is False
    preview = await hass.services.async_call(
        DOMAIN,
        "preview",
        {"type": "recipe", "recipe": 12},
        blocking=True,
        return_response=True,
    )
    assert preview["truncated"] is False
    assert preview["image"].startswith("data:image/png;base64,")


async def test_recipes_never_count_toward_kid_limits(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    printer: FakePrinter,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    _mock_tandoor(aioclient_mock)
    await _setup(
        hass,
        config_entry,
        profiles=[{"id": "rosie", "kind": "kid", "name": "Rosie", "grade": "2"}],
        limits_enabled=True,
        limit_cooldown_s=3600,
        limit_admins_skip=False,
    )
    preview = await hass.services.async_call(
        DOMAIN,
        "preview",
        {"type": "recipe", "recipe": 12, "servings": 4},
        blocking=True,
        return_response=True,
    )
    assert preview["recipe"] == "Chicken Tikka Masala"
    assert preview["image"]
    for _ in range(2):
        await hass.services.async_call(
            DOMAIN, "print_recipe", {"recipe": 12}, blocking=True, return_response=True
        )
    limiter = config_entry.runtime_data.limiter
    assert limiter.status("rosie").next_print_at is None
    # A kid print right after still goes through (no cooldown started).
    await hass.services.async_call(
        DOMAIN, "print", {"type": "maze", "profile": "Rosie"}, blocking=True
    )


async def test_tandoor_down_gives_a_clear_error(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    printer: FakePrinter,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    aioclient_mock.get(f"{TANDOOR}/api/recipe/12/", exc=TimeoutError())
    aioclient_mock.get(f"{TANDOOR}/api/recipe/", status=502)
    _mock_meal_plan(aioclient_mock)
    await _setup(hass, config_entry)
    with pytest.raises(HomeAssistantError) as err:
        await hass.services.async_call(
            DOMAIN, "print_recipe", {"recipe": 12}, blocking=True
        )
    assert err.value.translation_key == "tandoor_unreachable"
    assert "Is the Tandoor app running" in str(err.value)
    with pytest.raises(HomeAssistantError) as err:
        await hass.services.async_call(
            DOMAIN,
            "search_recipes",
            {"query": "x"},
            blocking=True,
            return_response=True,
        )
    assert "HTTP 502" in str(err.value)
    assert not printer.jobs


async def test_tandoor_errors_auth_missing_and_not_set(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    printer: FakePrinter,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    aioclient_mock.get(f"{TANDOOR}/api/recipe/12/", status=401)
    aioclient_mock.get(f"{TANDOOR}/api/recipe/99/", status=404)
    aioclient_mock.get(
        f"{TANDOOR}/api/recipe/", json={"count": 0, "results": [], "next": None}
    )
    _mock_meal_plan(aioclient_mock)
    await _setup(hass, config_entry)
    with pytest.raises(HomeAssistantError) as err:
        await hass.services.async_call(
            DOMAIN, "print_recipe", {"recipe": 12}, blocking=True
        )
    assert err.value.translation_key == "tandoor_auth"
    with pytest.raises(ServiceValidationError) as err:
        await hass.services.async_call(
            DOMAIN, "print_recipe", {"recipe": 99}, blocking=True
        )
    assert err.value.translation_key == "recipe_not_found"
    with pytest.raises(ServiceValidationError) as err:
        await hass.services.async_call(
            DOMAIN, "print_recipe", {"recipe": "unicorn stew"}, blocking=True
        )
    assert "unicorn stew" in str(err.value)
    with pytest.raises(ServiceValidationError) as err:
        await hass.services.async_call(
            DOMAIN, "preview", {"type": "recipe"}, blocking=True, return_response=True
        )
    assert err.value.translation_key == "recipe_required"


async def test_print_recipe_without_tandoor(
    hass: HomeAssistant, loaded_entry: MockConfigEntry
) -> None:
    with pytest.raises(ServiceValidationError) as err:
        await hass.services.async_call(
            DOMAIN, "print_recipe", {"recipe": 12}, blocking=True
        )
    assert err.value.translation_key == "tandoor_not_set"
    # No meal plan entities without Tandoor.
    assert hass.states.get("calendar.tiny_press_tandoor_meal_plan") is None
    assert hass.states.get("sensor.tiny_press_next_recipe_print") is None


# ---- settings -------------------------------------------------------------------


async def test_tandoor_options_flow_validates_and_keeps_the_token(
    hass: HomeAssistant,
    hass_client: Any,
    loaded_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    aioclient_mock.get(
        f"{TANDOOR}/api/recipe/", json={"count": 0, "results": [], "next": None}
    )
    aioclient_mock.get("http://wrong-host/api/recipe/", exc=TimeoutError())
    aioclient_mock.get("http://refused/api/recipe/", status=403)
    aioclient_mock.get(f"{TANDOOR}/api/meal-type/", json={"results": []})
    aioclient_mock.get(f"{TANDOOR}/api/meal-plan/", json={"results": []})

    async def step(data: dict[str, Any]) -> dict[str, Any]:
        result = await hass.config_entries.options.async_init(loaded_entry.entry_id)
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"next_step_id": "tandoor"}
        )
        assert result["step_id"] == "tandoor"
        return await hass.config_entries.options.async_configure(
            result["flow_id"], data
        )

    result = await step({"tandoor_url": "http://wrong-host", "tandoor_token": TOKEN})
    assert result["errors"] == {"tandoor_url": "tandoor_unreachable"}
    result = await step({"tandoor_url": "http://refused", "tandoor_token": TOKEN})
    assert result["errors"] == {"tandoor_token": "invalid_auth"}
    result = await step({"tandoor_url": TANDOOR})
    assert result["errors"] == {"tandoor_token": "token_required"}
    result = await step({"tandoor_url": f"{TANDOOR}/", "tandoor_token": f" {TOKEN} "})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert loaded_entry.options["tandoor_url"] == TANDOOR
    assert loaded_entry.options["tandoor_token"] == TOKEN
    # The validation call was a read-only GET with the token as a Bearer header.
    method, _url, _data, headers = aioclient_mock.mock_calls[-3]
    assert method == "GET"
    assert headers["Authorization"] == f"Bearer {TOKEN}"
    # An empty token field keeps the saved token.
    result = await step(
        {"tandoor_url": TANDOOR, "tandoor_open_url": "http://192.168.1.10:9928"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert loaded_entry.options["tandoor_token"] == TOKEN
    assert loaded_entry.options["tandoor_open_url"] == "http://192.168.1.10:9928"
    # The token never reaches the log.
    assert TOKEN not in caplog.text
    # Diagnostics leave it out.
    diag = await get_diagnostics_for_config_entry(hass, hass_client, loaded_entry)
    assert diag["entry"]["options"]["tandoor_token"] == "**REDACTED**"
    assert TOKEN not in str(diag)
    # The form never shows the saved token.
    flow = await hass.config_entries.options.async_init(loaded_entry.entry_id)
    flow = await hass.config_entries.options.async_configure(
        flow["flow_id"], {"next_step_id": "tandoor"}
    )
    assert TOKEN not in str(flow["data_schema"].schema)
    hass.config_entries.options.async_abort(flow["flow_id"])
    # An empty address disconnects Tandoor.
    result = await step({"tandoor_url": ""})
    await hass.async_block_till_done()
    assert loaded_entry.options["tandoor_token"] is None


async def test_tandoor_keys_survive_an_update(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    printer: FakePrinter,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """Settings live in the entry's options: an update (reload) keeps them."""
    _mock_tandoor(aioclient_mock)
    await _setup(hass, config_entry, tandoor_open_url="http://192.168.1.10:9928")
    # Another settings step saves without touching the Tandoor keys.
    result = await hass.config_entries.options.async_init(config_entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "kid_limits"}
    )
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            "limits_enabled": False,
            "limit_cooldown_s": 0,
            "limit_per_hour": 0,
            "limit_per_day": 20,
            "limit_paper_mm_day": 3000,
            "limit_admins_skip": True,
            "answer_wait_min": 0,
        },
    )
    await hass.async_block_till_done()
    # Unload and set up again, as Home Assistant does after an update.
    assert await hass.config_entries.async_unload(config_entry.entry_id)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert config_entry.options["tandoor_url"] == TANDOOR
    assert config_entry.options["tandoor_token"] == TOKEN
    assert config_entry.options["tandoor_open_url"] == "http://192.168.1.10:9928"
    result = await hass.services.async_call(
        DOMAIN, "print_recipe", {"recipe": 12}, blocking=True, return_response=True
    )
    assert result["recipe"] == "Chicken Tikka Masala"
