# ClipForge AI — design system (cloud migration M6, first pass)

Status: **approved by the founder on 2026-11-28** (branch `cloud/m6-design`); running on the staging site.

## Identity
Professional creative software, not a toy: deep charcoal canvas, black surfaces separated by 1-px borders, one
electric violet accent with subtle blue highlights, Geist type, quiet motion. Light mode is a first-class theme.

## Tokens (`web/src/app/globals.css`)
Components use only these names (Tailwind: `bg-surface`, `text-muted`, `border-border`, `bg-accent/10`, …), so a theme
is a token swap. The old orange "ember" names were renamed to `accent` everywhere (25 files, names only).

| Token | Dark | Light | Use |
|---|---|---|---|
| `bg` | #0a0a0d | #f6f6f9 | page |
| `surface` / `surface-2` | #111115 / #18181e | #ffffff / #f0f0f5 | cards, panels / inputs, hovers |
| `border` / `border-strong` | #24242c / #34343e | #e2e2ea / #cdcdd8 | separators / hover, focus |
| `text` / `muted` / `faint` | #ededf3 / #9a9aa9 / #6b6b7a | #121218 / #5a5a6a / #6e6e7e | body / secondary / hints |
| `accent` / `accent-2` | #8b6cff / #4f8dff | #6a46f5 / #2f6bff | links, focus, active nav, progress, glows |
| `accent-strong` → `accent-2-strong` | #6a46f5 → #2a62f0 | same | filled buttons (white text) |
| `ok` `warn` `danger` `info` | #34d399 #fbbf24 #fb5a74 #60a5fa | #0b875a #a15f00 #d02a47 #2563eb | status |

Video areas (player, editor preview, letterboxes) stay black in both themes, as video tools do.

## Contrast (WCAG 2.1, measured)
| Pair | Dark | Light | Needed |
|---|---|---|---|
| text on bg | 16.96 | 17.30 | 4.5 |
| muted on surface / surface-2 | 6.79 / 6.37 | 6.76 / 5.95 | 4.5 |
| faint on bg (hints only) | 3.77 | 4.64 | 3.0 |
| accent text on bg | 5.35 | 5.11 | 4.5 |
| white on button fill (start / middle / end) | 5.52 / 5.47 / 5.12 | same | 4.5 |
| ok / warn / danger / info on surface | 9.80 / 11.28 / 6.11 / 7.41 | 4.54 / 5.06 / 5.12 / 5.17 | 4.5 |

The first attempt (white text on the bright dark-mode violet) measured 3.69 and failed, which is why filled controls
use the separate `accent-strong` pair.

## Theme behaviour
- System / light / dark switch (`ThemeToggle`): landing header, app sidebar, mobile header.
- Saved per device (`localStorage`); "system" follows `prefers-color-scheme` live.
- An inline script in `layout.tsx` applies the saved theme before first paint: no flash of the wrong theme.
- `prefers-reduced-motion` turns transitions off.
- Tested: `web/e2e/theme.spec.ts`.

## Next (after sign-off)
Editor premium pass (waveform, proxy-first scrubbing, timeline polish, keyboard map), landing page refresh with real
product imagery, per-user theme preference stored on the account, Chrome/Firefox/Safari in the browser test matrix.
