# Design System v1: how it is applied in code

`DESIGN_SYSTEM_V1.md`, `code.html` and `screen.png` are the approved Stitch export (visual
specification only). The application implements it with these corrections:

- **No invented product.** Ignore the export's fictional features and copy: "smart contract escrow",
  "Escrow Vault", "Payout History", "Trial Sprints" and "Settings" navigation items, "neural worker
  agents", pull-request/automated-test payouts, "Generating Dossier". Navigation, routes, labels and
  behaviour come from the application (`apps/web/src/features/workspace/nav.ts`).
- **Tokens** live in `apps/web/src/styles/index.css` (`--c-*`, Tailwind `bg-surface`, `text-ink`, ...).
  Accessibility exceptions: `ink-faint` is `#97948b` (spec `#6E6C65` fails 4.5:1) and `line-strong`
  is `#716e66` (3:1 for control borders).
- **Type:** Instrument Serif only for the page title (`h1`, via `PageHeader`); Schibsted Grotesk for
  everything else in sentence case; IBM Plex Mono only for numbers, ids, timestamps, amounts and the
  compact status badge (`.label-tag`). No other uppercase text.
- **Components:** `apps/web/src/components/ui` (Button, Badge, Card, Field, Tabs, Alert, States,
  PageHeader) and `apps/web/src/components/brand/Berry.tsx` (BerryMark, BerryAmount).
- **Reference screen:** `apps/web/src/features/workspace/FounderOverview.tsx`.
- **Dark only**, no theme toggle (REDESIGN_AUDIT.md §0, decision 5).
