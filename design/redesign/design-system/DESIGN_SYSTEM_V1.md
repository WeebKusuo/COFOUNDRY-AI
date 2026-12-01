---
name: CoFoundry AI Application Design System v1
version: 1.0.0-canonical
colors:
  canvas: '#121211'
  surface: '#1E1E1B'
  surface-sunk: '#181816'
  line: '#3B3B36'
  line-strong: '#52524C'
  ink: '#F3F0E9'
  ink-muted: '#AAA79F'
  ink-faint: '#6E6C65'
  coral: '#F2834C'
  coral-hover: '#FF9B66'
  coral-soft: '#2E1F18'
  violet: '#7C5CFF'
  violet-soft: '#211B33'
  cream: '#F3F1EC'
  status-success: '#86C7A0'
  status-caution: '#E3B25E'
  status-danger: '#F08B78'
  status-info: '#9AABF2'
typography:
  page-title:
    fontFamily: Instrument Serif
    fontSize: 40px
    fontWeight: '400'
    lineHeight: '1.15'
    letterSpacing: '-0.015em'
  section-title:
    fontFamily: Instrument Serif
    fontSize: 28px
    fontWeight: '400'
    lineHeight: '1.25'
    letterSpacing: '-0.01em'
  body-regular:
    fontFamily: Schibsted Grotesk
    fontSize: 16px
    fontWeight: '400'
    lineHeight: '24px'
    letterSpacing: '0em'
  body-compact:
    fontFamily: Schibsted Grotesk
    fontSize: 14px
    fontWeight: '400'
    lineHeight: '20px'
    letterSpacing: '0em'
  labels-mono:
    fontFamily: IBM Plex Mono
    fontSize: 12px
    fontWeight: '500'
    lineHeight: '1.3'
    letterSpacing: '0.08em'
    textTransform: uppercase
  numbers-mono:
    fontFamily: IBM Plex Mono
    fontSize: 14px
    fontWeight: '500'
    lineHeight: '1.4'
    fontVariantNumeric: tabular-nums
rounded:
  controls: 4px
  panels: 8px
  pill: 9999px
spacing:
  space-xs: 4px
  space-sm: 8px
  space-md: 12px
  space-lg: 16px
  space-xl: 24px
  space-2xl: 32px
  space-3xl: 48px
---

# CoFoundry AI / Canonical Application Design System v1

Authoritative master design specification, tokens, component patterns, and layout architecture for the CoFoundry AI multi-role platform (Founder, Candidate, Moderator, Admin).

---

## 1. Brand Identity & Visual Ethos
- **Design Philosophy:** Dark Editorial + Technical Intelligence.
- **Auditable & Formulaic:** Black-box AI matching is replaced by verifiable factor weights, transparent formulas, and unedited interview transcript visibility.
- **Editorial Literary Authority:** Classical high-contrast serif headlines (`Instrument Serif`) paired with hyper-legible neutral grotesque interface body copy (`Schibsted Grotesk`) and clinical tabular telemetry (`IBM Plex Mono`).
- **Composition Discipline:** Strictly one serif title per page. Exactly one coral primary action per view. Restrained coral glow reserved exclusively for primary action anchors and active navigation indicators.

---

## 2. Approved Color Tokens & Semantics

### Primary Surfaces & Structural Wire
- `canvas`: `#121211` — Obsidian floor canvas ground.
- `surface`: `#1E1E1B` — Primary structural cards, panels, modals, and navigation chrome.
- `sunk`: `#181816` — Recessed factor containers, table wells, and code/input fields.
- `line`: `#3B3B36` — Default 1px hairline structural borders and dividers.
- `line-strong`: `#52524C` — Active borders, hover states, and input focus outlines.

### Typography & Content Ink
- `ink`: `#F3F0E9` — Bone-white primary reading text, numbers, and display serifs.
- `ink-muted`: `#AAA79F` — Secondary explanations, candidate tags, and factor descriptions.
- `ink-faint`: `#6E6C65` — Inactive controls, subtle metadata, and tertiary helper notes.

### Brand Accents & Telemetry
- `coral`: `#F2834C` — Primary action anchor, active navigation node, and signal focus.
- `coral-hover`: `#FF9B66` — Interactive hover and elevated state.
- `coral-soft`: `#2E1F18` — Subtle coral ground for badges, metrics, and accent wells.
- `violet`: `#7C5CFF` — Secondary AI telemetry, candidate verification, and benchmark tags.
- `violet-soft`: `#211B33` — Subtle violet surface tint for algorithmic indicators.
- `cream`: `#F3F1EC` — High-visibility contrast card surface reserved strictly for financial/escrow summaries (rendered with `#121211` ink).

### Semantic Status Tokens
*Every status color must always be paired with a readable textual label:*
- `success`: `#86C7A0` | Delivered & Paid
- `caution`: `#E3B25E` | Escrow Awaiting / Provisional
- `danger`: `#F08B78` | Dispute & Escrow Hold
- `info`: `#9AABF2` | Under Review / Algorithmic Guidance

---

## 3. Typography Scale & Families

- **Display & Headings:** `Instrument Serif` (400 weight).
  - Page Title: `40px` (line height 1.15, tracking -0.015em). Strictly one per page.
  - Section Title: `28px` (line height 1.25, tracking -0.01em).
- **UI & Operational Body:** `Schibsted Grotesk` (400, 500, 600 weight).
  - Body Regular: `16px` (line height 24px).
  - Body Compact: `14px` (line height 20px). Minimum body text size across all UI controls.
  - All button labels enforce sentence-case in Schibsted Grotesk.
- **Telemetry, Numbers & Badges:** `IBM Plex Mono` (400, 500, 600 weight).
  - Technical Labels: `12px` uppercase, letter-spacing `0.08em`.
  - Tabular Numbers: `font-variant-numeric: tabular-nums` for currency amounts, timestamps, and factor weights.

---

## 4. Spacing Scale & Corner Radii

- **Spacing Rhythm:** `4px` (space-xs), `8px` (space-sm), `12px` (space-md), `16px` (space-lg), `24px` (space-xl), `32px` (space-2xl), `48px` (space-3xl).
- **Corner Radii:**
  - `4px` (controls, buttons, inputs, status badges).
  - `8px` (structural panels, dialogs, cards, modal frames).
  - `9999px` (pill badges exclusively).
- **Hairlines:** Crisp `1px` structural borders (`#3B3B36`). Zero muddy drop shadows.

---

## 5. Berry Currency & Money Component

- **Custom Vector Berry Glyph:** Simple geometric vector berry mark in coral (`#F2834C`), never an emoji.
- **Standard Scales:** 12px (inline), 16px (standard), 20px (display).
- **Exchange Peg:** `1 Berry = ₹1.00`. Held in escrow before trial sprint commencement.
- **Money Component Syntax:** Non-wrapping formatted string: `25,000 Berry (₹25,000)`.
- **Variants:** Large (Display), Default (Panel/Header), Inline (Body text).

---

## 6. Buttons & Interactive Controls

- **Variants:**
  - `Primary Coral`: `bg-coral` (`#F2834C`), text `#121211`, 4px radius. Sentence-case.
  - `Secondary Outlined`: `border 1px #3B3B36`, text `#F3F0E9`, background transparent or `#1E1E1B`.
  - `Ghost`: Minimalist text button with subtle underline on hover.
  - `Destructive`: Outline or soft danger tint with `#F08B78` text/border.
- **States:** Default, Hover, Focus Ring (2px coral outline offset), Disabled (35% opacity), Loading (inline CSS spinner).
- **Sizes:** S (32px), M (40px), L (48px).

---

## 7. Form Fields & Input Controls

- **Controls:** Text Input, Textarea, Select Dropdown, Checkbox, Radio, Switch Toggle, Segmented Choice, Chip Groups.
- **States:** Default (`#181816` sunk ground, `#3B3B36` line), Hint text (`#6E6C65`), Required marker (`#F2834C` asterisk), Error validation message (`#F08B78`), Focus ring (`#52524C` / `#F2834C`), Disabled.

---

## 8. Canonical Status Badges (15 Platform States)

Every status badge features an explicit text label paired with its semantic color:
1. `Draft` (Mono border, faint ink)
2. `Open` (Mono border, muted ink)
3. `Closed` (Mono border, sunk ground)
4. `Invited` (Violet-soft, violet text)
5. `Submitted` (Violet-soft, violet text)
6. `Report ready` (Success-soft, success text)
7. `Waiting for contributor` (Caution-soft, caution text)
8. `Agreed – waiting for Berry` (Caution-soft, caution text)
9. `In progress` (Violet-soft, violet text)
10. `Delivered` (Success-soft, success text)
11. `Paid` (Success-soft, success text)
12. `In dispute` (Danger-soft, danger text)
13. `Open – waiting for moderator` (Caution-soft, caution text)
14. `In review` (Info-soft, info text)
15. `Resolved` (Success-soft, success text)

---

## 9. Offer & Sprint Lifecycle Stepper

- **Linear Progression:**
  1. `Offered` (Brief published, candidate invited)
  2. `Agreed` (Both sides accept trial sprint terms)
  3. `Berry held` (100% Berry locked in vault escrow)
  4. `Delivered` (Pull request / artifact submitted)
  5. `Paid` (Automatic test pass or mutual release)
- **Branch Exception:** `In dispute` (Escrow frozen, neutral CoFoundry moderator assigned).
- **Node States:** Completed (green checkmark), Current (pulsing active node with border), Upcoming (faint line and node).

---

## 10. Panels, Notices & Alerts

- **Standard Surface Panel:** `#1E1E1B` background, 8px radius, `#3B3B36` border.
- **Sunk Well:** `#181816` recessed ground for tabular telemetry and factor matrices.
- **Cream Accent Card:** High-contrast `#F3F1EC` card with `#121211` text reserved for verified escrow and financial commitments.
- **Violet Left-Rule Notices (3px solid `#7C5CFF`):**
  - *AI-assisted*: Specification and interview summaries drafted via neural worker agents.
  - *Experimental*: Telemetry traces actively tracking code verification.
  - *Not a hiring decision*: Deliverable verification solely evaluates bounded sprint milestone completion.
  - *No unpaid work*: 100% Berry deposited in smart contract escrow prior to branch creation.
- **Alerts:** Caution Banner (yellow accent) and Danger Escrow Hold Banner (coral/danger accent).

---

## 11. Page Header, Stat Tiles & Data Tables

- **Standard Page Header:** Back link (`← Return to Briefs`), Instrument Serif headline, uppercase mono metadata bar, status chip, and right-aligned action buttons (`Review Interview Report`, `Fund Berry Escrow`).
- **Stat Tile:** Label (IBM Plex Mono 12px uppercase), Money / Metric figure (non-wrapping), single-line caption. Strictly no vanity sparklines.
- **Data Table:**
  - Header: IBM Plex Mono 11px uppercase tracking.
  - Numbers & Currency: Right-aligned IBM Plex Mono with `tabular-nums`.
  - IDs: Hexadecimal truncated with copy button.
  - Timestamps: ISO standard in IBM Plex Mono.
  - Text cells: Clamped to two lines with ellipsis.

---

## 12. Navigation Chrome & System States

- **Tabs:** Border-bottom active indicator in coral (`#F2834C`) with count badges (`Offers 1`).
- **Empty State:** Clean centered layout with Instrument Serif one-liner (`No active offers pending`), contextual helper text, and a single primary action button.
- **Loading State:** Centered pulsing circular indicator with mono status text (`Generating Dossier...`).
- **Error State:** Warning indicator with clear diagnosis and `Retry` action trigger.

---

## 13. Feedback Overlays & Financial Modals

- **Toasts:** Compact floating notifications with dismiss cross (Escrow Deposit Confirmed, Deposit Incomplete).
- **Destructive Confirmation:** Warning dialog with explicit confirmation phrase.
- **Financial Authorization Modal:**
  - Header: Lock icon with `Financial Authorization: Confirm Berry Escrow Deposit`.
  - Body: Total Deposit (`25,000 Berry (₹25,000)`), Counterparty (`@vikram_dev`), Sprint terms (`10-hour bounded trial sprint within 14 calendar days`).
  - Mandatory Acknowledgment Checkbox: *"I understand that 25,000 Berry will be held in escrow and released upon milestone completion or mutual agreement."*
  - Actions: Secondary `Cancel` and Primary Coral `Confirm & Lock Berry`.

---

## 14. Application Shell & Workbench Grid

- **Layout Structure:**
  - **Left Sidebar Dock:** Fixed `240px` width.
    - Brand mark: `CoFoundry.AI` with role tag (`FOUNDER`).
    - Grouped Navigation:
      - `Work`: Overview, Profile, Briefs, Candidates, Interviews, Offers (with count badge `1`), Trial Sprints.
      - `Money`: Berry Wallet, Escrow Vault, Payout History.
      - `Account`: Safety & Account, Settings.
  - **Top Navigation Bar:** Breadcrumb context, `Sandbox Mode` notice, user profile chip (`Rohan (PayPilot)`), and Sign Out trigger.
  - **Content Container:** Bounded maximum width of `1120px` centered within a fluid 1440px desktop frame.
