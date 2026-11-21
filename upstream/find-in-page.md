# Upstream draft: find in page for libservo (servo/servo)

Status: draft, from Ferrate branch `agent/find`. Summary only; the patch is the engine part of that
branch (everything outside `ports/servoshell`).

## Summary
Servo has no find-in-page. This adds:

- **libservo API**
  - `WebView::find(&str, FindOptions { case_sensitive, whole_word, backwards, highlight_all })`.
    A new query starts at the current match. Repeating the last query with the same options moves to
    the next match, or the previous one with `backwards`. The search wraps around the document.
  - `WebView::find_clear()` removes the highlights and forgets the query. The selected match stays
    selected, as in Firefox.
  - `WebViewDelegate::notify_find_result(webview, Option<FindResult { current, total, wrapped }>)`
    reports the result asynchronously.
- **Routing:** `EmbedderToConstellationMessage::Find` goes to `ScriptThreadMessage::Find` for the
  top-level pipeline. The result comes back as `EmbedderMsg::FindResult`.
- **Script (`dom/document/find_in_page.rs`)**
  - One style flush, then a tree-order walk of the rendered text nodes, without further layout
    queries.
  - Skipped: `display: none` subtrees, `visibility` other than visible, form controls, iframes,
    canvas/media fallback, and SVG.
  - Whitespace collapses the way `white-space: normal` renders it, including NBSP, and the query is
    folded the same way.
  - Matches may span inline elements. Blocks, table parts, `<br>`, `<img>` and `<hr>` separate
    text, following the rules in Gecko's `nsFind.cpp`.
  - Matching is simple case folding (one character to one character, so offsets stay aligned),
    plus an optional whole-word check.
  - The match becomes the document selection and is scrolled into view (center, if not visible).
- **Highlight all:** a per-text-run list of ranges (`SharedTextRunData::highlights`), set directly
  from script through `GenericLayoutDataTrait::set_text_run_highlights`, the same path selection
  uses. No relayout is needed; only a new display list. The selection painting code is factored
  into `advances_for_range`, which highlight painting reuses.
- **`window.find(string, caseSensitive, backwards, wrapAround, wholeWord, …)`**, the non-standard
  method that Gecko and Blink support, runs on the same code. It lets WPT-style and WebDriver tests
  drive find.

## Open questions for upstream
- Should highlights live in a CSS Custom Highlight registry once Servo has one? The text-run field
  would then become the painting backend for `::highlight()`.
- Should a found match be painted with an "attention" color, like Gecko's
  `SELECTION_ATTENTION`? Today it uses the normal selection color, which is gray while the find
  bar holds focus.
- Searching inside iframes and shadow trees, and in the text of `<input>` and `<textarea>`.
