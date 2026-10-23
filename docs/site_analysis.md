# Chrome Hearts homepage / SHOP analysis

Observed on **2026-10-24 KST** with one authorized HTTP GET to `https://www.chromehearts.com/` from this development environment. This is a point-in-time observation, not a guarantee that the markup will stay stable.

## Confirmed

- The initial `200 text/html` response (35,490 bytes) already contained the SHOP menu. JavaScript execution is not required for the observed navigation, so HTTP fetching is the default mode.
- `a#shop.b-nav-link.b-dropdown-toggle` is inside `li.b-nav-item.b-dropdown` (`.b-nav > ul > li`). Direct child `div.b-dropdown-menu` nodes identify top-level menus.
- A submenu is a sibling `div.b-dropdown-sub-menu[data-dropdown-sub-menu=<parent anchor id>]` following its parent. Its direct `div.b-dropdown-menu a.b-dropdown-menu_item` nodes are child menus.
- Exact observed entries were: `Baccarat` → `/baccarat`; `Underwear` (non-link parent) → `BOXERS & LEGGINGS` (`/boxers-leggings`) and `INTIMATES` (`/intimates`); and root-level `Socks` → `/socks`. Contrary to the older reference list, `Scents` was not present in this observed response and `Socks` was not under `Underwear`.
- `LOCATIONS`, `MAGAZINE`, login, bag, locale selection, and footer links occur outside this `li` and are excluded by the parser.
- The response sets session cookies and uses `Connection: keep-alive`; `httpx.Client` therefore retains cookies and reuses connections.
- Response headers included `Cache-Control: no-store, must-revalidate, no-cache` and `Pragma: no-cache`; no `ETag` or `Last-Modified` was observed. The collector still sends conditional headers if future responses supply them.
- Locale can influence page content: the response included an ESW country selector and locale endpoint. The collector pins `Accept-Language: en-US,en;q=0.8`; server cookie state is retained within a process.

## Unconfirmed / intentionally not inferred

- No distinct menu-data API request was proven. Because the menu exists in initial HTML, no browser network interception was necessary.
- Browser-rendered markup equivalence and all regional menu variants were not verified.
- The server's conditions for returning HTTP 304 are unconfirmed because the observed response did not expose validators.

## Parser validity rule

A fetch is valid only when non-empty HTML contains `#shop` whose normalized text is `shop`, its enclosing `li`, and at least one direct menu node. Any failure is a parser error, not a deletion snapshot. The checked response is represented by the same DOM shape in `fixtures/baseline.html`; it is a compact navigation-focused fixture rather than a redistributed copy of the full homepage.
