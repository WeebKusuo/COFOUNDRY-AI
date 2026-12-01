# Stitch prompts: design system + 8 priority screens

Use these in Google Stitch in order. Paste the **shared brief** at the top of every prompt (or keep it in
the same Stitch project so it carries over). Approve Stage 1 before starting Stage 2.

Attachments for every prompt:

- the style reference: `design/redesign/landing/screen.png`,
- the current screen(s) named in that prompt from `design/screenshots/desktop-dark/`.

After each screen, save Stitch's `code.html` + `screen.png` into `design/redesign/<NN-screen-name>/`,
the same way as `design/redesign/landing/`.

---

## Shared brief (paste first, every time)

```
Product: CoFoundry AI — founders find backend contributors, run a 15-minute AI-assisted
interview, read the same report as the candidate, agree a paid, capped trial sprint and
paid offers. Currency: Berry (1 Berry = ₹1), held in escrow before work starts.
Roles: Founder, Candidate, Moderator, Admin.

Visual identity: match the attached landing page. "Dark editorial + technical intelligence".
- Dark only. Canvas #121211, surface #1E1E1B, sunk #181816, line #3B3B36, strong line #52524C,
  ink #F3F0E9, muted #AAA79F, faint #6E6C65, coral (primary) #F2834C, coral hover #FF9B66,
  coral soft #2E1F18, violet (shared/both-sides info) #7C5CFF, violet soft #211B33,
  cream highlight #F3F1EC. Status: success #86C7A0, caution #E3B25E, danger #F08B78,
  info #9AABF2 — every status colour always paired with a text label.
- Type: Instrument Serif for page and section titles only; Schibsted Grotesk for UI and body
  (min 14px body); IBM Plex Mono for numbers, ids, timestamps, small labels and status.
- Geometry: radius 4px (controls) / 8px (panels), 1px hairlines, restrained coral glow only on
  the primary action and the active nav item.
- One serif title per page. One coral primary action per view.

This is an application screen, NOT a landing page: no hero sections, ribbons, marquees,
big gradient blobs, decorative cards, stock photos, avatars or illustrations.
Avoid generic SaaS dashboard patterns (no vanity charts, no KPI cards that aren't in the data).

Hard rules:
- Use exactly the data, labels and actions visible in the attached current screenshot.
  Do not invent features, metrics, charts, filters, notifications or settings.
- Desktop 1440px wide. Auto layout. Name frames "<Role> / <Screen> — v2".
- Feedback: inline messages or a toast. Destructive actions: confirmation dialog.
  Money, offers and disputes: confirmation dialog that repeats amount (Berry + ₹),
  counterparty and terms.
- Money format: custom Berry mark (small vector berry glyph, NOT an emoji) + amount in
  IBM Plex Mono with tabular numbers, then "(₹X)" in muted text. Never wrap an amount.
```

---

## Stage 1: Shared design system

Attach: landing `screen.png`, plus `002-public-design-system.png` and `031-founder-overview.png`.

```
[shared brief]

Create the CoFoundry AI application design system on one board, as reusable components
with variants. Sections:

1. Colour tokens (names above), with the status colour + label pairing shown.
2. Type scale: page title (serif 40), section title (serif 28), body 16/14 (sans),
   label (mono 12 uppercase, tracking 0.08em), numbers (mono, tabular).
3. Spacing (4/8/12/16/24/32/48) and radii (4, 8).
4. Berry mark: a simple custom vector berry glyph in coral, sizes 12/16/20, and the Money
   component: "<berry> 25,000 Berry (₹25,000)" in large, default and inline sizes.
5. Buttons: primary (coral), secondary (outlined), ghost, danger; sizes S/M/L; states default,
   hover, focus ring, disabled, loading. Sentence-case Schibsted labels, not mono caps.
6. Form fields: text input, textarea, select, checkbox, radio, switch, segmented choice,
   chip group; with label, hint, required marker, error message, disabled.
7. Status badge for these real statuses: Draft, Open, Closed, Invited, Submitted,
   Report ready, Waiting for the contributor, Agreed – waiting for Berry, In progress,
   Delivered, Paid, In dispute, Open – waiting for a moderator, In review, Resolved.
8. Lifecycle stepper (horizontal) showing an offer: Offered → Agreed → Berry held →
   Delivered → Paid, with a branch state "In dispute"; current, done and upcoming styles.
9. Panels: default, sunk, cream highlight, notice (violet left rule, for "AI-assisted /
   experimental / not a hiring decision" and "No unpaid work" notices), alert (danger, caution).
10. Page header: back link, serif title, status badge, mono meta line, right-aligned actions.
11. Stat tile (label, Money or number, one-line caption) — no sparkline.
12. Data table: header row in mono labels, mono numeric column right-aligned, truncated id
    with copy button, timestamp column, long-text cell that clamps to 2 lines.
13. Tabs (with counts), empty state (serif one-liner + one action), loading, error with retry.
14. Toast (success, error), confirmation dialog (destructive), financial confirmation dialog
    (amount, counterparty, terms summary, "I understand Berry will be held" checkbox, confirm).
15. App shell: left sidebar with logo, role label, grouped navigation —
    Work / Money / Account — icons, active state, count badge (e.g. Offers 1);
    top bar with page context, "Demo account" notice (compact, caution colour, text label),
    user name + email, sign out. Content column max 1120px.
```

---

## Stage 2: Priority screens (in this order)

### 1. App shell + Founder overview

Attach: `031-founder-overview.png`, `017-founder-new-overview.png`.

```
[shared brief]
Design "Founder / Overview — v2" in the approved app shell (founder sidebar:
Work: Overview, Profile, Briefs, Candidates, Interviews, Requests, Matches;
Money: Offers (badge 1), Wallet, Plan; Account: Safety & account).
Content uses only what the current page shows: profile status (Complete / Not started)
with Edit/Create profile; briefs counts (open, draft, closed) with Manage/Create brief;
offers counters (Your turn to respond, Agreed – waiting for your Berry, Work to review)
with Open offers. Turn these into a "what needs you next" layout: items that need action
first, then status. Remove the "Areas in this workspace" grid (it duplicates the sidebar).
Also design the brand-new founder state (profile not started, no briefs) as a guided
first-steps view using the same data.
```

### 2. Founder candidates results

Attach: `037-founder-candidates-results.png`, `038-founder-candidates-invite-confirm.png`, `039-founder-candidates-invite-sent.png`.

```
[shared brief]
Design "Founder / Candidates — v2". Keep: brief selector, free-interview-requests counter
with Your plan link, match-v3.0 run meta (generated time, valid for 15 min, Run a new search),
counts (Recommended, Provisional, Near matches) and the note about candidates that did not
meet hard requirements. Candidate card: rank, name, Demo account tag, headline, availability,
skills, total score /100, and the four factors (Skill coverage 40%, Availability 25%,
Interests 15%, Project relevance 20%) as a score breakdown like the landing score card,
plus the reason lines and the Invite to interview action.
States: results; invite confirmation (inline, non-destructive); invitation sent.
```

### 3. Founder interview report

Attach: `042-founder-interview-report.png`, `044-founder-interview-report-reviewed.png`, `049-founder-interview-report-collab.png`.

```
[shared brief]
Design "Founder / Interview report — v2" as a long-read document layout with a sticky
in-page section nav. Keep every block that exists today: header (candidate · brief, Submitted,
Report ready, invited time), Invite to collaborate (message field, Send collaboration request),
the "Supports human review — not a hiring decision" notice, summary and rubric version,
per-question answers and grades, coding result, trust sections, and the founder's private
human review form. Use the violet notice style for the AI-assisted notices.
States: evaluated (review not started); review saved (revision 1).
```

### 4. Offer detail (founder + candidate)

Attach: `061-founder-offer-fund.png`, `062-founder-offer-fund-insufficient.png`, `064-founder-offer-review-work.png`,
`105-candidate-offer-detail.png`.

```
[shared brief]
Design "Founder / Offer — v2". Header: title, status, offered to / started. Lifecycle stepper
(Offered → Agreed → Berry held → Delivered → Paid; dispute branch). Keep: "No unpaid work"
notice, Terms (agreed amount in Money format, due date, description, deliverables, terms
fingerprint), and the action panel for the current state.
States:
(a) Agreed – waiting for Berry: "Hold the Berry to start the work" with the financial
    confirmation dialog (amount, contributor, terms) and the "Not enough Berry" variant with
    an Add Berry link;
(b) Delivered: Accept & pay (financial confirmation) or Open a dispute (confirmation with
    reason field).
Also show the candidate view of a new offer: Accept (financial confirmation), Counter, Decline
(destructive confirmation).
```

### 5. Wallet

Attach: `070-founder-wallet-history.png`, `046-founder-wallet-checkout.png`, `048-founder-receipt.png`.

```
[shared brief]
Design "Founder / Wallet — v2". Keep the four balances (Funds, Earnings, Held in agreements,
Incoming) with their captions, Add Berry (quick amounts 500/1,000/2,500/5,000, amount field,
range 100–2,00,000), the mock checkout panel labelled "Test payment (no money moves)",
and Payments and receipts history (top-ups, holds, payments, Receipt links, Request refund).
Use Money format everywhere; amounts never wrap. History as a data table.
States: with history; checkout open.
```

### 6. Interview room (candidate)

Attach: `087-candidate-room-question.png`, `088-candidate-room-listening.png`, `092-candidate-room-coding.png`.

```
[shared brief]
Design "Candidate / Interview room — v2" as a focused full-screen "room": minimal chrome
(no workspace sidebar), timer and connection status always visible. Keep: question counter
(Question 1 of up to 10, answered count), the interviewer voice orb, question text with
Repeat question, Your answer (Start answering / Submit answer / Skip question / Type instead,
up to 3 minutes per answer), camera self-view with Turn camera off and "never recorded"
note, live transcript.
Coding state: task title, Complete a function, description, tests table, language select,
code editor, run/submit, timer.
States: question; recording; coding. Finish/submit confirmations as dialogs.
```

### 7. Sign in

Attach: `004-auth-sign-in.png`, `005-auth-sign-in-error.png`, `016-auth-two-step-challenge.png`.

```
[shared brief]
Design "Auth / Sign in — v2", a split layout: the left editorial panel keeps its copy
("The missing piece is a person. Meet them on clear terms." + the three principle lines);
the right side has the form: Email, Password, Show password, Forgot your password?, Sign in,
Create an account link, the demo-accounts note, the new-device email note and Cookies we use.
Keep the session-length footnote.
States: empty; wrong-password error; two-step code step (Authenticator code, Use a recovery
code instead, Verify and sign in, Start again).
```

### 8. Admin audit log

Attach: `127-admin-audit.png`.

```
[shared brief]
Design "Admin / Audit log — v2" in the admin shell (Work: Overview, Users, Audit log,
Disputes; Money: Payments; Account: Account security). Keep: Action prefix filter,
Show (50) select, Apply. Table columns: Time, Action, Actor, Target, Details — ids
truncated with copy, action in mono, details as readable key=value chips clamped to 2 lines
with expand. Newest first. No charts.
```
