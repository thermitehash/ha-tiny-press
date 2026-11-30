# Privacy policy: Tiny Press

**Effective date: 30 November 2026**

This policy covers **Tiny Press**, the Home Assistant integration in this
repository (`custom_components/tiny_press/`), its dashboard card and its
voice phrases blueprint.

"We" means the developer, thermitehash.

## The short version

**We collect nothing.** There are no accounts, no analytics, no tracking, no
advertising and no crash reporting in Tiny Press. We run no servers that
your data goes to. Everything stays on equipment you control: your Home
Assistant, your receipt printer, and services you choose to connect, such as
your Tandoor Recipes.

## Where your data lives

- **Your Home Assistant.** Tiny Press runs inside it. Its settings
  (including any API keys and tokens you enter) are stored with Home
  Assistant's integration settings, and its own data (print counts, paper
  used, recent answer keys, kid-mode limit counts, stories in progress,
  feed and meal plan state) in Home Assistant's storage folder on your
  host.
- **Your receipt printer.** Prints are sent straight to the printer on
  your local network (port 9100). Nothing about the printer leaves your
  network.

## What Tiny Press handles

- household profiles you add (names, grades, interests, linked Home
  Assistant users), used to make puzzles and stories for each person,
- what you print and when (kept for counts, limits and answer keys),
- calendar events, to-do items, weather and sensor history you choose to
  print, read from your own Home Assistant,
- recipes and meal plan entries from your Tandoor, if you connect it (see
  below).

This information is processed on your Home Assistant. We never receive it.

## Tandoor Recipes (only if you connect it)

Under **Configure → Tandoor recipes** you give Tiny Press your Tandoor's
address and an API token.

- **Read-only.** Tiny Press only reads from Tandoor (HTTP GET). It never
  creates, changes or deletes anything there, so a token with the **read**
  scope is enough.
- **The token** is stored with Tiny Press's settings in your Home Assistant.
  It's sent only to the Tandoor address you entered, never logged, never
  shown again in the settings form, and left out of diagnostics.
- **When recipe data is fetched:** only when a recipe is printed, previewed
  or searched for (from an action, the card, voice or another integration
  such as Kroger Restock).
- **Meal plan:** when Tandoor is connected, Tiny Press reads your meal plan
  for the next 7 days, and your meal types, when Home Assistant starts and
  every 15 minutes, for the meal plan calendar, the next-recipe sensor and
  (only if you switch it on) auto-print. A copy of those entries (recipe
  names, servings, notes, dates) is kept in Home Assistant's storage so the
  schedule survives a restart; it's replaced on each read and removed when
  you remove Tiny Press.
- **QR codes** on recipe prints contain only the recipe's address in your
  Tandoor (by default your Home Assistant's address on port 9928). Scanning
  one opens your own Tandoor.

To disconnect, clear the address under Configure → Tandoor recipes; the
token is removed from Tiny Press's settings. You can also revoke the token in
Tandoor.

## Other services you may switch on

Each is off until you set it up, and is contacted directly from your Home
Assistant:

- **Feeds** (Configure → Add a feed): the RSS or Atom addresses you add are
  fetched when you print them, or on their schedule if you turn on
  auto-print for a feed.
- **Wikiquote**: with the morning slip's content source set to Online,
  the quote of the day is fetched from `en.wikiquote.org`.
- **TMDB**: if you enter a TMDB key, a movie title from today's calendar is
  searched on `api.themoviedb.org` to print its poster. Your key and the
  movie title are sent to TMDB.
- **AI features**: stories, crossword clues and (if you switch it on) jokes
  use the AI task entity you choose in your own Home Assistant, under that
  provider's terms. Prompts include the kid's grade and interests, and the
  spelling words. We never send your data to an AI service of our choosing.
- **Notifications**: meal plan messages go to the notify targets you pick in
  your Home Assistant (for example the Home Assistant app on your phone),
  under that service's terms.

Those sites see your home internet address, as any download would. Requests
to feeds, Wikiquote and TMDB identify the client as Tiny Press.

**Installing and updating**: Tiny Press is downloaded from this GitHub
repository through HACS. GitHub's privacy statement applies to those
downloads.

The dashboard card loads nothing from the internet: no fonts, scripts or
trackers from other sites.

## Deleting your data

- **Tiny Press**: remove the integration (Settings → Devices & services →
  Tiny Press → Delete). Its settings, tokens and stored data are deleted
  with it.
- **Paper**: printed receipts are yours; shred them if they hold anything
  private.
- **Tandoor**: Tiny Press stores nothing in Tandoor. Revoke its token in
  Tandoor if you like.
- **Us**: we hold no data about you, so there is nothing for us to delete.
  If you open a GitHub issue, you can edit or delete what you wrote there.

## Children

Tiny Press makes puzzles and stories for kids, but it is used by the adults
who run the Home Assistant, and it sends nothing to us. Kid profiles stay in
your Home Assistant. We don't knowingly collect anyone's personal
information, including children's.

## Contact

Questions about this policy: open an issue at
<https://github.com/thermitehash/ha-tiny-press/issues>. Please don't post
personal information, API keys or tokens in an issue.

## Changes

We'll update this policy when Tiny Press changes how data is handled. The
effective date at the top changes with each update, and every earlier
version is kept in this repository's history:
<https://github.com/thermitehash/ha-tiny-press/commits/main/PRIVACY.md>.
