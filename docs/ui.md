# Interface

Server-rendered Django templates, plain CSS and JavaScript, no build step. Every link and form works
with JavaScript off; scripts only add to that.

## Files

| File | Holds |
| :--- | :--- |
| `static/css/tokens.css` | Colours, type, radii, spacing, `@font-face` |
| `static/css/components.css` | Header, footer, buttons, cards, stamps, forms, messages |
| `static/css/pages.css` | App screens and plain pages: phone first, desktop from 900px |
| `static/css/landing.css` | The landing page only |
| `static/js/bb.js` | Sound, the motion pause, `BB.every()`; every page |
| `static/js/app.js` | Share, tabs, post-form steps, pitch bar; signed-in pages |
| `static/js/landing.js` | The landing page's scenes |

`/styleguide/` shows the tokens and components.

## Tokens

Ground `#FAFAF7`, cards `#FFFFFF`, ink `#0B0B0C`, body text `#2A2A2A`, quiet text `#5C5C58`, error
`#C4402F`, one accent: lime `#C6F432`. `#8E8E89` is for decorative drawings, never text.

Lime on the ground is about 1.2:1, so every lime button and chip carries a 1.5px black inner ring,
and lime never carries meaning alone. Prices are black with a lime band behind them.

Categories (black text): Tech `#B9C7E4`, Design `#D9C6E8`, Writing `#EBCB7E`, Academics `#BFD6BC`,
Errands `#F0C9A6`, Other `#DCDCD8`. Python's copy is `apps/bounties/ui.py`; a test fails if the two
differ.

Type: Eczar 700/800 for headlines, the wordmark and prices; Anek Latin 400/500/600 for everything
else. Both are self-hosted (`static/fonts/README.md`). Neither covers Indian scripts, so a name in
Devanagari is drawn in the system's font.

## Accessibility rules

- Icon SVGs carry `aria-hidden="true"`; the control around them has the name.
- An `aria-label` includes the text the control shows.
- `#8E8E89` is not used for any text, including struck-through text in drawings.

## Components

- **Buttons:** pill, at least 44px (52px on phones). `.btn-main` is lime, `.btn` is outlined.
- **Task card:** category tab, white body, price, deadline chip, two-line title, one footer line.
- **Stamps:** OPEN, CLAIMED, DONE, EXPIRED, CANCELLED. The only capitals. Claim statuses are
  sentence-case tags.
- **Confirmations:** a `<details>` that reveals the real button. No `onclick`, no native dialogs.
- **Navigation:** below 900px a signed-in page has the wordmark and speaker plus the tab bar; the
  board, task, post and Me screens draw their own top row. From 900px, a top header.

## Words

Screens and new notifications say **task** and **pitch**. Dates and times have one format, from the
`when` template filter (`apps/bounties/ui.py`):

| Case | Reads |
| :--- | :--- |
| Ahead, nearby | `Today 3 pm`, `Tonight 9 pm`, `Tomorrow 4:59 pm`, `Fri, 2:59 pm` |
| Further | `20 Dec` (year only if not this year) |
| Past | `just now`, `5m ago`, `2h ago`, `3d ago`, then the date |
| Records and emails | `13 Dec, 4:59 pm` |

A card's deadline chip under 12 hours counts down (`3 hours left`, `40 min left`) in black.

Names: the full name in large type, `First L.` on cards and in notifications, the username when no
name is set. Moderator pages add `(@username)`.

## Motion

- Nothing moves on its own under `prefers-reduced-motion`; no interval is even started.
- The landing header's pause button stops ambient motion (saved as `bb.motion`).
- Timers run only while their section is in view and the tab is visible.
- Animate `transform` and `opacity`, apart from the few places the design animates `background-size`
  or `grid-template-rows`.

## Sound

Made in the browser with Web Audio; there are no audio files. **On by default**, unlocked by the
first gesture, toggled by the speaker button (saved as `bb.sound`).

## The landing page's data rules

The board is for signed-in users, so the public page may show only:

- the number of open tasks, and
- each open task's category, reward and a vague deadline (`tonight`, `this week`).

`apps/pages/landing.py` selects those three columns and nothing else, so a title, description, name
or id cannot reach the page. The live board appears only at `LANDING_BOARD_MIN_OPEN` (30) open tasks,
background notices only at 3. Anything illustrative is labelled as an example. No invented numbers.

## Checks

| Script | Covers |
| :--- | :--- |
| `scripts/verify_ui.py` | Landing and four app screens: errors, scroll, reduced motion, no-JS links and forms, keyboard focus, FAQ keys, text contrast |
| `scripts/verify_app.py` | Post-form steps, tabs, confirmations, pitch bar, tab-bar clearance |
| `scripts/verify_landing.py` | FAQ focus, header wrapping, hero states, board fit, sound default |
| `scripts/verify_a11y.py` | axe-core (no serious or critical findings) on the landing page and app screens, a keyboard pass, screen-reader names and hidden decoration |

CI runs all four in its `browser` job, so a broken page fails the pull request.

## Contrast (WCAG AA)

Pairs that `verify_ui.py` found rendered; it fails if any falls below the minimum.

| Text | On | Ratio |
| :--- | :--- | ---: |
| `#C4402F` error | `#FFFFFF` | 5.10 |
| `#5C5C58` quiet | `#E4E3DE` | 5.23 |
| `#5C5C58` quiet | `#EFEEEA` | 5.78 |
| `#5C5C58` quiet | `#FAFAF7` | 6.42 |
| `#5C5C58` quiet | `#FFFFFF` | 6.72 |
| `#B8B8B3` muted | `#0B0B0C` | 9.88 |
| `#0B0B0C` ink | category colours | 11.57 to 14.31 |
| `#2A2A2A` body | `#FAFAF7`, `#FFFFFF` | 13.73, 14.35 |
| `#0B0B0C` ink | `#C6F432` | 15.35 |
| `#0B0B0C` / `#FAFAF7` | each other | 18.81 |
| `#0B0B0C` ink | `#FFFFFF` | 19.67 |
