---
name: AI Usage
source: Raycast DESIGN.md from awesome-design-md (~/.agents/skills/awesome-design-md/designs/raycast/DESIGN.md)
summary: >
  A tray utility that reads like a command palette: near-black surface ladder, hairline borders,
  one white primary pill, no shadows, Inter with ss03. Colour is reserved for meaning:
  status on meters, identity on chart series. A light variant is derived from the same tokens.
---

# AI Usage design system

Inspired by Raycast's design language (not a copy). The tokens below are the ones the code uses:
`ai_usage/qml/Theme.qml` is their single source. Change them there, not in components.

## Colours

| Token | Dark | Light | Use |
|---|---|---|---|
| canvas | `#07080a` | `#f4f4f5` | window and panel background |
| card | `#121314` | `#ffffff` | cards (elevation comes from the ladder, never from shadows) |
| elevated / hover | `#101111` / `#1a1b1c` | `#f7f7f8` / `#efeff1` | inputs, hovered rows, meter tracks |
| hairline | `#242728` | `#e4e4e7` | 1px borders and dividers |
| grid | `#26282a` | `#ececee` | chart grid lines |
| rowHover | white 4% | black 3.5% | hovered rows and segments inside a card |
| keyTop → keyBottom | `#18191a` → `#0d0d0d` | `#ffffff` → `#f0f0f2` | keycap gradient (shortcut hints only) |
| ink / body / mute / ash | `#f4f4f6` / `#cdcdcd` / `#9c9c9d` / `#6a6b6c` | `#101113` / `#36373b` / `#64656a` / `#8d8e93` | text, strongest to faintest |
| primary / primaryInk | `#ffffff` / `#000000` | `#101113` / `#ffffff` | the one action pill, switches |
| good / warn / bad / info | `#59d499` / `#ffc533` / `#ff6161` / `#57c1ff` | `#16884f` / `#a36b00` / `#d23434` / `#1f6fc9` | meter fill by remaining share, banners; always with text |

Chart series (checked with the dataviz palette validator on both card surfaces):

| Series | Dark | Light |
|---|---|---|
| Claude | `#e76624` | `#f47230` |
| Codex | `#338ced` | `#257de0` |
| Other / OmniRoute | `#00a888` | `#00b894` |
| Sequential (heat map, surface breakdown 2nd slot) | `#8f7cf7` | `#6b55d9` |

Rules: colour follows the entity, never its rank; categorical hues are assigned in a fixed order and a
fourth and later part folds into neutral grey; text never takes a series colour.

## Type

Inter with `ss03` when installed, otherwise the platform sans. Sizes: 11 / 12 caption, 13 / 14 body,
16 heading, 30 hero number. Numbers use tabular figures where they line up in columns.

## Shape and rhythm

Radii 4 / 6 / 8 / 10 (cards 10, controls 6–8). Spacing steps 4 / 8 / 12 / 16 / 24.
Meters are 8px tracks with a pace tick (where the usage would be if spent evenly).
Bars are at most 24px wide with a 4px rounded data end and a 2px gap between stacked parts.

## Components

Segmented tabs with a sliding active pill, ghost and quiet buttons, a single white primary pill per view, labelled switches,
info/warn/bad banners with an icon, stat tiles, share rows that expand into details,
a stacked column chart with hover tooltips, a weekday × hour heat map with a scale legend,
a ring gauge for the tightest window (the panel icon's shape at card size), keycap hints for shortcuts
(the faint key-top gradient is the system's only gradient on chrome) and a footer status dot.

Sources and money (added with the pluggable sources):
- Balances are figures, not meters: a caption label over a 14px strong amount, laid out in a flow row
  under the windows. Money keeps its currency sign (`$`, `¥`); credits say "credits". A negative amount
  (a debt) is shown as it is, never hidden. Balances and monthly windows never drive the icon or the ring.
- A connection list row is a neutral pill with the kind's name, the address or label in caption body text,
  the key state as words ("key saved", never the key), and a quiet Remove button at the right edge.
- Every reader that has not been tried against real data carries "written from source, not tried here"
  in its caption; a tool that is not installed shows "not found" and its switch is disabled unless on.
- Settings that send another program's login or an admin key show a warn banner before the action,
  in words: what is sent, where, and what happens on a wrong key.
- Router lenses are segmented tabs (local logs first, then each router in the order added); a router
  that reports no number for a stat leaves that stat out rather than showing 0 or a dash.

## Motion

The Raycast write-up stops at static states, so motion follows its in-product feel: quick, small,
no bounce. All durations live in `ai_usage/qml/Motion.qml` and scale with the desktop's animation
speed (Plasma's setting in the widget, `AI_USAGE_MOTION` elsewhere); `0` turns motion off and is
used for screenshots.

| Token | ms | Use |
|---|---|---|
| fast | 120 | hover and press colours, button press scale (0.97) |
| base | 200 | tab content fade + 6px rise, segmented pill slide, switches, popups, chevrons |
| slow | 320 | value changes on refresh (meters, bars, counters glide), expanding rows |
| fill | 720 | entrance: meters and the ring sweep in, hero numbers count up (OutQuart) |
| stagger | 40 | delay between neighbouring cards on entrance (at most 6 steps) |

Entrances replay only when a view appears (popup opened, window shown, tab changed), never on a
background refresh: lists use count models so their rows stay alive and glide to new values.
While data is refreshing, a light sweeps along the hairline under the header (Raycast's loading
bar) and the footer status dot breathes amber; the refresh icon finishes its turn instead of snapping.

## Don't

- No drop shadows, gradients or glow; no more than one primary pill in a view.
- No colour-only meaning: every status colour has a label, every series a legend entry.
- Never add numbers from overlapping sources (local logs and OmniRoute traffic stay separate views).
