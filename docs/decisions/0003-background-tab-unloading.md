# ADR-0003: Background tab unloading in the embedder

Status: accepted (2026-11-20)

## Context
Servo already throttles hidden WebViews: `WebView::hide()` throttles the pipeline, which slows JS timers
and stops rendering. It has no discard mechanism.

## Decision
- servoshell tracks when each tab was hidden. After `--unload-tabs-after` seconds (default 1800, 0 disables),
  it asks the page whether it has edited form fields or playing media. If it has neither, the tab navigates
  to `about:blank`, which frees the document, its JS heap and its layout.
- The tab keeps showing its original title. When the tab is activated, `go_back(1)` restores the page.
- The winit loop uses `ControlFlow::WaitUntil(next deadline)` only while a hidden tab is pending. Idle
  wakeups stay at zero otherwise.

## Known limits
- A dangling forward entry for `about:blank` remains in the tab's history.
- Scroll position is restored only if Servo's history traversal restores it. Form contents are protected
  by never unloading dirty pages; they are not restored.
- Freezing (suspending timers before unload) and memory-pressure-triggered unloading come next. They need
  an engine-side `WebView` API.

## Alternatives rejected
- Destroying the WebView and keeping a placeholder tab would free more memory, but it loses session
  history. That approach waits for session-store integration.
