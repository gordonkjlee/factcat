# Components

A new screen includes these and never rewrites one: a second copy of a control drifts from
the first, and every later fix lands on only one of them. A control Events has but no
component offers is extracted from Events into a new component here, and both pages include it.

Each component is a folder of `{% include %}`-able files named after it. The main file (`.js`,
else `.html`) opens with a contract: `Requires:` is what the including page must define (a
function or constant, an element `#id`, or a `{% set %}` variable), `Context:` is what the route
passes to the template, `Provides:` is what the component defines for the page, and `Used by:`
is every page that includes it. `tests/test_components.py` holds this index, those contracts and
the includes to each other.

To see every component in its main states, light and dark: `python -m pytest -m ui tests/ui/test_gallery.py`
from `packages/engine` (needs `playwright` and `python -m playwright install chromium`), then open `test-results/ui/gallery/index.html`. CI builds the same gallery on every run
and uploads it in the `ui-screenshots` artifact.

| Component | For | Page supplies | Used by |
|---|---|---|---|
| [mascot](mascot/) | The chart's empty state: one cat whose pose follows the query state, in a cream disc (`.cat-disc`) on either theme | `setChartEmpty(kind)`, `#chart-empty`, `#waiting-cat`, `#empty-copy` | index.html (Events), funnel.html, retention.html; preferences.html and reports.html (mascot.css only) |
| [estimate-chip](estimate-chip/) | Bytes a run would scan, with a gauge against the job cap | `#run-estimate-wrap`, `#run-estimate`, `#run-estimate-bar`, `#run-estimate-fill`, `#bytes_cap_gb` | index.html (Events), funnel.html, retention.html |
| [mapping-fields](mapping-fields/) | Hidden inputs carrying the Setup mapping and Preferences into a report's form | route context `config`, `prefs` | index.html (Events), funnel.html, retention.html |
| [mapping-checks](mapping-checks/) | Write-destination and location readiness per warehouse kind | the mapping-fields inputs | index.html (Events), funnel.html, retention.html |
| [filter-row](filter-row/) | One filter on a report card: typed column list, operator, and a value input that follows the column's type (date parts, list pills, JSON key, SQL) | `filterColumns()`, `filterChanged()`, `filterRemoved()`, `isJsonColumn(name)`, `filterEventTime()`, `FILTER_UI`, `#week_start`; vocab and number-format included first | index.html (Events), funnel.html, retention.html |
| [vocab](vocab/) | Chrome labels in the user's wording, plain or SQL (`t`, `tHtml`) | `FILTER_UI` | index.html (Events), funnel.html, retention.html |
| [number-format](number-format/) | Preferences' thousands and decimal separators, and a number written with them | `FILTER_UI` | index.html (Events), funnel.html, retention.html |
| [report-strip](report-strip/) | The saved-report strip: name, state, Save and the actions menu | `fcReportStrip` (static/reports.js), `{% set report_title %}`, route context `report` | index.html (Events), funnel.html, retention.html, reports.html |
| [chart-title](chart-title/) | The chart's title in its pane head: automatic until typed over, Reset title, read by exports and file names | `defaultTitle()`, `chartTitleReset()`; route context `title_key` | index.html (Events), funnel.html, retention.html |
| [query-panel](query-panel/) | The query panel's column: collapse, drag-resize, keyboard resize and the flyout handle, width saved under the screen's own keys; the side (left or right, `dock-right` on `#f`) is one key, `layout_config_side`, for every screen. The edge is a focusable separator whose value is the panel's share of the window and, beside it, a group holding the fold button and the width buttons | `#f` with `#query-panel.filters`, `.results`; route context `layout_prefix`, `layout_save_url` | index.html (Events), funnel.html, retention.html |
| [run-toolbar](run-toolbar/) | The sticky results toolbar: field layout, the estimate chip's row, Run over the limit and Run with its running dots | `buildRunDots` (mascot); class `label-tops` with `label-tops.css` keeps labels on one line when controls differ in height | index.html (Events), funnel.html, retention.html |
| [range-control](range-control/) | Events' date range: presets per grain, Last N, Include today, Custom specific or relative dates; `range-object.js` reads it as one saved object; `{% set range_fit %}` with `range-fit.css` lets the screen's own fields follow the extras | `currentGrain()`, `saved` (the range keys), `form`, `#week_start`, `{% set range_label %}`, `{% set rng %}` | index.html (Events), funnel.html, retention.html |
| [report-pane](report-pane/) | A result pane: chevron and head-click collapse, copy and download, the chart's height divider, the SQL pane. Its `pane-actions.css` also holds the format menu's Line colours rules (`.line-colour-list`, `.palette-*`), which serve Events only and size the menu from the results column | `.results` as an inline-size container (report-strip); `setPaneOpen(name, open, persist)`, `syncRowDivider()`, `exportFootnotes()` (the lines the PNG draws under the chart), `chart`, `titleEl` (from chart-title), `setError`, `{% set pane %}`, `{% set pane_label %}` | index.html (Events), funnel.html, retention.html |
| [chart-colours](chart-colours/) | The colours a chart is drawn in (`chartFurniture()`, `cssToken(name, fallback)`), as hex in every theme and in Windows High Contrast, and `onChartColours(redraw)`, which calls back when the system's colours change with the page open | `#chart` (the canvas); call `onChartColours` once with the screen's redraw | index.html (Events), funnel.html, retention.html |
| [cfg-section](cfg-section/) | A titled section of the query panel with a static head and its actions | none | index.html (Events), funnel.html, retention.html |
| [event-card](event-card/) | The card a series, step or condition sits in, and the labelled add control under the cards | `{% set add_id %}`, `{% set add_label %}` for the add control; the card shell styles add the number, order arrows and SQL condition a step or retention card has | index.html (Events), funnel.html, retention.html |
| [partial-days](partial-days/) | The days a cut-short period covers, written short for a tooltip or footnote (`daysText`); the server sends the span | none | index.html (Events) |
| [volume-pane](volume-pane/) | Event volume: rows per charted event per period, under the chart | the Events run machinery (`payload`, `estimateKey`, `syncCostGate`, …; full list in the contract) | index.html (Events) |
| [info-tip](info-tip/) | A help (i) beside a control's label, opening a toggletip in flow under the control; one open at a time, Esc closes | `appendMarked`; the page fills a tip's text on `info-tip-open` | index.html (Events) |
| [combobox](combobox/) | A long list you can type into (event names, columns, tables, time zones): the text narrows the list to the names that contain it, a count line says how many, and the real select stays in the page, hidden, so its name, value and change events are unchanged; the field's own typing is not a change the page hears. WAI-ARIA combobox, opened in flow under the field | `fcComboboxes(root, [[selector, {one, many}], …])` once; nothing else | index.html (Events), funnel.html, retention.html, setup.html, preferences.html |
| [chart-subtitle](chart-subtitle/) | The line under a chart's title: the server's clauses for what was counted, at most two lines | `FILTER_UI`, `#chart-subtitle`; clauses from `chart_subtitle` in the run response | index.html (Events), funnel.html, retention.html |

## Shared scripts

Served from `factcat_app/static/` because their URLs are public; a page loads them with
`<script src>`, not an include.

| Script | For | Used by |
|---|---|---|
| `static/save.js` | `post()`, the save toast, the autosave debounce, and handing a settings save still running to the next page: until it ends that page is blocked and its `post()` calls wait | index.html (Events), funnel.html, retention.html, reports.html, setup.html, preferences.html |
| `static/catalog.js` | Cached warehouse lists (event names, columns) with one shared refresh | index.html (Events), funnel.html, retention.html |
| `static/reports.js` | Saved-report chrome: the actions menu, ask-before-replace, the report strip's behaviour | index.html (Events), funnel.html, retention.html, reports.html |
