---
version: alpha
name: Porcelain Deck
source: https://stringers.io/styles/cards/porcelain-deck.md
description: "A calm, decision-first editorial style: warm porcelain canvas, ivory surfaces with warm hairlines, neutral ink hierarchy, soft warm wells, and a single terracotta accent dot for live/unread focus — adapted for MailDesk desktop (WebView2) and responsive narrow viewports."
colors:
  primary: "#2A6E5C"
  accent: "#C9765B"
  light:
    canvas: "#F5F3EE"
    surface: "#FDFCFA"
    surface-soft: "#F0EDE6"
    surface-raised: "#F8F6F1"
    bubble: "#ECE9E1"
    well: "#ECE9E1"
    hairline: "#E4E0D8"
    hairline-soft: "#EDEAE3"
    hairline-strong: "#D3CEC5"
    ink: "#262523"
    text: "#3D3B37"
    secondary: "#6C6963"
    tertiary: "#928E87"
    rail: "#232A27"
    rail-soft: "#2E3733"
    accent-pine: "#2A6E5C"
    accent-pine-deep: "#205849"
    accent-pine-soft: "#DFECE6"
    accent-pine-faint: "#F0F6F3"
    terracotta: "#C9765B"
    terracotta-soft: "#F6EAE4"
    surface-muted: "#EBE8E0"
    surface-hover: "#F4F1EA"
    danger: "#B8564B"
    warning: "#927135"
    success: "#358363"
    on-accent: "#FDFCFA"
    chip-butter: "#F6E1A8"
    chip-butter-ink: "#7A5A12"
    chip-sage: "#DCE5D4"
    chip-sage-ink: "#3F5A38"
    chip-mist: "#E1E2EC"
    chip-mist-ink: "#454A6B"
  dark:
    canvas: "#191917"
    surface: "#201F1D"
    surface-soft: "#1C1B19"
    surface-raised: "#272623"
    bubble: "#2D2C28"
    well: "#2A2925"
    hairline: "#34322E"
    hairline-soft: "#2C2A26"
    hairline-strong: "#46433D"
    ink: "#E6E3DC"
    text: "#CCC8C0"
    secondary: "#9A968E"
    tertiary: "#747069"
    rail: "#141412"
    rail-soft: "#201F1C"
    accent-pine: "#5FA690"
    accent-pine-deep: "#4C8F7B"
    accent-pine-soft: "#213730"
    accent-pine-faint: "#1B2C27"
    terracotta: "#D4856A"
    terracotta-soft: "#36251F"
    surface-muted: "#2A2925"
    surface-hover: "#252421"
    danger: "#D4766B"
    warning: "#CCA969"
    success: "#56A885"
    on-accent: "#131B18"
    chip-butter: "#4A3E1E"
    chip-butter-ink: "#F1D58A"
    chip-sage: "#2F3A2B"
    chip-sage-ink: "#BFD3B5"
    chip-mist: "#2E3040"
    chip-mist-ink: "#C5C8E0"
typography:
  display: { fontFamily: "Iowan Old Style / New York / PingFang SC / Microsoft YaHei UI", fontSize: 28px, fontWeight: 700, lineHeight: 1.24, letterSpacing: -0.025em }
  subject: { fontFamily: "Iowan Old Style / New York / PingFang SC / Microsoft YaHei UI", fontSize: 24px, fontWeight: 700, lineHeight: 1.32, letterSpacing: -0.02em }
  pane-title: { fontFamily: "Segoe UI Variable Text / PingFang SC / Microsoft YaHei UI", fontSize: 18px, fontWeight: 700, lineHeight: 1.25, letterSpacing: -0.02em }
  row-title: { fontFamily: "Segoe UI Variable Text / PingFang SC / Microsoft YaHei UI", fontSize: 13.5px, fontWeight: 600, lineHeight: 1.4 }
  body: { fontFamily: "Segoe UI Variable Text / PingFang SC / Microsoft YaHei UI", fontSize: 14px, fontWeight: 400, lineHeight: 1.65 }
  meta: { fontFamily: "Segoe UI Variable Text / PingFang SC / Microsoft YaHei UI", fontSize: 12px, fontWeight: 450, lineHeight: 1.45 }
  badge: { fontFamily: "Segoe UI Variable Text / PingFang SC / Microsoft YaHei UI", fontSize: 11px, fontWeight: 600, lineHeight: 1.0 }
rounded:
  chip: 6px
  control: 9px
  card: 14px
  modal: 18px
  pill: 9999px
spacing:
  rail-w: 72px
  sidebar-w: 260px
  list-w: 388px
  toolbar-h: 56px
  card-padding: 18px
  modal-padding: 24px
---

## Project overrides

MailDesk（邮枢）is a **local-first Windows desktop mail client** (WebView2 4-column layout + responsive narrow/mobile drawers + sandboxed email reader iframe). The base **Porcelain Deck** (`porcelain-deck`) visual DNA is adapted with these explicit project rules:

1. **Brand Continuity (Pine Primary + Terracotta Unread)**:
   - Keep MailDesk's muted sage-pine (`#2A6E5C` light / `#5FA690` dark) for primary action buttons (`写邮件`, `回复`, `连接我的邮箱`, active focus rings) instead of pure `#111111` black, while preserving Porcelain Deck's warm porcelain canvas (`#F5F3EE`), low-glare ivory reading/list sheets (`#FDFCFA`), warm hairlines (`#E4E0D8`), and obsidian dark mode (`#191917` / `#201F1D`).
   - Use Porcelain Deck's **Terracotta** (`#C9765B` light / `#D4856A` dark) strictly as the live/unread signal: rail unread badge, unread dot in the mail list, and required-field asterisk.
   - Replace the old saturated dark-green gradient account rail (`#173a33`) with a calm architectural slate-pine rail (`#232A27` light / `#141412` dark) so account color avatars pop cleanly without clashing.

2. **CJK Typography & Legibility Floor**:
   - **Never use `SimSun` / `STSong` / `Songti SC`** in `--font-display`: Windows renders `SimSun` jaggedly at 18–26px. Use `"Iowan Old Style", "New York", "Georgia", "PingFang SC", "Microsoft YaHei UI", sans-serif` so Latin numerals/titles carry bookish serif tone while CJK renders in crisp ClearType sans at strong weight contrast (`650–750`).
   - **Minimum readable text floor**: Body & inputs `13.5px–14px`, secondary labels/meta/steps `12px–12.5px`, micro badges/shortcuts `11px` minimum. Eliminate all `8px–10.5px` body, form label, modal subtitle, and setup-guide text.
   - Apply `font-variant-numeric: tabular-nums` to all dates, unread counts, attachment sizes, and port numbers.

3. **Zero Hardcoded Light Hexes (100% Token Discipline)**:
   - Every surface, border, text color, sticky gradient, skeleton shimmer, hover fill, and mobile drawer background across `shell.css`, `list.css`, `reader.css`, `modals.css`, `onboarding.css`, and `responsive.css` MUST consume CSS custom properties defined in `app/static/css/tokens.css`.
   - `onboarding.css` and `.boot-splash` MUST adapt cleanly to `[data-theme="dark"]`.
   - `app/mail/services/renderer.py` (`_EMAIL_FRAME_CSS` / `_EMAIL_FRAME_DARK_CSS`) MUST align its light & dark ink, link accent, blockquote hairline, and `<pre>` surfaces with Porcelain Deck tokens.

4. **Anti-AI-Slop Component Refinements**:
   - **No double-dot clutter in list rows**: Never stack `.message-account-dot` and `.unread-dot` vertically on top of each other. On unread rows, show one crisp Terracotta unread indicator aligned cleanly; in Unified Inbox, display the account identity subtly (e.g., compact account dot + short account tag or dot next to sender without colliding with the unread indicator).
   - **No loud candy avatar boxes on every row**: Keep `.sender-avatar` calm and tonal (subtle porcelain well with crisp hairline border or muted warm tint) so the sender name, subject, and unread state carry the hierarchy.
   - **No redundant ALL-CAPS English kickers above Chinese headings**: Remove or quiet noisy micro-kickers (`• ALL MAILBOXES`, `LOCAL-FIRST MAIL CLIENT`, `PRIVATE BY DEFAULT`, uppercase `.modal-kicker`) so typography and whitespace breathe.
   - **No crooked sticker onboarding**: Replace the rotated (`rotate(1.4deg)` / `rotate(-3deg)`) floating cards, mint-blue radial blobs, and tilted highlighter underline on the onboarding screen with an upright, architectural **Porcelain Deck layered card stack** (peeking hairline sheets beneath a crisp inbox preview card).
   - **No squished/wrapping toolbar buttons**: Enforce `white-space: nowrap; flex-shrink: 0;` on `.toolbar-button` so `回复`, `全部回复`, `转发`, `原始邮件` never wrap or collide.
   - **Distinct, purposeful radius scale**: Chips/badges `6px`, buttons/inputs/rows `9px`, cards/avatars `12–14px`, modals `18px`, pills/status badges `9999px`.

5. **Preserve 100% Product Functionality & Test Invariants**:
   - Preserve all existing features, keyboard shortcuts (`N/R/A/E/V/U/J/K/↑/↓/Delete///Esc/Ctrl+Enter`), `data-action` hooks, `id` attributes, ARIA roles, and `pytest` / `ruff` checks — including **`tests/test_stage4_refactor.py::test_css_modules_have_no_duplicate_top_level_selectors`** (no duplicate top-level CSS selectors across `app/static/css/*.css`).

---

# Design System: Porcelain Deck (Adapted for MailDesk)

## 1. Visual Theme & Atmosphere

MailDesk should feel like a **quiet, well-lit editorial desk** — not a mint-tinted SaaS dashboard.
- **Light Mode**: Warm porcelain canvas (`#F5F3EE`) for the sidebar and onboarding backdrop; soft ivory (`#FDFCFA`) for the mail list and reading room; `1px` warm hairlines (`#E4E0D8`) doing the structural work instead of heavy shadows.
- **Dark Mode**: Warm obsidian desk (`#191917`) with charcoal-warm reading sheets (`#201F1D`), crisp `#34322E` hairlines, and high-contrast `#E6E3DC` ink.
- **Hierarchy**: Clear typographic weight contrast, generous breathing room, calm tonal avatars, and strict single-accent discipline (Sage Pine for action, Terracotta for live unread signals).

## 2. Color Palette & Contrast

| Semantic Token | Light Value | Dark Value | Role |
|---|---|---|---|
| `--paper` | `#F5F3EE` | `#191917` | App backdrop, onboarding canvas |
| `--surface` | `#FDFCFA` | `#201F1D` | Mail list, reader pane, modals, inputs |
| `--surface-soft` | `#F0EDE6` | `#1C1B19` | Sidebar, secondary panels, subtle card fills |
| `--surface-raised` | `#F8F6F1` | `#272623` | Modal footers, elevated wells, hover cards |
| `--bubble` | `#ECE9E1` | `#2D2C28` | Tonal chips and small inset surfaces |
| `--surface-well` | `#ECE9E1` | `#2A2925` | Inset wells |
| `--surface-muted` | `#EBE8E0` | `#2A2925` | Segmented filter track, search well, button hover |
| `--surface-hover` | `#F4F1EA` | `#252421` | List row hover, interactive surface hover |
| `--line` | `#E4E0D8` | `#34322E` | Primary 1px pane & card hairlines |
| `--line-soft` | `#EDEAE3` | `#2C2A26` | Row dividers, subtle internal rules |
| `--line-strong` | `#D3CEC5` | `#46433D` | Input borders, outlined buttons |
| `--ink` | `#262523` | `#E6E3DC` | Primary headings, unread sender/subject, body ink |
| `--ink-soft` | `#3D3B37` | `#CCC8C0` | Standard body text, read subjects, toolbar labels |
| `--muted` | `#6C6963` | `#9A968E` | Secondary copy, snippets, metadata |
| `--faint` | `#928E87` | `#747069` | Timestamps, counts, placeholders (metadata only) |
| `--rail` | `#232A27` | `#141412` | Far-left account rail background |
| `--rail-soft` | `#2E3733` | `#201F1C` | Rail hover and utility surfaces |
| `--accent` | `#2A6E5C` | `#5FA690` | Primary CTA, active links, focus ring |
| `--accent-deep` | `#205849` | `#4C8F7B` | Primary CTA hover, active tab text |
| `--accent-soft` | `#DFECE6` | `#213730` | Active nav tint, selection wash |
| `--accent-faint` | `#F0F6F3` | `#1B2C27` | Selected mail row tint, info callout |
| `--coral` | `#C9765B` | `#D4856A` | Unread dot, rail unread badge, required marker |
| `--coral-soft` | `#F6EAE4` | `#36251F` | Soft terracotta wash |
| `--on-accent` | `#FDFCFA` | `#131B18` | Foreground on primary actions |
| `--danger` | `#B8564B` | `#D4766B` | Destructive actions & connection errors |
| `--warning` | `#927135` | `#CCA969` | Warning banners & starred gold accent |
| `--success` | `#358363` | `#56A885` | Online status & confirmation feedback |

## 3. Component Craft Specifications

1. **Account Rail (`.rail`, 72px)**:
   - Flat architectural slate-pine (`var(--rail)`) without radial glare.
   - Active account uses a crisp left pill bar (`3px × 20px`) + subtle white/sage outer ring.
   - Unread badge in `--coral` (`#C9765B`), tabular numerals, `11px` bold.
   - Bottom utility icons (theme, help, local lock) aligned cleanly with subtle hover well.

2. **Sidebar (`.sidebar`, 260px)**:
   - Warm porcelain `--surface-soft` background with `1px solid var(--line)` right border.
   - Clean account header (`account-name` `17px` bold, `account-email` `12px` muted) — drop noisy English `ALL MAILBOXES` kicker.
   - Primary `写邮件` button (`height: 40px`, `border-radius: 10px`, solid `var(--accent)`, `13.5px` semibold, quiet `N` keycap, subtle `transform: scale(0.985)` on `:active`).
   - Folder rows (`height: 36px`, `font-size: 13.5px`): selected state uses crisp `--surface` or `--accent-soft` pill fill with hairline/accent text.
   - Footer `.sync-card`: legible `12px` status text, crisp border, clean hover transition.

3. **Mail List Column (`.mail-column`, 388px)**:
   - Pure `--surface` background; sticky `.list-toolbar` with `border-bottom: 1px solid var(--line)`.
   - Heading `<h1>` `19px` bold + tabular count `12px`.
   - Search box (`height: 36px`, `border-radius: 9px`, `background: var(--surface-muted)`, `font-size: 13px`) lifting to `var(--surface)` with `var(--accent)` border on focus.
   - Filter tabs (`全部 / 未读 / 星标 / 含附件`) inside a **Porcelain Deck segmented well** (`background: var(--surface-muted); padding: 3px; border-radius: 9px;`), active tab elevated to `var(--surface)` with crisp `var(--ink)` semibold text and subtle lift shadow.
   - Sticky `.date-divider`: solid `var(--surface)` with `border-bottom: 1px solid var(--line-soft)`, `11.5px` semibold `var(--muted)`, no white-fade gradient bug in dark mode.
   - `.message-item`:
     - Clean 3-column grid (`32px minmax(0, 1fr) 26px`), generous vertical rhythm (`13px 14px 13px 16px`), `1px solid var(--line-soft)` hairline divider.
     - Selected row: `background: var(--accent-faint)` + crisp `3px` inset left bar (`var(--accent)`).
     - Unread state: single `6px` Terracotta (`var(--coral)`) dot + bold `var(--ink)` sender & subject — **never two stacked dots**.
     - Sender `13px`, Subject `13.5px`, Snippet `12px` (2 lines max, `line-height: 1.5`), Date `11.5px` tabular-nums.

4. **Reader Pane (`.reader`) & Sandboxed Email Frame (`renderer.py`)**:
   - `.reader-toolbar` (`min-height: 56px`): `white-space: nowrap` on every `.toolbar-button`, `height: 34px`, `font-size: 12.5px`, `gap: 6px`. Primary `回复` button solid `var(--accent)` with contrasting `--on-accent` text; secondary actions ghost-styled with clean hover well.
   - `.reader-subject`: `clamp(20px, 2vw, 26px)`, weight `700`, `line-height: 1.32`, crisp CJK rendering.
   - `.reader-meta`: clean sender avatar (`38px`), sender name `14px` bold, email `12.5px` muted, recipients `12px`, right-aligned tabular date `12px` + account pill.
   - `.attachment-card`: `var(--surface-raised)` with `1px solid var(--line)`, `10px` radius, `12.5px` filename, `11px` tabular size.
   - `.reader-reply-prompt`: Porcelain Deck pill-like composer bar (`border-radius: 12px`, `padding: 13px 16px`, `font-size: 13px`) inviting immediate reply.
   - `renderer.py`: Light ink `#2E2D2A` / headings `#262523` / links `#2A6E5C` / pre `#F0EDE6` / blockquote border `#D3CEC5`; Dark ink `#D8D4CC` / headings `#E6E3DC` / links `#6FB59F` / pre `#272623` / blockquote border `#46433D`.

5. **Onboarding (`.onboarding`) & Modals (`.modal`)**:
   - Onboarding: Warm porcelain canvas (`var(--paper)`) with full dark-mode support, zero radial neon blobs, zero rotated stickers. Right-side showcase uses a **Porcelain Deck upright stacked card preview** (main crisp preview card + 2 subtle peeking hairline deck edges beneath).
   - Modals: `18px` radius, `var(--surface)` body, `var(--surface-raised)` footer, `12.5px` form labels, `40px` inputs (`13.5px`), `13px` setup steps and help prose (`line-height: 1.7`).

## 4. Do's & Don'ts

- **Do**: Keep `tokens.css` as the single source of truth for all colors; maintain `≥ 4.5:1` contrast for all body/secondary copy; verify zero duplicate top-level CSS selectors across `app/static/css/*.css`.
- **Don't**: Never scatter raw light hexes into component CSS; never use `SimSun`; never stack nested cards inside cards; never use `< 11px` text for readable labels or instructions; never remove any existing product feature, shortcut, or `data-action` hook.
