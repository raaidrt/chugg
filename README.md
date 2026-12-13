# Chugg

A client-only chess opening trainer written in **Python 3.14**, managed with **uv**, and checked with **basedpyright**. See the exact variation, play one side from memory, and let Chugg play the other.

**[Open Chugg](https://raaidrt.com/chugg/)** — hosted on GitHub Pages at the existing origin. Deployment is manual; a local commit does not update the hosted app.

## Run locally

Install [uv](https://docs.astral.sh/uv/), then:

```sh
uv sync --locked
uv run chugg dev
# http://localhost:5173/
```

uv provisions Python 3.14 when needed. No npm installation, Node project, backend, account, or database server is required. basedpyright manages its own JavaScript runtime as a uv dependency.

```sh
uv run basedpyright
uv run ruff check .
uv run ruff format --check .
uv run pytest
uv run chugg build
uv run chugg preview
# http://localhost:4173/
```

`dev` builds and serves a development snapshot without registering a service worker; rerun it after source edits. Use a fresh port if another installed development build already controls that origin. Use `build` followed by `preview` to test offline behavior. The first build downloads the pinned Pyodide runtime, checks every SHA-256 digest, and caches it in `.cache/pyodide/`. Later builds can run offline.

## Runtime and code organization

[Pyodide 314.0.6](https://pyodide.org/en/stable/usage/downloading-and-deploying.html) runs CPython 3.14 directly in the browser. The static distribution bundles the interpreter, standard library, application source, python-chess, catalog, icons, and original CSS. All practice and progress processing happens on the device. There are no runtime third-party requests.

- `src/chugg/models.py`: typed domain and version 1 backup schemas.
- `trainer.py`, `sampling.py`, `schedule.py`, `progress.py`: chess/drill state, the endless feed (spaced-repetition reviews mixed with weighted new drills), the Leitner boxes, and backup validation/merging; independent of browser APIs. The feed sees only an id, a family, a weight, and sides per item, plus a schedule keyed by `[itemId, side]`.
- `app.py`, `views.py`, `dialogs.py`: Python controller and HTML presentation using the existing design and copy.
- `browser.py`, `storage.py`: typed browser boundary and atomic IndexedDB repository.
- `web/host.js`: browser primitives for DOM events, transactions, downloads, and service-worker registration. `web/bootstrap.js` loads Python; `web/sw.js` implements the browser-required service worker. These small platform adapters contain no chess, sampling, backup-validation, or UI-rendering rules.
- `shell.py`, `web/shell.js`: the first-drill shell that plays one pre-computed drill while Python boots (see [First load](#first-load)). Python computes its boards, legal moves, and hints; the JavaScript only compares strings and mirrors the trainer markup.
- `build.py`, `cli.py`, `catalog_build.py`, `classifier.py`, `icons.py`: Python build, preview, and asset tools.

The service worker precaches the entire distribution, including Python and its source archive. Initial assets total approximately **13.3 MiB before HTTP compression**, larger than the former JavaScript app. Subsequent cached loads and drills work without a network. Installation alone does not confirm that caching finished.

## First load

**Decision ([#3](https://github.com/raaidrt/chugg/issues/3)): keep Pyodide, and play the first drill before Python boots.** The interpreter still downloads on a first visit, but in the background, while the first board is already on screen and playable.

- **Why not move the chess logic to JavaScript?** Every rule, the sampler, storage validation, and all views are Python with golden tests against the former app. A JavaScript rewrite would replace most of the app to fix one moment of it. Option 2 fixes that moment and leaves everything else where it is.
- **How it works.** `index.html` already contains the ready home screen and, inlined as JSON (about 14 KiB gzipped), one drill: each ply's board, its legal moves, and the expected move's SAN, all computed by `shell.py` with python-chess at build time. `web/shell.js` (no dependencies) enables **Start**, plays that drill with the same markup as `views.trainer`, and queues anything it can't do yet (menus, the library, the next draw). Once Python has booted and read device storage, it claims the shell's state, rebuilds the same `Drill` (moves, selection, mistakes, hints), puts the line on the cooldown exactly as if it had drawn it, saves every run the shell played to the end (with its schedule), then renders. The DOM morph finds nothing to change, so the handoff is invisible. The last tap the shell couldn't handle is replayed then.
- **Which drill.** A first visit gets the line a fresh scheduler is likeliest to draw (the most popular one) with a random side. After that, whenever progress or the cooldown changes, Python draws the *next* visit's first drill with the real scheduler (due reviews, popularity, the variety slider, and the cooldown all apply) and saves it, with the home screen, in `localStorage`. Lines where a promotion is possible are left to Python, since the shell has no promotion picker; no catalog line has one today.
- **What it costs.** The first visit still downloads the whole runtime, so data use is unchanged, and python-chess's GPL-3.0-or-later still ships. The shell duplicates the trainer's markup and its message rules; `tests/test_shell.py` checks the pre-computed data against Python's rules, and `scripts/first-board-timing.cjs` checks that the handoff leaves the board unchanged.
- **Service worker.** A first install no longer reloads the page when the worker takes control, which used to end a drill in progress; only an update does.

Measured with `scripts/first-board-timing.cjs` against `chugg preview`: headless Chromium, a 390 × 844 mobile viewport, Chrome's **Fast 4G** preset (9 Mbit/s, 165 ms latency) and 4× CPU throttling. The page taps Start the moment it is enabled, so "board" includes the one-second opening-name reveal before every drill.

| Median of 3 runs | Before, cold | After, cold | Before, cached | After, cached |
|---|---:|---:|---:|---:|
| **Start** enabled | 27.8 s | **0.49 s** | 11.6 s | **0.24 s** |
| First board on screen | 29.0 s | **1.60 s** | 12.8 s | **1.33 s** |
| Board accepts a move (+0.65 s reply when playing Black) | 29.0 s | **2.19 s** | 13.3 s | **1.92 s** |
| Python running | 27.6 s | 27.3 s | 11.5 s | 13.3 s |
| Downloaded before the first board | 13.1 MiB | **251 KiB** | 0 | 0 |

Without CPU throttling (one run each), the first board appears at 18.3 s → 1.65 s cold and 2.87 s → 1.08 s cached. The remaining cost is Python's start-up itself: once its files are local, it blocks the main thread for about 10 s at 4× (2 s unthrottled), so taps during that stretch wait. From the cache, `bootstrap.js` defers it until the shell's board is waiting for the player's move; on a first visit it simply lands whenever the download finishes. Running Python in a worker would remove it, but the DOM and IndexedDB boundary is synchronous today.

## What is included

- The same 45 exact named opening lines across 13 families, with stable IDs and curated Lichess CC0 names/move orders.
- An endless feed scheduled by spaced repetition. Each `[lineId, side]` drill has a Leitner box (0–7): a clean run moves it up a box (due again in 10 min, 1 h, 1 d, 3 d, 1 w, 3 w, 2 mo), and a mistake or hint drops it to box 0, due at once, so it returns within a few drills. While reviews are due, about 70% of picks are reviews (lowest box first) and 30% new drills; with nothing due and nothing new, the drill closest to due is reviewed early. The home screen shows how many reviews are due and how many drills are new.
- New drills keep the popularity weighting, exponent 0.7, with an adjustable 5%–100% exploration share. A recent-line cooldown and a rule against the same opening family back to back keep the feed varied; both give way rather than leave nothing to pick. The slider position and the cooldown are saved on the device and survive reloads.
- TWIC tournament issues 1600–1603 reference counts; tournament-sample frequencies, not online rapid population estimates.
- Random White/Black assignment for each new drill, one-second name reveal, legal moves, 650 ms opponent replies, hints, move history, replay with the same side, and library browsing.
- Device-only per-side progress and schedule, version 2 JSON export/import (version 1 backups still import), persistent-storage requests, and Safari/Android installation guidance.
- Original Maestro pieces, interface icons, colors, responsive styling, dialogs, and install icons.

The IndexedDB database is `chugg`, version 2, with the same compound keys. Version 1 data upgrades in place: records keep their keys and derive a schedule from their last attempt. Existing progress and old backups remain compatible at the same origin. Import uses snapshot maxima and never double-counts repeated imports. Updates wait for **Update Chugg** outside a drill. See [storage details](docs/STORAGE.md).

## Verification

`uv run pytest` includes golden fixtures captured from the former TypeScript app: every FEN, legal move set, and SAN recap across all 45 lines, 500 deterministic selections, and an original exported backup. It also exercises both sides, special chess moves, malformed backups, classifier behavior, and build contracts.

For real IndexedDB transaction checks, run:

```sh
uv run scripts/browser-tests.py
# Open http://127.0.0.1:4182/
```

This dedicated test origin is disposable: the harness resets its `chugg` database. It verifies concurrent writes, original backups, idempotent merging, atomic rollback, schedule persistence in IndexedDB and backups, the version 1 to 2 database upgrade, and unavailable storage. Keep it separate from a personal practice origin. See [verification results](docs/VERIFICATION.md).

## Deploy to GitHub Pages

The check workflow runs Python typing, linting, tests, and static builds on pushes and pull requests. The manually triggered Pages workflow builds and uploads `dist/`.

1. Under **Settings → Pages → Build and deployment**, choose **GitHub Actions**.
2. Under **Actions → Deploy to GitHub Pages**, select **Run workflow** on the desired branch.
3. The action obtains the Pages base path and publishes the resulting static files.

Test a subpath locally:

```sh
BASE_PATH=/chugg/ uv run chugg build
BASE_PATH=/chugg/ uv run chugg preview
# http://localhost:4173/chugg/
```

Keep the production origin stable to retain browser storage. For other static hosts, install uv, run `uv sync --locked && uv run chugg build`, and publish `dist/`. Leave `BASE_PATH` unset for a domain root. No server-side Python runtime is required. `public/_headers` supplies Cloudflare cache headers; GitHub Pages ignores it.

## Catalog and assets

```sh
uv run chugg catalog-build
uv run chugg icons-build
uv run ruff format .
```

Catalog regeneration uses pinned checked-in inputs and makes no network requests. See [catalog sources and regeneration](docs/CATALOG.md). Icon regeneration uses resvg-py and Pillow; normal builds use the checked-in icons.

Maestro is by **sadsnake1**, under **CC BY-NC-SA 4.0**, included unmodified. The migration uses python-chess under **GPL-3.0-or-later**; Pyodide, CPython, and Lucide notices and license texts are also bundled. See [third-party notices](THIRD_PARTY_NOTICES.md) and the in-app Credits page.
