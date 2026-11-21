# ADR-0008: Find in page — engine search in script, highlight-all in text runs, Firefox find bar

Status: accepted (2026-11-21)

## Context
- Servo had no find-in-page: no embedder API, no `window.find()`, and no way to paint more than one
  selection range.
- Firefox searches the DOM (`toolkit/components/find/nsFind.cpp`), not a rendered text dump:
  - a match may span inline elements, but blocks, table parts, `<br>`, `<img>` and `<hr>` separate
    text;
  - runs of whitespace (including NBSP) match runs of whitespace;
  - undisplayed nodes are skipped.
  The found match becomes the selection, and "Highlight All" paints the other matches with a
  separate selection type.
- The cost must be proportional to use: nothing at startup, nothing per page until find is used.

## Decision
1. **libservo API**
   - `WebView::find(query, FindOptions { case_sensitive, whole_word, backwards, highlight_all })`
     and `WebView::find_clear()`.
   - `WebViewDelegate::notify_find_result(Option<FindResult { current, total, wrapped }>)` reports
     the outcome asynchronously.
   - A new query starts at the current match, so the match stays put while the user types.
     Repeating the last query with the same options (the WebView remembers it) moves to the next
     match.
   - Routing: `EmbedderToConstellationMessage::Find` goes to `ScriptThreadMessage::Find` for the
     top-level pipeline. The result returns as `EmbedderMsg::FindResult`.
2. **Search in script** (`components/script/dom/document/find_in_page.rs`)
   - One style flush (`StyleQuery`). Then one tree-order walk reads computed `display` and
     `visibility` from the style data, with no layout queries.
   - The text is flattened into a `Vec<char>` with a per-character (node, offset) origin:
     - simple case folding, one character for one, so offsets stay aligned;
     - whitespace runs and NBSP collapse to a single space;
     - a break marker at block boundaries.
   - The query is folded the same way. Matching is a linear scan for non-overlapping matches, with an
     optional whole-word check.
   - The walk does not root nodes. Rooting about 10k text nodes made `RootCollection::unroot`
     quadratic: on the 1 MB page, collection took 58 ms before and 3 ms after.
   - The chosen match becomes the document selection (`SetBaseAndExtent`). Its parent element is
     scrolled into view: centered, and only if it is not already visible.
   - `window.find(str, caseSensitive, backwards, wrapAround, wholeWord, …)`, the non-standard method
     that Gecko and Blink support, runs on the same code and makes WebDriver tests possible.
3. **Highlight all**
   - Each text run gets a `highlights: Vec<Range<Utf32CodeUnits>>`. Script sets it directly through
     `GenericLayoutDataTrait::set_text_run_highlights`, the same path selection uses, then asks for a
     new display list. No relayout is needed.
   - The display list paints the ranges behind the text in Firefox's highlight color (`#ef0fff`) at
     40% opacity, because the text keeps its own color.
   - The advance computation is shared with selection painting (`advances_for_range`).
   - Servo has no CSS Custom Highlight API. Highlights would map onto it if one is added.
4. **Find bar** (`ports/servoshell/desktop/findbar.rs`)
   - Docked at the bottom of the content area. The webview shrinks by its 41 px height, which follows
     `findbar.css` without Nova: 1 + 28 + 2 × 6 px.
   - Firefox order: close button first on macOS and last elsewhere, then the field, then previous and
     next.
   - A 234 px text field with "Find in page" as its placeholder. It is tinted `rgba(226,40,80,.3)`
     when nothing is found.
   - Highlight All, Match Case and Whole Words toggles; "3 of 12 matches" / "Phrase not found"; and
     the wrap messages.
   - The bar is per tab and remembers its query. Toggles are window-wide.
   - Keys:
     - ⌘F / Ctrl+F opens the bar and selects the query.
     - Enter and ⇧Enter go to the next and previous match, as do ⌘G / ⇧⌘G and F3 / ⇧F3.
     - Escape closes the bar and clears highlights. The match stays selected, as in Firefox.
   - "Find in page…" is in the ☰ menu.
   - Firefox's `arrow-up.svg` and `arrow-down.svg` (MPL-2.0) are added to `resources/ui-icons/`.

## Cost
- **Idle:** nothing runs until find is used. There is no per-document state besides an empty `Vec`
  in `Document`, and one empty `Vec` per text run (24 bytes).
- **Cold start and blank-tab footprint** (`bench/bench.py`, n = 10): unchanged within noise. Each
  pair below ran the main tree's binary and this branch's binary back to back.

  | Load | main tree: startup / footprint | find branch: startup / footprint |
  |---|---|---|
  | about 30 (3 agents building) | 297 ms / 197.1 MB | 281 ms / 204.7 MB |
  | falling | 221 ms / 200.8 MB | 178 ms / 197.6 MB |
  | about 5 | 209 ms / 198.8 MB | 166 ms / 198.7 MB |
- **Find in a 1 MB page** (`bench/test_find.py`): 977k characters in 11,000 paragraphs.
  - Measured at load about 5. Finding a word at the end takes 3–4 ms when no scroll is needed, and
    15–21 ms when the page must scroll to the match. A missing word takes 3 ms.
  - For comparison, `body.innerText` takes 8–11 ms.
  - Without rooting, collection takes about 2.5 ms of that. Matching takes 0.4 ms.
  - Find-as-you-type therefore re-searches the whole document on each keystroke, with no cache.
- **Highlight all** adds one pass over the matches and a display-list rebuild, with no layout. It was
  checked visually with a temporary build: matches are painted magenta and the current match gray.

## Consequences and known gaps
- **Not searched:** iframes, shadow trees, and the text of `<input>`/`<textarea>`. Only the
  top-level document is searched.
- **Matching:**
  - No diacritic-insensitive matching (Firefox's "Match Diacritics" is off by default).
  - No count limit; Firefox stops counting at 1000 matches.
- **Painting:**
  - Highlights are lost when a text run's box is rebuilt (DOM or style change) until the next search.
  - `::first-letter` text runs are not highlighted.
  - The current match uses the normal selection color, which is gray while the find bar holds focus.
    Firefox uses a green "attention" color.
- **Scrolling:** a match inside one very tall element is not centered, because the element is
  scrolled into view rather than the match's own rectangle.
- **Tests:**
  - The find bar UI could not be checked on screen in this session: there was no screen recording
    or key injection.
  - `test_find.py` covers the engine through `window.find`.
