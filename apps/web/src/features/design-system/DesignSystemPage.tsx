import { useState } from 'react';
import type { ReactNode } from 'react';
import { Copy } from 'lucide-react';
import { formatBerry, formatRupees } from '@cofoundry/shared';
import { BerryAmount, BerryMark } from '../../components/brand/Berry';
import { ApiError } from '../../lib/api/client';
import { cn } from '../../lib/cn';
import {
  Alert,
  Badge,
  Button,
  Card,
  CardHeader,
  CheckboxField,
  ChipGroup,
  EmptyState,
  ErrorState,
  LoadingState,
  PageHeader,
  SegmentedChoice,
  SelectField,
  Switch,
  Tabs,
  TextAreaField,
  TextField,
  type BadgeTone,
} from '../../components/ui';

/*
 * A living reference for Design System v1 (design/redesign/design-system). Everything below is
 * rendered from the application's own tokens and components, so it shows what the screens use.
 */

/** Token swatches by role. Class names are written out in full so Tailwind generates them. */
const COLOUR_GROUPS: ReadonlyArray<{
  title: string;
  note: string;
  swatches: ReadonlyArray<{ name: string; className: string }>;
}> = [
  {
    title: 'Surfaces and lines',
    note: 'Canvas is the floor. Panels sit on surface; inputs, wells and table heads are sunk.',
    swatches: [
      { name: 'canvas', className: 'bg-canvas' },
      { name: 'surface', className: 'bg-surface' },
      { name: 'surface-sunk', className: 'bg-surface-sunk' },
      { name: 'surface-raised', className: 'bg-surface-raised' },
      { name: 'line', className: 'bg-line' },
      { name: 'line-strong', className: 'bg-line-strong' },
    ],
  },
  {
    title: 'Ink',
    note: 'Reading text, secondary explanations and tertiary metadata.',
    swatches: [
      { name: 'ink', className: 'bg-ink' },
      { name: 'ink-muted', className: 'bg-ink-muted' },
      { name: 'ink-faint', className: 'bg-ink-faint' },
    ],
  },
  {
    title: 'Accents',
    note: 'Coral marks the one primary action and active states. Violet marks what both sides see. Cream is only for money confirmations.',
    swatches: [
      { name: 'brand', className: 'bg-brand' },
      { name: 'brand-strong', className: 'bg-brand-strong' },
      { name: 'brand-soft', className: 'bg-brand-soft' },
      { name: 'violet', className: 'bg-violet' },
      { name: 'violet-soft', className: 'bg-violet-soft' },
      { name: 'cream', className: 'bg-cream' },
    ],
  },
  {
    title: 'Status',
    note: 'Always next to words, through Badge and Alert. Never the only signal.',
    swatches: [
      { name: 'success', className: 'bg-success' },
      { name: 'success-soft', className: 'bg-success-soft' },
      { name: 'caution', className: 'bg-caution' },
      { name: 'caution-soft', className: 'bg-caution-soft' },
      { name: 'danger', className: 'bg-danger' },
      { name: 'danger-soft', className: 'bg-danger-soft' },
      { name: 'info', className: 'bg-info' },
      { name: 'info-soft', className: 'bg-info-soft' },
    ],
  },
];

const TYPE_SCALE: ReadonlyArray<{ name: string; spec: string; sample: ReactNode }> = [
  {
    name: 'Page title',
    spec: 'Instrument Serif, 40 px (32 px on phones). One per page: the h1 in PageHeader.',
    sample: <p className="font-serif text-title-sm text-ink sm:text-title">Founder workspace</p>,
  },
  {
    name: 'Section heading',
    spec: 'Sans 18 px semibold (h2).',
    sample: <p className="text-lg font-semibold text-ink">Your briefs</p>,
  },
  {
    name: 'Sub-heading',
    spec: 'Sans 16 px semibold (h3).',
    sample: <p className="text-base font-semibold text-ink">Your recovery codes</p>,
  },
  {
    name: 'Body',
    spec: 'Sans 16 px.',
    sample: <p className="text-base text-ink">Every match score shows the factors behind it.</p>,
  },
  {
    name: 'Body compact',
    spec: 'Sans 14 px, the smallest size for running text.',
    sample: (
      <p className="text-sm text-ink-muted">
        Candidates see your bio and company link next to your briefs.
      </p>
    ),
  },
  {
    name: 'Small label',
    spec: 'Sans 13 px medium, sentence case (label-mono). Field labels and captions.',
    sample: <p className="label-mono text-ink">Display name</p>,
  },
  {
    name: 'Status tag',
    spec: 'Sans 12 px medium, sentence case (label-tag). Badges and the role tag.',
    sample: <p className="label-tag text-ink-muted">In review</p>,
  },
  {
    name: 'Numbers',
    spec: 'Mono with tabular figures, for amounts, scores, ids and timestamps.',
    sample: (
      <p className="tabular font-mono text-base text-ink">25,000 · 73.39 · BRF-0142 · 2026-11-28</p>
    ),
  },
];

const BUTTON_VARIANTS = [
  { variant: 'primary', label: 'Publish brief', use: 'The one main action of a view.' },
  { variant: 'secondary', label: 'Save draft', use: 'Every other action.' },
  { variant: 'ghost', label: 'Cancel', use: 'Cancel and low-emphasis actions.' },
  { variant: 'danger', label: 'Close brief', use: 'Destructive actions, after a confirmation.' },
] as const;

const BADGE_TONES: ReadonlyArray<{ tone: BadgeTone; use: string; examples: string[] }> = [
  { tone: 'neutral', use: 'Draft, closed or neutral facts.', examples: ['Draft', 'Closed'] },
  { tone: 'info', use: 'In review, or informational.', examples: ['In review', 'Experimental'] },
  {
    tone: 'caution',
    use: 'Waiting, or someone needs to act.',
    examples: ['Waiting for you', 'Provisional'],
  },
  { tone: 'success', use: 'Done or positive.', examples: ['Paid', 'Report ready'] },
  { tone: 'danger', use: 'Failed, rejected or disputed.', examples: ['In dispute', 'Declined'] },
  {
    tone: 'violet',
    use: 'Shared: what both sides see, where the copy says so.',
    examples: ['Shared report'],
  },
  { tone: 'brand', use: 'Rare. The one item that needs attention now.', examples: ['New'] },
];

const SKILLS = [
  { value: 'node', label: 'Node.js' },
  { value: 'mongodb', label: 'MongoDB' },
  { value: 'postgres', label: 'PostgreSQL' },
  { value: 'redis', label: 'Redis' },
] as const;

const LEVELS = [
  { value: 1, label: 'Learning' },
  { value: 2, label: 'Basic' },
  { value: 3, label: 'Working' },
  { value: 4, label: 'Strong' },
  { value: 5, label: 'Expert' },
] as const;

const PAYOUTS: ReadonlyArray<{
  brief: string;
  person: string;
  date: string;
  amount: number;
  status: { tone: BadgeTone; label: string };
}> = [
  {
    brief: 'Payments API hardening',
    person: 'Asha',
    date: '2026-11-28',
    amount: 25000,
    status: { tone: 'success', label: 'Paid' },
  },
  {
    brief: 'Search indexing worker',
    person: 'Vikram',
    date: '2026-11-21',
    amount: 12500,
    status: { tone: 'caution', label: 'Waiting for Berry' },
  },
  {
    brief: 'Webhook retries',
    person: 'Meera',
    date: '2026-11-14',
    amount: 4000,
    status: { tone: 'danger', label: 'In dispute' },
  },
];

/** One numbered reference section: heading on the left, specimens on the right (wide screens). */
function Section({
  id,
  index,
  title,
  description,
  children,
}: {
  id: string;
  index: string;
  title: string;
  description: string;
  children: ReactNode;
}) {
  return (
    <section
      aria-labelledby={id}
      className="grid gap-6 border-t border-line py-10 first:border-t-0 first:pt-2 lg:grid-cols-[14rem_minmax(0,1fr)] lg:gap-12"
    >
      <div className="lg:sticky lg:top-8 lg:self-start">
        <span aria-hidden="true" className="tabular font-mono text-xs text-ink-faint">
          {index}
        </span>
        <h2 id={id} className="mt-1 text-lg font-semibold text-ink">
          {title}
        </h2>
        <p className="mt-1 text-sm text-ink-muted">{description}</p>
      </div>
      <div className="min-w-0">{children}</div>
    </section>
  );
}

/** A specimen row: what it is and when to use it, then the rendered component. */
function SpecRow({
  name,
  use,
  children,
}: {
  name: ReactNode;
  use: ReactNode;
  children: ReactNode;
}) {
  return (
    <div className="grid gap-3 py-4 first:pt-0 last:pb-0 sm:grid-cols-[11rem_minmax(0,1fr)] sm:items-center sm:gap-6">
      <div>
        <p className="text-sm font-medium text-ink">{name}</p>
        <p className="text-sm text-ink-muted">{use}</p>
      </div>
      <div className="min-w-0">{children}</div>
    </div>
  );
}

export function DesignSystemPage() {
  const [discoverable, setDiscoverable] = useState(false);
  const [tab, setTab] = useState('invitations');
  const [headline, setHeadline] = useState('Backend developer, Node and MongoDB');
  const [skills, setSkills] = useState<string[]>(['node']);
  const [level, setLevel] = useState(3);
  const [retrying, setRetrying] = useState(false);

  const retry = () => {
    setRetrying(true);
    window.setTimeout(() => setRetrying(false), 1200);
  };

  return (
    <div className="mx-auto max-w-6xl px-4 py-10 sm:px-6 sm:py-12">
      <PageHeader
        title="Design system"
        description="Tokens and components shared by every screen, rendered from the real components. Dark only; every status colour is paired with words."
        meta={
          <>
            <span>Design System v1</span>
            <span>styles/index.css</span>
            <span>components/ui</span>
          </>
        }
      />

      <div>
        <Section
          id="ds-colour"
          index="01"
          title="Colour tokens"
          description="Semantic names, used as Tailwind classes. No hex values in screens."
        >
          <div className="flex flex-col gap-8">
            {COLOUR_GROUPS.map((group) => (
              <div key={group.title}>
                <h3 className="text-base font-semibold text-ink">{group.title}</h3>
                <p className="mt-1 max-w-[68ch] text-sm text-ink-muted">{group.note}</p>
                <ul className="mt-4 grid grid-cols-2 gap-x-4 gap-y-5 sm:grid-cols-3 lg:grid-cols-4">
                  {group.swatches.map((swatch) => (
                    <li key={swatch.name} className="min-w-0">
                      <span
                        aria-hidden="true"
                        className={cn('block h-12 rounded-sm border border-line', swatch.className)}
                      />
                      <span className="mt-2 block text-sm text-ink">{swatch.name}</span>
                      <code className="block truncate font-mono text-xs text-ink-faint">
                        {swatch.className}
                      </code>
                    </li>
                  ))}
                </ul>
              </div>
            ))}
          </div>
        </Section>

        <Section
          id="ds-type"
          index="02"
          title="Type"
          description="Instrument Serif for the page title only, Schibsted Grotesk for everything else, IBM Plex Mono for numbers."
        >
          <div className="divide-y divide-line">
            {TYPE_SCALE.map((row) => (
              <div
                key={row.name}
                className="grid gap-2 py-4 first:pt-0 last:pb-0 sm:grid-cols-[13rem_minmax(0,1fr)] sm:items-baseline sm:gap-6"
              >
                <div>
                  <p className="text-sm font-medium text-ink">{row.name}</p>
                  <p className="text-sm text-ink-muted">{row.spec}</p>
                </div>
                <div className="min-w-0">{row.sample}</div>
              </div>
            ))}
          </div>
        </Section>

        <Section
          id="ds-berry"
          index="03"
          title="Berry"
          description="The vector Berry mark replaces the emoji. 1 Berry = ₹1."
        >
          <div className="divide-y divide-line">
            <SpecRow name="BerryMark" use="Inline, default and display sizes.">
              <div className="flex flex-wrap items-center gap-6 text-sm text-ink-muted">
                <span className="inline-flex items-center gap-2">
                  <BerryMark size="inline" /> 12 px
                </span>
                <span className="inline-flex items-center gap-2">
                  <BerryMark /> 16 px
                </span>
                <span className="inline-flex items-center gap-2">
                  <BerryMark size="display" /> 20 px
                </span>
              </div>
            </SpecRow>
            <SpecRow name="Figure" use="Balances and totals, with the rupee equivalent.">
              <span className="text-xl">
                <BerryAmount amount={25000} rupees size="display" />
              </span>
            </SpecRow>
            <SpecRow name="Summary row" use="Amounts in lists and label/value rows.">
              <BerryAmount amount={1250} />
            </SpecRow>
            <SpecRow name="In a sentence" use="Plain text from formatBerry().">
              <p className="text-sm text-ink-muted">
                {`Hold ${formatBerry(500)} (${formatRupees(500)}) before the sprint starts.`}
              </p>
            </SpecRow>
          </div>
        </Section>

        <Section
          id="ds-buttons"
          index="04"
          title="Buttons"
          description="Sentence-case labels, 4 px corners. One primary action per view; loading disables and announces busy."
        >
          <div className="divide-y divide-line">
            {BUTTON_VARIANTS.map((b) => (
              <SpecRow
                key={b.variant}
                name={<code className="font-mono text-xs text-ink-muted">{b.variant}</code>}
                use={b.use}
              >
                <div className="flex flex-wrap items-center gap-3">
                  <Button variant={b.variant} size="sm">
                    {b.label}
                  </Button>
                  <Button variant={b.variant}>{b.label}</Button>
                  <Button variant={b.variant} size="lg">
                    {b.label}
                  </Button>
                </div>
              </SpecRow>
            ))}
            <SpecRow name="States" use="Loading, disabled and with an icon.">
              <div className="flex flex-wrap items-center gap-3">
                <Button loading>Saving</Button>
                <Button variant="secondary" disabled>
                  Not allowed
                </Button>
                <Button variant="secondary" icon={<Copy className="size-4" aria-hidden="true" />}>
                  Copy key
                </Button>
              </div>
            </SpecRow>
          </div>
        </Section>

        <Section
          id="ds-badges"
          index="05"
          title="Badges"
          description="Status labels. The words carry the meaning; the tone reinforces it."
        >
          <div className="divide-y divide-line">
            {BADGE_TONES.map((row) => (
              <SpecRow
                key={row.tone}
                name={<code className="font-mono text-xs text-ink-muted">{row.tone}</code>}
                use={row.use}
              >
                <div className="flex flex-wrap items-center gap-2">
                  {row.examples.map((label) => (
                    <Badge key={label} tone={row.tone}>
                      {label}
                    </Badge>
                  ))}
                </div>
              </SpecRow>
            ))}
          </div>
        </Section>

        <Section
          id="ds-fields"
          index="06"
          title="Fields"
          description="Visible labels, linked hints and errors, explicit required markers. A form is one grouped unit, so it may sit in a card."
        >
          <Card>
            <CardHeader
              headingLevel={3}
              title="Brief details"
              description="An example form built from the field components."
            />
            <div className="grid gap-6 md:grid-cols-2">
              <TextField
                label="Headline"
                hint="Shown on your public profile."
                value={headline}
                maxLength={160}
                counter={`${headline.length}/160`}
                onChange={(e) => setHeadline(e.target.value)}
              />
              <TextField
                label="Weekly hours"
                type="number"
                inputMode="numeric"
                required
                defaultValue="0"
                error="Enter whole hours from 1 to 40."
              />
              <SelectField label="Industry" defaultValue="fintech">
                <option value="fintech">Fintech</option>
                <option value="education">Education</option>
                <option value="developer-tools">Developer tools</option>
              </SelectField>
              <TextAreaField label="Project description" hint="50 to 1,500 characters." />
              <fieldset className="flex flex-col gap-5 md:col-span-2">
                <legend className="mb-3 text-base font-semibold text-ink">Skills</legend>
                <ChipGroup
                  legend="Main skills"
                  name="ds-skills"
                  options={SKILLS}
                  value={skills}
                  onChange={setSkills}
                  max={3}
                  hint="Pick up to three."
                />
                <div className="w-fit">
                  <SegmentedChoice
                    legend="Node.js level"
                    name="ds-level"
                    options={LEVELS}
                    value={level}
                    onChange={setLevel}
                  />
                </div>
              </fieldset>
              <div className="md:col-span-2">
                <CheckboxField
                  label="I understand this acknowledgement is not a signed NDA"
                  hint="Don’t disclose secrets. Arrange any legal agreement separately."
                />
              </div>
              <div className="border-t border-line pt-5 md:col-span-2">
                <Switch
                  checked={discoverable}
                  onChange={setDiscoverable}
                  label="Discoverable by founders"
                  description="Turning this off hides you from new searches. Existing invitations stay."
                />
              </div>
            </div>
          </Card>
        </Section>

        <Section
          id="ds-alerts"
          index="07"
          title="Alerts"
          description="A flat panel with a coloured left rule. Static notices are not live regions; errors after an action are."
        >
          <div className="flex flex-col gap-3">
            <Alert title="Data export and account deletion">
              Self-service export and deletion are not available in this version yet.
            </Alert>
            <Alert tone="success" title="Draft saved" />
            <Alert
              tone="caution"
              title="Your recommendations are out of date"
              action={
                <Button variant="secondary" size="sm">
                  Refresh the search
                </Button>
              }
            >
              A candidate changed their profile. Refresh the search to invite them.
            </Alert>
            <Alert tone="danger" title="Assessment couldn’t be evaluated">
              Source answers are still available. You can retry once.
            </Alert>
            <Alert tone="violet" title="Not a hiring decision">
              Both people see the same report. It supports a conversation; it doesn’t decide for
              either of you.
            </Alert>
          </div>
        </Section>

        <Section
          id="ds-tabs"
          index="08"
          title="Tabs"
          description="The active tab has a coral rule. Arrow keys move between tabs."
        >
          <Tabs
            label="Inbox"
            value={tab}
            onChange={setTab}
            items={[
              {
                id: 'invitations',
                label: 'Interview invitations',
                count: 0,
                content: (
                  <EmptyState title="No invitations yet">
                    Founders’ invitations appear here.
                  </EmptyState>
                ),
              },
              {
                id: 'requests',
                label: 'Collaboration requests',
                count: 0,
                content: (
                  <EmptyState title="No requests yet">
                    Requests appear after an evaluated interview.
                  </EmptyState>
                ),
              },
            ]}
          />
        </Section>

        <Section
          id="ds-panels"
          index="09"
          title="Panels and lists"
          description="Prefer spacing and hairlines. A card is for one grouped unit, never inside another card."
        >
          <div className="flex flex-col gap-8">
            <div>
              <h3 className="text-base font-semibold text-ink">Label and value rows</h3>
              <p className="mt-1 text-sm text-ink-muted">
                Hairline rows; coral only on the figure that needs attention.
              </p>
              <dl className="mt-3 divide-y divide-line border-y border-line">
                {[
                  { label: 'Your turn to respond', n: 2 },
                  { label: 'Agreed, waiting for your Berry', n: 0 },
                  { label: 'Work to review', n: 0 },
                ].map(({ label, n }) => (
                  <div key={label} className="flex items-baseline justify-between gap-4 py-3.5">
                    <dt className={cn('text-[0.9375rem]', n > 0 ? 'text-ink' : 'text-ink-muted')}>
                      {label}
                    </dt>
                    <dd
                      className={cn(
                        'tabular font-mono text-lg font-medium',
                        n > 0 ? 'text-brand' : 'text-ink-faint',
                      )}
                    >
                      {n}
                    </dd>
                  </div>
                ))}
              </dl>
            </div>

            <div className="grid gap-4 md:grid-cols-2">
              <Card>
                <CardHeader
                  headingLevel={3}
                  title="Card"
                  description="Surface, hairline border, 8 px corners. One offer, one form or one dialog."
                />
                <p className="text-sm text-ink-muted">No shadow: depth comes from the surface.</p>
              </Card>
              <div className="rounded-lg border border-line bg-surface-sunk p-5 sm:p-6">
                <p className="font-semibold text-ink">Sunk well</p>
                <p className="mt-1 text-sm text-ink-muted">For codes, factor tables and keys.</p>
                <p className="tabular mt-3 font-mono text-sm text-ink">abcde-23456 · fghjk-78923</p>
              </div>
              <div className="rounded-lg bg-cream p-5 text-on-cream sm:p-6">
                <p className="text-sm font-medium">Total to hold</p>
                <p className="tabular mt-1 font-mono text-2xl font-medium">{formatBerry(25000)}</p>
                <p className="mt-1 text-sm">
                  {`${formatRupees(25000)}, held before the sprint starts. Cream is only for money confirmations.`}
                </p>
              </div>
              <div className="rounded-lg border border-line bg-surface-raised p-5 shadow-overlay sm:p-6">
                <p className="font-semibold text-ink">Dialog</p>
                <p className="mt-1 text-sm text-ink-muted">
                  Overlays and dialogs are the only elements with a shadow.
                </p>
                <div className="mt-4 flex flex-wrap justify-end gap-2">
                  <Button variant="secondary" size="sm">
                    Cancel
                  </Button>
                  <Button size="sm">Hold Berry</Button>
                </div>
              </div>
            </div>
          </div>
        </Section>

        <Section
          id="ds-tables"
          index="10"
          title="Tables"
          description="Sunk header, hairline rows, numbers right-aligned in mono. Tables scroll sideways on phones."
        >
          <div className="overflow-x-auto rounded-lg border border-line">
            <table className="w-full min-w-[36rem] text-sm">
              <caption className="sr-only">Example payments</caption>
              <thead className="bg-surface-sunk">
                <tr>
                  <th scope="col" className="px-4 py-2.5 text-left">
                    Brief
                  </th>
                  <th scope="col" className="px-4 py-2.5 text-left">
                    Contributor
                  </th>
                  <th scope="col" className="px-4 py-2.5 text-left">
                    Date
                  </th>
                  <th scope="col" className="px-4 py-2.5 text-left">
                    Status
                  </th>
                  <th scope="col" className="px-4 py-2.5 text-right">
                    Amount
                  </th>
                </tr>
              </thead>
              <tbody>
                {PAYOUTS.map((row) => (
                  <tr key={row.brief} className="border-t border-line">
                    <td className="px-4 py-3 font-medium text-ink">{row.brief}</td>
                    <td className="px-4 py-3 text-ink-muted">{row.person}</td>
                    <td className="tabular px-4 py-3 font-mono text-xs text-ink-muted">
                      {row.date}
                    </td>
                    <td className="px-4 py-3">
                      <Badge tone={row.status.tone}>{row.status.label}</Badge>
                    </td>
                    <td className="px-4 py-3 text-right">
                      <BerryAmount amount={row.amount} size="inline" />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Section>

        <Section
          id="ds-page-header"
          index="11"
          title="Page header"
          description="Back link, the serif title with a status, one line of description, a mono meta row and the actions. This page’s own header is one too."
        >
          <p className="mb-3 text-sm text-ink-muted">Example, not interactive:</p>
          {/* Hidden from assistive technology so the page keeps a single h1. */}
          <div
            inert
            aria-hidden="true"
            className="rounded-lg border border-line bg-surface-sunk p-5 sm:p-6"
          >
            <PageHeader
              back={{ to: '/design-system', label: 'Back to briefs' }}
              title="Payments API hardening"
              status={<Badge tone="caution">Waiting for you</Badge>}
              description="A bounded trial sprint: 10 hours within 14 days."
              meta={
                <>
                  <span>BRF-0142</span>
                  <span>Updated 2026-11-28</span>
                  <span>{formatBerry(25000)}</span>
                </>
              }
              actions={
                <>
                  <Button variant="secondary">Read the report</Button>
                  <Button>Hold Berry</Button>
                </>
              }
            />
            <p className="text-sm text-ink-muted">The page content starts here.</p>
          </div>
        </Section>

        <Section
          id="ds-states"
          index="12"
          title="Screen states"
          description="Every screen renders loading, empty, error, forbidden and not-found."
        >
          <div className="grid gap-4 md:grid-cols-2">
            <div className="rounded-lg border border-line px-6">
              <LoadingState label="Loading candidates" />
            </div>
            <EmptyState title="No briefs yet">
              Create a draft brief to start finding candidates.
            </EmptyState>
            <ErrorState
              error={
                new ApiError({
                  status: 0,
                  code: 'NETWORK_ERROR',
                  message: 'Could not reach the server. Check your connection and try again.',
                })
              }
              onRetry={retry}
              retrying={retrying}
            />
            <ErrorState
              error={new ApiError({ status: 404, code: 'NOT_FOUND', message: 'Not found' })}
            />
          </div>
        </Section>
      </div>
    </div>
  );
}
