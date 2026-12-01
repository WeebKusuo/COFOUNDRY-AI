/**
 * Static content for the landing page, copied verbatim from the approved template
 * (design/redesign/landing). Illustrative demo data only: nothing here comes from the API.
 * Copy is refined in a later phase; change the words here, not in the components.
 */

export type Accent = 'brand' | 'violet' | 'ink' | 'muted';

export const NAV_LINKS = [
  { label: 'How it works', href: '#how-it-works' },
  { label: 'Evidence', href: '#evidence' },
  { label: 'Workspace', href: '#workspace' },
  { label: 'Match Audit', href: '#definition' },
  { label: 'FAQ', href: '#faq' },
] as const;

/** The four match factors of the reference example: value × weight = points. */
export interface Factor {
  name: string;
  value: string;
  weight: string;
  points: string;
  accent: Accent;
  /** Hero card caption. */
  caption: string;
  /** Weight as a percentage, for the bars and the workspace rows. */
  percent: number;
}

export const FACTORS: Factor[] = [
  {
    name: 'Skill Gap Fit',
    value: '71.43',
    weight: '0.40',
    points: '28.57',
    accent: 'brand',
    caption: 'Intake brief requirement alignment',
    percent: 40,
  },
  {
    name: 'Availability',
    value: '100.00',
    weight: '0.25',
    points: '25.00',
    accent: 'violet',
    caption: 'Weekly commitment & sprint readiness',
    percent: 25,
  },
  {
    name: 'Shared Interests',
    value: '75.00',
    weight: '0.15',
    points: '11.25',
    accent: 'ink',
    caption: 'Domain focus & technical alignment',
    percent: 15,
  },
  {
    name: 'Project Relevance',
    value: '42.86',
    weight: '0.20',
    points: '8.57',
    accent: 'ink',
    caption: 'Relevant architecture & codebase experience',
    percent: 20,
  },
];

export const MATCH_SCORE = '73.39';

export const METRICS = [
  {
    value: '15',
    unit: 'min',
    accent: 'brand',
    title: 'Intake brief — 4 structured questions',
    body: 'Defined technical trade-offs, scope, and availability.',
  },
  {
    value: '4',
    unit: 'factors',
    accent: 'violet',
    title: 'Transparent weights summing to 1.00',
    body: 'Skill gap fit, availability, shared interests, project relevance.',
  },
  {
    value: '10',
    unit: 'hours',
    accent: 'muted',
    title: 'Maximum trial sprint within 14 calendar days',
    body: 'Both parties approve scope and paid terms before starting.',
  },
] as const;

export const WORKSPACE_NAV = [
  { label: '1. Project Brief' },
  { label: '2. Candidates', badge: '4 active', active: true },
  { label: '3. Shared Interviews' },
  { label: '4. Trial Sprint Milestones' },
];

export const WORKSPACE_STATS = [
  { label: 'Match Score', value: MATCH_SCORE, accent: 'brand' },
  { label: 'Availability', value: '100.00', accent: 'ink' },
  { label: 'Trial Window', value: '14 Days', accent: 'ink' },
] as const;

export const FOUNDER_PROFILE = {
  initials: 'FP',
  tag: 'Founder Brief [ ILLUSTRATIVE EXAMPLE ]',
  title: 'Founder Profile',
  accent: 'brand',
  rows: [
    ['Needs:', 'Backend contributor'],
    ['Stack:', 'Distributed telemetry & backend services'],
    ['Scope:', 'Up to 10 hours sprint'],
  ],
} as const;

export const CANDIDATE_PROFILE = {
  initials: 'CP',
  tag: 'Candidate Dossier [ ILLUSTRATIVE EXAMPLE ]',
  title: 'Candidate Profile',
  accent: 'violet',
  rows: [
    ['Availability:', 'Ready for 10h trial sprint'],
    ['Skill Focus:', 'Focus: Distributed telemetry & backend services'],
    ['Shared Interests:', 'Technical co-founder alignment'],
  ],
} as const;

export const SPRINT_CHECKS = [
  'Agreed narrow scope (1 focused feature module)',
  'Both approve milestone terms and pay beforehand',
  'Evaluate real collaboration in a 10-hour cap',
];

export const RIBBON_TOP = [
  'Every factor shown',
  'Transparent formula',
  'Shared interview transcript',
  'Every factor shown',
  'Transparent formula',
  'Shared interview transcript',
  'Every factor shown',
  'Transparent formula',
  'Shared interview transcript',
  'Every factor shown',
];

export const RIBBON_BOTTOM = [
  'Up to 10-hour trial sprint',
  'Agreed scope in writing',
  'Paid trial work',
  'Both sides decide',
  'Mutually agreed terms',
  'Up to 10-hour trial sprint',
  'Agreed scope in writing',
  'Paid trial work',
  'Both sides decide',
];

export const JOURNEY = [
  {
    who: 'Founder',
    title: 'Publish brief',
    body: 'Answer 4 structured questions: skills, availability, scope, and trial sprint pay terms.',
  },
  {
    who: 'Founder',
    title: 'Discover candidates',
    body: 'Scores come from all four factors, not resume buzzwords. Profiles and match reasons shown transparently.',
  },
  {
    who: 'Candidate',
    title: 'Interview',
    body: '15-minute format: four fixed backend questions and one coding exercise. Both parties receive the identical unedited transcript.',
  },
  {
    who: 'Both',
    title: 'Mutual fit decision',
    body: 'Both sides see the score and factors. The trial sprint can only happen if candidate accepts and founder invites.',
  },
  {
    who: 'Both',
    title: 'Run a trial sprint',
    body: 'Up to 10 working hours of agreed scope within 14 calendar days. Terms agreed in writing before starting.',
  },
];

export const SCORE_IS = [
  'A weighted sum of four factors you can inspect directly.',
  'A transparent way to rank candidate alignment to the intake brief.',
  'The exact same formula and transcript visible to both parties.',
];

export const SCORE_IS_NOT = [
  'A guarantee that a collaboration will succeed.',
  'An automated hiring verdict or AI endorsement.',
  'A probability score or replacement for human judgment.',
];

export const PERSPECTIVES = [
  {
    tag: '[ ILLUSTRATIVE FOUNDER PERSPECTIVE ]',
    accent: 'brand',
    quote:
      '"Clarity on availability and technical alignment before scheduling a single conversation."',
    initials: 'FP',
    name: 'Founder Perspective',
    meta: '15-min intake brief evaluation',
  },
  {
    tag: '[ ILLUSTRATIVE CANDIDATE PERSPECTIVE ]',
    accent: 'violet',
    quote:
      '"Both sides see the exact same four factors, weights, and interview notes without opaque screening."',
    initials: 'CP',
    name: 'Candidate Perspective',
    meta: 'Identical unedited transcript access',
  },
  {
    tag: '[ MUTUAL TRIAL SPRINT PROTOCOL ]',
    accent: 'brand',
    quote:
      '"A 10-hour paid trial sprint lets both founder and engineer evaluate real day-to-day collaboration before making long-term commitments."',
    initials: 'TP',
    name: 'Trial Sprint Protocol',
    meta: 'Max 10 working hours within 14 days',
  },
] as const;

export const FAQ = [
  {
    q: 'How is the match score calculated?',
    a: 'The score is a weighted arithmetic sum of exactly 4 factors: Skill Gap Fit (40%, weight 0.40), Availability (25%, weight 0.25), Shared Interests (15%, weight 0.15), and Project Relevance (20%, weight 0.20). In our reference example: (71.43 × 0.40) + (100.00 × 0.25) + (75.00 × 0.15) + (42.86 × 0.20) = 73.39 / 100. Every single factor is visible, along with its formula and raw scores.',
    open: true,
  },
  {
    q: "What if I'm not sure what kind of person I need?",
    a: 'The 15-minute intake brief walks you through concrete technical trade-offs (e.g., protocol level vs product level, part-time contractor vs full-time equity co-founder) so you define what you actually require before browsing.',
  },
  {
    q: 'What happens in the interview?',
    a: 'The interview lasts a maximum of 15 minutes, consisting of four fixed backend questions and one coding exercise. Both parties receive the identical unedited transcript and interview report.',
  },
  {
    q: 'Is trial work paid?',
    a: 'Yes. Trial work must be paid, with scope and compensation agreed in writing before starting. Trial sprints are capped at up to 10 working hours within 14 calendar days.',
  },
  {
    q: 'How long is a trial sprint?',
    a: 'Up to 10 working hours, completed within 14 calendar days maximum. This keeps both the founder and the technical candidate focused on a tangible deliverable rather than dragging into uncompensated or fuzzy consulting engagements.',
  },
];

/** Footer columns. `href: null` = a page that does not exist yet (rendered as plain text). */
export const FOOTER_COLUMNS: {
  title: string;
  span: string;
  links: { label: string; href: string | null }[];
}[] = [
  {
    title: 'Product',
    span: 'md:col-span-2',
    links: [
      { label: 'How it works', href: '#how-it-works' },
      { label: 'Match factors', href: '#evidence' },
      { label: 'Trial sprint', href: '#workspace' },
      { label: 'Matching formula', href: '#definition' },
    ],
  },
  {
    title: 'Company',
    span: 'md:col-span-2',
    links: [
      { label: 'About', href: null },
      { label: 'Manifesto', href: null },
      { label: 'Security', href: null },
      { label: 'Contact', href: null },
    ],
  },
  {
    title: 'Legal & Agreements',
    span: 'md:col-span-3',
    links: [
      { label: 'Privacy Policy', href: null },
      { label: 'Terms of Service', href: null },
      { label: 'Commercial Agreement Guide', href: null },
      { label: 'Product Overview', href: null },
    ],
  },
];
