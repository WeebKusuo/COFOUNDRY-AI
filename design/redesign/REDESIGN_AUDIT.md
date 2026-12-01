# CoFoundry AI: full redesign audit and plan

Status: **plan approved with changes (see §0)**. Nothing below has been implemented. Date: 2026-11-29.

---

## 0. Approved decisions (2026-11-29)

These override anything later in this document that disagrees.

| #   | Decision                           | Detail                                                                                                                                                                                                                                                                                                                                                                                                                                                                                   |
| --- | ---------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 1   | **Design system first, in Stitch** | No code first. Order: Stitch design system, then approval, then the 8 priority screens in Stitch, then approval, and only then global tokens and shared components in React. The old "Phase 0 in code first" is withdrawn.                                                                                                                                                                                                                                                               |
| 2   | **Berry mark approved**            | Replace the 🍓 emoji (29 places) with one custom vector/SVG Berry mark, used everywhere through one component. The word "Berry" and the ₹ equivalent stay unchanged.                                                                                                                                                                                                                                                                                                                     |
| 3   | **Hybrid confirmation UX**         | Success and error feedback appears inline or as a toast. Destructive actions (delete, close brief, revoke, decline, suspend) get a confirmation dialog. Financial actions, offers and disputes (fund/hold Berry, accept & pay, accept/counter offer, open dispute, split held Berry, refund, adjustment) get an explicit confirmation that shows the relevant details: amount, counterparty and terms. Do not force everything into a modal; do not make important confirmations subtle. |
| 4   | **Sidebar grouping approved**      | Work / Money / Account groups per role, where they fit. Every existing nav item, route and permission stays.                                                                                                                                                                                                                                                                                                                                                                             |
| 5   | **Dark mode only**                 | Across the redesigned app. No light-mode design and no theme toggle.                                                                                                                                                                                                                                                                                                                                                                                                                     |
| 6   | **No functional change**           | Keep all product functionality, API contracts, role permissions and business logic.                                                                                                                                                                                                                                                                                                                                                                                                      |
| 7   | **Landing = visual reference**     | Do not copy its layouts into dashboards.                                                                                                                                                                                                                                                                                                                                                                                                                                                 |
| 8   | **Anti-patterns**                  | No generic SaaS dashboard look, no excessive gradients, no unnecessary cards, no decorative AI-style clutter.                                                                                                                                                                                                                                                                                                                                                                            |

Proposed sidebar groups (layout only; items, paths and order inside each group unchanged):

| Role      | Work                                                                 | Money                | Account          |
| --------- | -------------------------------------------------------------------- | -------------------- | ---------------- |
| Founder   | Overview, Profile, Briefs, Candidates, Interviews, Requests, Matches | Offers, Wallet, Plan | Safety & account |
| Candidate | Overview, Profile, Inbox, Matches                                    | Offers, Wallet       | Safety & account |
| Moderator | Overview, Case queue                                                 | none                 | Account security |
| Admin     | Overview, Users, Audit log, Disputes                                 | Payments             | Account security |

Note: the admin order changes visually (Disputes moves into Work, above Payments in Money). Paths and
permissions do not change.

Revised sequence: see §7. The Stitch prompts are in `design/redesign/STITCH_PROMPTS.md`.

Visual reference: the approved landing page (`design/redesign/landing/`, live at `/`).
Evidence for this audit: the route table (`apps/web/src/app/routes.tsx`), the role navigation
(`apps/web/src/features/workspace/nav.ts`), the shared components (`apps/web/src/components/`), and the
130 captured states in `design/screenshots/desktop-dark/` (see `design/screenshots/INDEX.md`).

---

## 1. Summary

- **46 screen entries** (7 public/auth, 17 founder, 11 candidate, 4 moderator, 7 admin). Several are
  one shared component rendered per role (offers, matches, requests, wallet, account security). They
  cover **~130 captured states**.
- Every screen is built and working. There are no placeholder screens left.
- The app is almost entirely **token-driven**. Only 1 `dark:` utility exists, and every colour comes from
  `--c-*` variables in `styles/index.css`. **A large share of the visual change can come from the
  foundation layer** (tokens, fonts, ~12 UI primitives, the app shell) without touching feature logic.
- The biggest problems are not colour. They are **information architecture and hierarchy**:
  - overview pages repeat the sidebar,
  - every section is the same bordered box,
  - status is a tiny badge instead of a visible lifecycle,
  - money and tables are hard to scan.
- Approved route (§0, §7): **Stitch design system → 8 anchor screens in Stitch → foundation in code →
  screens in code**. Every other screen is a composition of the patterns those 8 establish.

---

## 2. Design direction (locked)

| Item      | Decision                                                                                                                                                                                                                                                         |
| --------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Theme     | Dark only. Remove the theme toggle and the light theme.                                                                                                                                                                                                          |
| Palette   | Obsidian `#121211` canvas, `#1e1e1b` surface, `#181816` sunk, bone `#f3f0e9` ink, coral `#f2834c` primary, violet `#7c5cff` secondary, cream `#f3f1ec` highlight cards. Status colours stay (success/caution/danger/info), each always paired with a text label. |
| Type      | Instrument Serif: page titles and section titles. Schibsted Grotesk: body and UI. IBM Plex Mono: numbers, ids, labels and status.                                                                                                                                |
| Geometry  | 4–8px radii (landing values), 1px hairlines, restrained glow (coral on the primary action and the active state only).                                                                                                                                            |
| Hierarchy | One serif title per page, one coral primary action per view, violet for "shared/both sides" information.                                                                                                                                                         |
| Rule      | Dashboards do **not** copy landing layouts. No ribbons, marquees or hero glows inside the app. Editorial accents are reserved for page headers, empty states and the moments that matter (match score, offer agreed, sprint complete).                           |

---

## 3. Screen inventory

Legend for "Look today":

- **G**: generic (correct but default-looking)
- **I**: inconsistent with other screens
- **D**: visually disconnected from the landing page

The landing page itself is now **OK**.

### 3.1 Public and auth (`PublicLayout`, `AuthLayout`)

| #   | Screen                                              | Route                                 | States captured | Look today | Notes                                                                   |
| --- | --------------------------------------------------- | ------------------------------------- | --------------- | ---------- | ----------------------------------------------------------------------- |
| P1  | Landing                                             | `/`                                   | 1               | OK         | Done (new).                                                             |
| P2  | Design system                                       | `/design-system`                      | 1               | D          | Internal reference. Rebuild last as the living style guide.             |
| P3  | Not found                                           | `*`                                   | 1               | G          | Plain text page.                                                        |
| A1  | Sign in (+ error, signed-out notice, two-step code) | `/sign-in`                            | 4               | D          | Closest to the new look already: split layout, coral bar. Small effort. |
| A2  | Sign up (+ filled, check email)                     | `/sign-up`                            | 3               | D          | Role choice (founder/candidate) deserves a strong visual.               |
| A3  | Verify email (+ done)                               | `/verify-email`                       | 2               | G          | Same layout as the others.                                              |
| A4  | Forgot / reset password (+ sent, mismatch)          | `/forgot-password`, `/reset-password` | 4               | G          | Same layout as the others.                                              |

### 3.2 Founder (`/founder`, 11 nav items)

| #   | Screen                                                                                                             | Route                                             | States | Look today | What is wrong                                                                                                                                                          |
| --- | ------------------------------------------------------------------------------------------------------------------ | ------------------------------------------------- | ------ | ---------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| F1  | Overview                                                                                                           | `/founder`                                        | 2      | G, I       | Three stacked status rows plus an "Areas in this workspace" grid that repeats the sidebar. No sense of "what to do next".                                              |
| F2  | Profile                                                                                                            | `/founder/profile`                                | 1      | G          | Plain form.                                                                                                                                                            |
| F3  | Briefs list (+ empty, new-title form)                                                                              | `/founder/briefs`                                 | 3      | G          | Single small card on a wide empty canvas.                                                                                                                              |
| F4  | Brief editor / published brief                                                                                     | `/founder/briefs/:briefId`                        | 2      | G          | Long two-column form/preview. Confidential fields only marked by small badges.                                                                                         |
| F5  | Candidates (recommendations)                                                                                       | `/founder/candidates`                             | 5      | I          | Core product screen. Score factors are shown but read like a form; the 3 counts (recommended/provisional/near) are weak. Should echo the landing score card.           |
| F6  | Interviews list                                                                                                    | `/founder/interviews`                             | 2      | G          | Plain list.                                                                                                                                                            |
| F7  | Interview detail / report (+ in progress, review, reviewed, request sent, correction)                              | `/founder/interviews/:id`                         | 6      | G          | Densest screen (765-line `ReportView`, `HumanReview`, `TrustSections`). Weak scanning hierarchy between summary, per-question answers, coding result and human review. |
| F8  | Requests list                                                                                                      | `/founder/requests`                               | 2      | G          | Plain list.                                                                                                                                                            |
| F9  | Request detail                                                                                                     | `/founder/requests/:id`                           | 1      | G          | Plain detail page.                                                                                                                                                     |
| F10 | Matches list                                                                                                       | `/founder/matches`                                | 2      | G          | Plain list.                                                                                                                                                            |
| F11 | Match detail + trial sprint (propose, waiting, review, completed)                                                  | `/founder/matches/:id`                            | 5      | G          | Sprint lifecycle is told through stacked panels. No visible stepper (`SprintPanel` 915 lines).                                                                         |
| F12 | Offers list                                                                                                        | `/founder/offers`                                 | 2      | G          | Statuses as small badges.                                                                                                                                              |
| F13 | New offer                                                                                                          | `/founder/offers/new`                             | 1      | G          | Long form.                                                                                                                                                             |
| F14 | Offer detail (sent, counter, agreed, fund, not enough Berry, in progress, delivered, paid, dispute form, disputed) | `/founder/offers/:id`                             | 9      | G          | Richest state machine in the app. Today each state replaces panels; the user cannot see where they are in the flow.                                                    |
| F15 | Wallet (+ checkout, top-up done, history) and receipt                                                              | `/founder/wallet`, `/founder/wallet/receipts/:id` | 5      | G, I       | 4 equal stat tiles; "1,200 Berry" wraps onto two lines; 🍓 emoji used as the currency mark (29 places in code).                                                        |
| F16 | Plan                                                                                                               | `/founder/plan`                                   | 2      | G          | Simple.                                                                                                                                                                |
| F17 | Safety & account (2FA setup, recovery codes, sessions, blocks, reports, corrections)                               | `/founder/account`                                | 4      | G          | Long single column (`SecuritySections` 775 lines).                                                                                                                     |

### 3.3 Candidate (`/candidate`, 7 nav items)

| #   | Screen                                                                                                                     | Route                               | States | Look today | What is wrong                                                                                                                      |
| --- | -------------------------------------------------------------------------------------------------------------------------- | ----------------------------------- | ------ | ---------- | ---------------------------------------------------------------------------------------------------------------------------------- |
| C1  | Overview                                                                                                                   | `/candidate`                        | 2      | G, I       | Same pattern as F1. `INDEX.md` notes it "looks the same for every candidate".                                                      |
| C2  | Profile (+ resume)                                                                                                         | `/candidate/profile`                | 2      | G          | Long form: skills, projects, availability, interests, discovery switch, resume (592 + 322 lines).                                  |
| C3  | Inbox (invitations / requests tabs, empty)                                                                                 | `/candidate/inbox`                  | 3      | G          | List items have no urgency (expiry) emphasis.                                                                                      |
| C4  | Invitation (confidentiality, consents, accepted) + candidate report view (+ correction request)                            | `/candidate/inbox/:id`              | 6      | G          | Consent moment deserves weight.                                                                                                    |
| C5  | Prepare / readiness check                                                                                                  | `/candidate/interviews/:id/prepare` | 1      | G          | Camera, mic meter and resume in plain panels.                                                                                      |
| C6  | Interview room (entry, question, recording, transcript edit, follow-up, finish confirm, coding, submit confirm, submitted) | `/candidate/interviews/:id/room`    | 9      | I          | Most immersive moment. Decent structure (orb, camera, transcript) but looks like the dashboard. Should feel like a focused "room". |
| C7  | Request detail (accept/decline, accepted)                                                                                  | `/candidate/requests/:id`           | 2      | G          | Shared component with F9.                                                                                                          |
| C8  | Matches list + match detail (approve sprint, active, report problem, completed)                                            | `/candidate/matches…`               | 5      | G          | Shared with F10/F11.                                                                                                               |
| C9  | Offers list + offer detail (new, counter form, counter sent, agreed-not-funded, held/submit, submitted, paid, dispute)     | `/candidate/offers…`                | 9      | G          | Shared with F12/F14 (`viewer` prop).                                                                                               |
| C10 | Wallet (earnings, payout details)                                                                                          | `/candidate/wallet`                 | 3      | G          | Payout form plus stats.                                                                                                            |
| C11 | Safety & account                                                                                                           | `/candidate/account`                | 1      | G          | Shared with F17.                                                                                                                   |

### 3.4 Moderator (`/moderator`, 3 nav items)

| #   | Screen                                                          | Route                  | States | Look today | What is wrong                                            |
| --- | --------------------------------------------------------------- | ---------------------- | ------ | ---------- | -------------------------------------------------------- |
| M1  | Overview (case counts)                                          | `/moderator`           | 1      | G          | Only counts.                                             |
| M2  | Case queue                                                      | `/moderator/cases`     | 1      | G          | Select filter plus rows.                                 |
| M3  | Case detail (before claim, claimed + resolution form, resolved) | `/moderator/cases/:id` | 3      | G          | Evidence and resolution form are not visually separated. |
| M4  | Account security                                                | `/moderator/account`   | 1      | G          | Shared with A-security.                                  |

### 3.5 Admin (`/admin`, 6 nav items)

| #   | Screen                                                                                     | Route                      | States | Look today | What is wrong                                                                                                    |
| --- | ------------------------------------------------------------------------------------------ | -------------------------- | ------ | ---------- | ---------------------------------------------------------------------------------------------------------------- |
| D1  | Overview                                                                                   | `/admin`                   | 1      | G, I       | Card grid that repeats the sidebar.                                                                              |
| D2  | Users (lookup, result card, MFA reset)                                                     | `/admin/users`             | 2      | G          | Plain lookup form.                                                                                               |
| D3  | Audit log                                                                                  | `/admin/audit`             | 1      | G          | Raw ids and wrapped key=value details overflow; hard to scan.                                                    |
| D4  | Payments (reconciliation, orders, refunds, adjustments, payouts, duplicates, founder plan) | `/admin/payments`          | 1      | G          | Very long page (AdminPages 897 + Payouts 390 + DuplicatePayments 337 + FounderPlan 334 lines). Needs sectioning. |
| D5  | Disputes list                                                                              | `/admin/disputes`          | 1      | G          | Plain list.                                                                                                      |
| D6  | Dispute detail (split held Berry)                                                          | `/admin/disputes/:offerId` | 1      | G          | Plain detail page.                                                                                               |
| D7  | Account security                                                                           | `/admin/account`           | 1      | G          | Shared.                                                                                                          |

---

## 4. Cross-cutting findings

1. **App shell** (`AppShell.tsx`): plain text sidebar, no grouping, no role identity. The top bar
   crowds service status, theme toggle, name, email and sign-out. The amber DEMO strip spans the full
   width. Content is left-aligned with dead space on the right at 1440px.
2. **Primary actions** are white blocks with tiny mono uppercase labels (`label-mono`, 38 uses) and have
   weak affordance. The new primary should be coral with sentence-case Grotesk labels. Mono stays for
   meta labels only.
3. **Card monotony**: every section uses the same `Card` and the same header. No variants exist for
   "hero / sunk / highlight (cream) / notice".
4. **Overviews duplicate navigation** (F1, C1, D1). They should become "next action + status" pages
   built from data they already load. No new data.
5. **Lifecycle invisibility**: offers (10 states), sprints (5), interviews, requests and cases all show
   status as a small badge. A shared **LifecycleStepper** driven by the existing status values would
   explain most of the flows.
6. **Numbers and money**: the Berry amount wraps, values are not tabular, and an emoji is used as the
   currency mark. Needs a **Money** component (mono, tabular, Berry mark + ₹ equivalent) and **StatTile**.
7. **Tables** (14 `<table>` uses in 8 files: admin, report, coding, sprint, candidate card) have no shared style for
   ids (truncate + copy), timestamps or long detail cells.
8. **Forms**: inputs are flat; required markers are "(REQUIRED)" in mono caps; long forms (brief editor,
   candidate profile, new offer) have no section navigation.
9. **Confirmations are inline**: there are no modal dialogs or toasts in the app today. Per decision 3
   (§0) this becomes hybrid: inline/toast feedback, dialogs for destructive actions, and detailed
   confirmations for money, offers and disputes. Both the dialog and the toast are new components. The
   tests that drive today's inline confirmations will need updating in the same change.
10. **Trust notices** (AI-assisted, experimental, not a hiring decision, no unpaid work) are a product
    principle. They deserve one consistent **Notice** style in violet, not a generic alert.
11. **Empty states** are plain text. Use editorial serif one-liners plus a single action.

---

## 5. Reusable patterns (component library v2)

Restyle existing primitives (same names and props, so features keep working):
`Button / ButtonLink` (primary coral, secondary, ghost, danger), `Badge`, `Card` (+ variants), `Alert`,
`Field` (Input/Textarea/Select), `ChipGroup`, `SegmentedChoice`, `Switch`, `Tabs`, `Spinner`,
`States` (Loading/Empty/Error/QueryState), `Logo`, `AppShell`, `PublicLayout`, `AuthLayout`.

New, presentation-only components (no new data):

| Component                                                                             | Used by                                                              |
| ------------------------------------------------------------------------------------- | -------------------------------------------------------------------- |
| `PageHeader`: breadcrumb, serif title, status, meta line, actions                     | every screen                                                         |
| `Panel` variants: default / sunk / cream highlight / notice                           | every screen                                                         |
| `StatTile` + `Money` (Berry mark, ₹, tabular)                                         | wallets, plan, offers, admin payments, overviews                     |
| `LifecycleStepper`: driven by existing status enums                                   | offers, sprints, interviews, requests, cases                         |
| `ScoreBreakdown`: factor × weight = points (same visual as the landing card)          | candidates, match, report                                            |
| `TermsSheet`: agreed terms, due date, fingerprint                                     | offers, matches, disputes, briefs                                    |
| `DataTable`: mono numerics, id truncate + copy, timestamp column                      | admin, audit, report, sprint                                         |
| `NextActionList`: "your turn" items from existing counters                            | founder/candidate/moderator/admin overviews                          |
| `TrustNotice`                                                                         | reports, offers, interview room                                      |
| `Toast` (aria-live, auto-dismiss, never the only record of an error)                  | success/error feedback                                               |
| `ConfirmDialog` (native `<dialog>`, focus trap, Escape to cancel)                     | destructive actions                                                  |
| `FinancialConfirm`: dialog variant showing amount (Berry + ₹), counterparty and terms | fund/hold, accept & pay, counter, dispute, split, refund, adjustment |
| `InlineConfirm`: lightweight, non-destructive confirmations                           | invite to interview, finish conversation, submit solution            |
| `BerryMark` (SVG) inside `Money`                                                      | everywhere the 🍓 emoji appears today                                |
| `Transcript` / `QuestionBlock`                                                        | interview room, report                                               |
| `SectionNav`: in-page anchors for long forms                                          | brief editor, profile, new offer, admin payments                     |

---

## 6. Constraints that must be preserved

- **Routes, role gating and nav**: `routes.tsx`, `RequireRole`, `nav.ts` (single source of nav and
  purposes), `NavBadge` (polls `/offers/summary`). The server enforces permissions; the UI must not
  change what is shown to whom.
- **APIs and business logic**: no change to `lib/api`, query keys, mutations or status handling. The
  redesign changes markup and styles only, except for the dark-only theme removal below.
- **Accessible names are test contracts**: 361 unit tests and 13 Playwright specs query by role and
  name (e.g. headings "Founder workspace", buttons "Sign in", "Sign out", "Open navigation", links
  "Create an account"). Keep wording, or update tests deliberately in the same change.
- **Dark-only has real code impact**: `lib/theme.tsx`, `public/theme-init.js`, `ThemeToggle`, the
  `cofoundry-theme` storage key, 2 theme tests, and `CodeEditor` (Monaco follows the resolved theme).
  All must be changed together.
- **Responsive**: `e2e/tests/responsive.spec.ts` checks mobile. App screens must stay usable at 390px
  even if desktop is designed first.
- **CSP**: self-hosted fonts only, no CDN scripts or styles, no `data:` assets (`assetsInlineLimit: 0`).
  Stitch output (Tailwind CDN, Google Fonts) is a reference, never pasted as is.
- **Accessibility (Contract Section 02)**: colour is never the only signal, visible focus ring,
  reduced motion respected, skip link, labelled forms.
- **Product truths in UI copy**: demo-account banner, "Test payment (no money moves)", Berry = ₹1,
  escrow wording, terms fingerprints, AI-assisted/experimental notices, confidentiality notice, consent
  checkboxes. The design may restyle these but must not drop them.
- **Interview room**: camera/mic permission flows, timer, recording, editable transcript, Monaco coding
  round (lazy chunk). Layout can change; behaviour cannot.

---

## 7. Revised sequence (approved)

Each stage ends with an approval gate. Nothing moves to code before Stage 2 is approved.

### Stage 1: Shared design system in Stitch, then approval

One Stitch board that defines:

- the dark palette and status colours,
- type scale (serif / sans / mono),
- spacing and radii,
- the Berry mark and Money format,
- every component in §5 with its states (default, hover, focus, disabled, loading, error),
- the sidebar with Work / Money / Account groups,
- PageHeader, Toast, ConfirmDialog and FinancialConfirm.

Prompt: `STITCH_PROMPTS.md` → "Stage 1".

### Stage 2: The 8 priority screens in Stitch, in this order, then approval

| Order | Screen                            | States to design                                                            | Establishes                                                  |
| ----- | --------------------------------- | --------------------------------------------------------------------------- | ------------------------------------------------------------ |
| 1     | App shell + Founder overview (F1) | demo founder; brand-new founder (empty)                                     | Shell, grouped sidebar, PageHeader, NextActionList, StatTile |
| 2     | Founder candidates results (F5)   | results; invite confirm; invitation sent                                    | ScoreBreakdown, candidate card                               |
| 3     | Founder interview report (F7)     | evaluated report; human review saved                                        | Long-read layout, QuestionBlock, TrustNotice                 |
| 4     | Offer detail (F14 / C9)           | agreed → hold Berry (FinancialConfirm); delivered → accept & pay or dispute | LifecycleStepper, TermsSheet, Money, FinancialConfirm        |
| 5     | Wallet (F15)                      | with history; add-Berry checkout                                            | Money, StatTile, DataTable                                   |
| 6     | Interview room (C6)               | question / recording; coding                                                | Focus "room" layout, Transcript, camera tile                 |
| 7     | Sign in (A1)                      | empty; error; two-step code                                                 | AuthLayout                                                   |
| 8     | Admin audit log (D3)              | with rows                                                                   | Ops DataTable                                                |

Prompts: `STITCH_PROMPTS.md` → "Stage 2". Each prompt attaches the matching current screenshot from
`design/screenshots/desktop-dark/` plus the landing screenshot as the style reference.

### Stage 3: Foundation in React (formerly "Phase 0"), only after Stages 1 and 2 are approved

1. Dark only: point `--c-*` at the approved palette, add violet/cream/serif/mono tokens, and remove the
   light theme and toggle together (theme lib, init script, toggle, theme tests, Monaco theme).
2. Load the three fonts globally (already installed).
3. Restyle the existing primitives. Add PageHeader, Panel, Money + BerryMark, StatTile,
   LifecycleStepper, ScoreBreakdown, TermsSheet, DataTable, Toast, ConfirmDialog, FinancialConfirm.
4. AppShell with grouped sidebar.
5. Run all unit and e2e tests and re-capture screenshots.

### Stage 4: The 8 priority screens in React

Same order as Stage 2.

### Stage 5: Derived screens (code from the approved patterns; Stitch only where a screen needs its own idea)

- From 1: Candidate, Moderator and Admin overviews.
- From 2 and 3: Interviews list, candidate report view, invitation, prepare.
- From 4: Match + sprint detail, request detail, offers list, new offer, dispute detail, case detail.
- From 5: Plan, receipt, candidate wallet (payout form), admin payments.
- From 7: Sign up, verify, forgot/reset, two-step.
- From 8: Users, disputes list, case queue.
- Forms (brief editor, profiles, account security): Field + SectionNav. The brief editor gets one Stitch
  pass (long-form pattern).

### Stage 6: Polish

404, error page, empty states, Design system page rebuilt as the living style guide, mobile pass
(390px) against `responsive.spec.ts`, full screenshot re-capture.

### Rules for every Stitch prompt

- Same data and actions as the current screen. Nothing added, nothing removed.
- 1440px desktop, dark only.
- No invented metrics, charts, avatars, photos or features. Anything invented is dropped in code.
- Stitch HTML is a reference only. It is never pasted as is (CSP: no CDN scripts or Google Fonts).
