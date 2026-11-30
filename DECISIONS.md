# Tiny Press: decisions made without asking

Decisions taken while building a release, one line of reason each, so they
can be reviewed and reverted. Newest release first.

## 0.16.0: Recipes from Tandoor and meal plan auto-print

1. **Field names come from Tandoor 2.7.8's own OpenAPI models** (tag `2.7.8`
   of TandoorRecipes/recipes: `Recipe`, `Step`, `Ingredient`, `Food`, `Unit`,
   `MealPlan`, `MealType`), not guesses. The running app was confirmed as
   2.7.8 (host `db21ed7f-tandoor-recipes`, web UI on port 9928). Endpoints:
   `/api/recipe/?query=` (search), `/api/recipe/<id>/`, `/api/meal-type/`,
   `/api/meal-plan/?from_date=&to_date=`. GET only, `Authorization: Bearer`.
2. **The token is stored in the entry's options**, like the TMDB key: options
   survive updates and reloads (tested), and an empty token field keeps the
   saved one. The form never sends the saved token back to the browser.
   Diagnostics redact it and show only counts for the meal plan (recipe
   names and notes are household data).
3. **Validation is `GET /api/recipe/?page_size=1`**: the smallest read that
   needs the token. 401/403 → "Tandoor refused the token"; anything else →
   "Couldn't reach Tandoor".
4. **Clearing the address disconnects Tandoor** (and turns meal plan
   auto-print off), so there's a way to remove the token from the UI.
5. **QR link = `<open address>/recipe/<id>`**, Tandoor 2's web route. The open
   address defaults to Home Assistant's internal URL host on port 9928 (the
   Tandoor app's mapped web port), and can be changed under Configure.
6. **Name search picks** the exact name, else a name starting with what was
   asked, else one containing it, else the most words in common (string
   similarity breaks ties), from Tandoor's own top 10 results.
7. **Rounding:** grams/millilitres/litres and other metric units print as
   plain numbers (whole from 10, to 5 from 100, to 10 from 1000; one
   decimal below 10). Other units use ⅛ ¼ ⅓ ⅜ ½ ⅝ ⅔ ¾ ⅞ when within 0.04,
   else one decimal; from 10 up, whole numbers and halves only.
8. **⅓ ⅔ ⅛ ⅜ ⅝ ⅞ and ☐ are drawn**, because the bundled fonts (Atkinson
   Hyperlegible, JetBrains Mono) only have ½ ¼ ¾: fractions are small
   stacked digits with a fraction slash; checkboxes are drawn squares.
9. **Sections** = named steps that have ingredients, plus header ingredient
   lines inside a list (`is_header`, text from the note). Unnamed steps'
   ingredients join the group before them, so a plain recipe is one list.
10. **Step ingredients are repeated under a step only when more than one
    step has ingredients**; a one-step recipe would just print its list twice.
11. **Step templates** (`{{ ingredients[0] }}`, `{{ scale(100) }}`) are filled
    with scaled values; anything else in `{{ }}` is dropped, not printed raw.
    Markdown is stripped; paragraphs print one line apart.
12. **Recipes print in full**: recipe jobs ignore Longest single print, with
    a 5 m safety stop (`FULL_LENGTH_MM`) against a runaway recipe.
13. **Recipe prints are never kid prints**: not in `KID_TYPES`, so neither
    prints nor previews touch kid-mode limits, from any caller.
14. **Meal time** = the meal type's time in Tandoor → the fallback set here
    for that meal type (matched by name) → the entry's own time if it isn't
    midnight → noon. Tandoor 2.7.8 stores a datetime and fills new entries
    with the meal type's time, else noon. The meal's day is the date as
    Tandoor wrote it.
15. **"Meal types to print" empty = all types**, so turning auto-print on
    works without ticking anything.
16. **Fallback-time fields are shown only for meal types without a Tandoor
    time**, one per type, named "<type> time" (the keys are dynamic, so they
    read as their own labels).
17. **Meal plan quiet hours are their own setting** (default 22:00–06:00),
    separate from feed auto-print's (21:00–07:00), as asked.
18. **A skipped print (quiet hours run into the meal) is notified when its
    normal print time arrives**, not at refresh time.
19. **"Printed once" key = entry ID + meal time.** A moved entry (date or
    time) prints again at its new time, even if it printed before.
20. **Printer readiness is checked before sending** (paper state OK or
    low): an out-of-paper printer could otherwise spool the job and print it
    after the meal. Tandoor being down at print time counts as a failure and
    follows the same retry rule.
21. **Retry rule:** every 5 min; give up when 30 min have passed since the
    first failure, or when the next retry would reach the meal time.
22. **A print that becomes due late** (e.g. Home Assistant was off, or the
    entry was added less than the lead time before the meal) prints right
    away, as long as the meal hasn't started.
23. **Tandoor's meal plan is cached in the store**, so the schedule and the
    calendar work across a restart even if Tandoor is down then. A deleted
    entry is only detected on a successful read.
24. **Reads from yesterday to 7 days ahead**, one extra day back in case
    Tandoor's timezone is behind Home Assistant's.
25. **Notify targets:** Tiny Press had none, so Meal plan printing gained a
    Notify setting (notify actions such as `mobile_app_…`, or notify
    entities). With none picked, a Home Assistant persistent notification.
26. **Print now = the next planned meal of any type** (not only the types
    picked for auto-print), and it's marked printed so auto-print won't
    print it again.
27. **Meal plan entities exist only when Tandoor is set up** (and the
    calendar platform loads only then), so other installs see no change.
28. **Calendar events last 1 hour** from the meal time; summary = recipe (or
    the entry's title), description = meal type, servings and note.
29. **"Next recipe print" is unknown while auto-print is off**; its
    `next_meal` attribute always shows the next planned meal for the card.
30. **Voice:** "print {recipe} for {servings}" only matches spoken numbers
    (1–12, one–twelve, a couple, a dozen) after "for". A free-text
    `{servings}` there sometimes beat "print a maze for Rosie" in Assist's
    matcher; tested so the maze phrase still wins. Phrases with the word
    "recipe" take any servings text and ask again if it isn't a number.
31. **AI agents get a separate Print a recipe tool** (only when Tandoor is
    set up), rather than a `recipe` type on the general print tool, so the
    recipe name and servings are proper parameters.
32. **Card:** the Recipe tile is hidden in kid mode and until Tandoor is set
    up; search results redraw without re-rendering the card, so the search
    box keeps focus; picking a recipe fills in its own servings.
