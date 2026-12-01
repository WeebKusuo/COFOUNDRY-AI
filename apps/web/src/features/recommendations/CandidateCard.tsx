import { useId, useState } from 'react';
import { AlertTriangle, CheckCircle2, ChevronDown, ChevronUp, HandCoins } from 'lucide-react';
import {
  INDUSTRY_LABELS,
  MISSION_LABELS,
  SKILL_LABELS,
  SKILL_LEVEL_LABELS,
  formatMatchScore,
  type MatchComponents,
  type MatchWeights,
  type InterviewSummary,
  type RecommendationEntryView,
} from '@cofoundry/shared';
import { InviteAction } from '../interviews/InviteAction';
import { newOfferHref } from '../offers/NewOfferPage';
import { Badge, Button, ButtonLink, Card, ExternalLink } from '../../components/ui';
import { cn } from '../../lib/cn';

const FACTORS = [
  { key: 'S', label: 'Skill coverage', hint: 'Weighted coverage of your team’s skill gap' },
  {
    key: 'A',
    label: 'Availability',
    hint: 'Hours and months against your brief; no bonus for extra time',
  },
  { key: 'I', label: 'Interests', hint: 'Overlap with your industries and missions' },
  {
    key: 'P',
    label: 'Project relevance',
    hint: 'Best project’s tags against the skill gap (self-reported)',
  },
] as const;

const pct = (w: number) => `${Math.round(w * 1000) / 10}%`;

/** Factor rows: value text is always present; the bar is decorative (never colour alone). */
export function ScoreBreakdown({
  components,
  weights,
}: {
  components: MatchComponents;
  weights: MatchWeights;
}) {
  return (
    <dl className="divide-y divide-line">
      {FACTORS.map((f) => {
        const value = components[f.key];
        const weight = weights[f.key];
        return (
          <div
            key={f.key}
            className="grid grid-cols-[minmax(0,1fr)_auto] items-baseline gap-x-4 py-2.5 first:pt-0 last:pb-0"
          >
            <dt className="min-w-0 text-sm font-medium text-ink" title={f.hint}>
              {f.label}
              <span className="mt-0.5 block text-xs font-normal text-ink-muted">
                {weight === null ? 'not counted' : `weight ${pct(weight)}`}
              </span>
            </dt>
            <dd
              className={cn(
                'text-right text-sm',
                value === null ? 'text-ink-muted' : 'tabular font-mono font-medium text-ink',
              )}
            >
              {value === null ? 'No projects' : formatMatchScore(value)}
            </dd>
            <div
              className="col-span-2 mt-2 h-1 overflow-hidden rounded-full bg-line"
              aria-hidden="true"
            >
              <div
                className={cn(
                  'h-full rounded-full',
                  value === null ? 'bg-transparent' : 'bg-ink-muted',
                )}
                style={{ width: `${Math.max(0, Math.min(100, value ?? 0))}%` }}
              />
            </div>
          </div>
        );
      })}
    </dl>
  );
}

export function CandidateCard({
  entry,
  rank,
  usable,
  invite,
}: {
  entry: RecommendationEntryView;
  rank: number;
  /** False once the batch expired: invitations need a fresh search. */
  usable: boolean;
  invite: { briefId: string; batchId: string; existing: InterviewSummary | undefined };
}) {
  const [open, setOpen] = useState(false);
  const detailId = useId();
  const p = entry.profile;
  const gaps = entry.skills.filter((s) => s.gap > 0 && s.fit < 1);

  return (
    <Card as="li">
      <article aria-label={`${p.displayName}, score ${formatMatchScore(entry.score)}`}>
        <header className="flex flex-wrap items-start gap-x-4 gap-y-3">
          <span
            className="tabular grid size-8 shrink-0 place-items-center rounded-sm border border-line-strong font-mono text-sm font-medium text-ink-muted"
            aria-label={`Rank ${rank}`}
          >
            {rank}
          </span>
          <div className="min-w-[12rem] flex-1">
            <div className="flex flex-wrap items-center gap-2">
              <h3 className="text-base font-semibold text-ink">{p.displayName}</h3>
              {p.demoAccount ? <Badge tone="caution">Demo account</Badge> : null}
              {entry.provisional ? <Badge tone="info">Provisional · no projects</Badge> : null}
            </div>
            {p.headline ? <p className="mt-0.5 text-sm text-ink-muted">{p.headline}</p> : null}
          </div>
          <div className="flex items-baseline gap-1.5 max-sm:w-full max-sm:pl-12 sm:shrink-0 sm:flex-col sm:items-end sm:gap-1">
            <p className="tabular font-mono text-3xl leading-none font-medium text-ink sm:text-[2.5rem]">
              {formatMatchScore(entry.score)}
            </p>
            <p className="text-xs text-ink-faint">of 100</p>
          </div>
        </header>

        <div className="mt-5 grid gap-6 xl:grid-cols-[minmax(0,1fr)_22rem] xl:gap-8">
          <div className="flex min-w-0 flex-col gap-4">
            <p className="text-sm text-ink-muted">
              {p.availableHoursPerWeek ?? '—'} h/week · {p.commitmentMonths ?? '—'} months ·{' '}
              {p.skills.map((s) => `${SKILL_LABELS[s.skillId]} ${s.level}`).join(', ')}
            </p>

            <section aria-label="Why this candidate">
              <ul className="flex flex-col gap-2 text-sm">
                {entry.reasons.map((reason, i) => {
                  // Deficit sentences always follow the positive contributions (Section 05).
                  const deficit = i >= entry.reasons.length - entry.nearMatchDeficits.length;
                  return (
                    <li key={reason} className="flex gap-2">
                      {deficit ? (
                        <AlertTriangle
                          className="mt-0.5 size-4 shrink-0 text-caution"
                          aria-hidden="true"
                        />
                      ) : (
                        <CheckCircle2
                          className="mt-0.5 size-4 shrink-0 text-success"
                          aria-hidden="true"
                        />
                      )}
                      <span className="text-ink">
                        <span className="sr-only">{deficit ? 'Shortfall: ' : 'Strength: '}</span>
                        {reason}
                      </span>
                    </li>
                  );
                })}
              </ul>
            </section>

            {gaps.length > 0 ? (
              <p className="border-t border-line pt-4 text-sm text-ink-muted">
                <span className="font-semibold text-ink">Remaining skill gaps: </span>
                {gaps
                  .map(
                    (s) =>
                      `${SKILL_LABELS[s.skillId]} (has ${s.candidateLevel}, needs ${s.requiredLevel})`,
                  )
                  .join('; ')}
              </p>
            ) : null}
          </div>

          <div className="flex min-w-0 flex-col gap-3 self-start rounded-lg bg-surface-sunk p-4">
            <ScoreBreakdown components={entry.components} weights={entry.weights} />
            {entry.provisional ? (
              <p className="text-xs text-ink-muted">
                No project evidence supplied, so the score is computed from 80% of the factors and
                shown separately from complete profiles.
              </p>
            ) : null}
          </div>
        </div>

        <div className="mt-5 flex flex-wrap items-start gap-3 border-t border-line pt-4">
          <Button
            variant="secondary"
            size="sm"
            aria-expanded={open}
            aria-controls={detailId}
            icon={
              open ? (
                <ChevronUp className="size-4" aria-hidden="true" />
              ) : (
                <ChevronDown className="size-4" aria-hidden="true" />
              )
            }
            onClick={() => setOpen((v) => !v)}
          >
            {open ? 'Hide details' : 'View details'}
          </Button>
          <div className="min-w-0">
            <InviteAction
              briefId={invite.briefId}
              batchId={invite.batchId}
              candidateUserId={entry.candidateUserId}
              displayName={p.displayName}
              usable={usable}
              existing={invite.existing}
              describedById={`${detailId}-invite`}
            />
          </div>
          {/* Recommended contributors can be offered paid work directly (latest search). */}
          <ButtonLink
            to={newOfferHref(entry.candidateUserId, invite.briefId)}
            state={{ contributorName: p.displayName }}
            variant="secondary"
            size="sm"
            aria-label={`Make an offer to ${p.displayName}`}
          >
            <HandCoins className="size-4" aria-hidden="true" /> Make an offer
          </ButtonLink>
        </div>

        {open ? <CandidateDetail id={detailId} entry={entry} /> : null}
      </article>
    </Card>
  );
}

function CandidateDetail({ id, entry }: { id: string; entry: RecommendationEntryView }) {
  const p = entry.profile;
  const relevance = new Map(entry.projects.map((r) => [r.projectId, r]));
  const num = 'tabular px-3 py-2.5 text-right font-mono text-ink';
  return (
    <div id={id} className="mt-6 flex flex-col gap-8 border-t border-line pt-6">
      {p.bio ? <p className="max-w-prose whitespace-pre-line text-ink">{p.bio}</p> : null}

      <section aria-label="Skill match">
        <h4 className="text-sm font-semibold text-ink">Skill match</h4>
        <div className="mt-3 overflow-x-auto rounded-lg border border-line">
          <table className="w-full min-w-[34rem] text-left text-sm">
            <thead className="bg-surface-sunk">
              <tr>
                <th scope="col" className="px-3 py-2.5">
                  Skill
                </th>
                <th scope="col" className="px-3 py-2.5 text-right">
                  Needed
                </th>
                <th scope="col" className="px-3 py-2.5 text-right">
                  Your team
                </th>
                <th scope="col" className="px-3 py-2.5 text-right">
                  Candidate
                </th>
                <th scope="col" className="px-3 py-2.5 text-right">
                  Fit
                </th>
                <th scope="col" className="px-3 py-2.5 text-right">
                  Share of gap
                </th>
              </tr>
            </thead>
            <tbody>
              {entry.skills.map((s) => (
                <tr key={s.skillId} className="border-t border-line">
                  <th scope="row" className="px-3 py-2.5 font-medium text-ink">
                    {SKILL_LABELS[s.skillId]}
                    {s.mandatory ? (
                      <span className="ml-1.5 text-xs font-normal text-ink-muted">(mandatory)</span>
                    ) : null}
                  </th>
                  <td className={num}>{s.requiredLevel}</td>
                  <td className={num}>{s.teamLevel}</td>
                  <td className="px-3 py-2.5 text-right whitespace-nowrap">
                    <span className="tabular font-mono text-ink">{s.candidateLevel}</span>{' '}
                    <span className="text-ink-muted">
                      {s.candidateLevel > 0
                        ? `(${SKILL_LEVEL_LABELS[s.candidateLevel]})`
                        : '(not listed)'}
                    </span>
                  </td>
                  <td className={num}>{Math.round(s.fit * 100)}%</td>
                  <td
                    className={
                      s.gap === 0 ? 'px-3 py-2.5 text-right whitespace-nowrap text-ink-muted' : num
                    }
                  >
                    {s.gap === 0 ? 'No gap' : pct(s.weightShare)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <section aria-label="Projects">
        <h4 className="text-sm font-semibold text-ink">Projects (self-reported)</h4>
        {p.projects.length === 0 ? (
          <p className="mt-2 text-sm text-ink-muted">No project evidence supplied.</p>
        ) : (
          <ul className="mt-3 divide-y divide-line border-y border-line">
            {p.projects.map((project) => {
              const r = relevance.get(project.id);
              return (
                <li key={project.id} className="py-4">
                  <div className="flex flex-wrap items-center gap-2">
                    <h5 className="font-semibold text-ink">{project.title}</h5>
                    {entry.bestProjectId === project.id ? (
                      <Badge tone="success">Best match</Badge>
                    ) : null}
                    <span className="ml-auto text-sm text-ink-muted">
                      Relevance{' '}
                      <span className="tabular font-mono text-ink">
                        {r ? formatMatchScore(r.score) : '0.00'}
                      </span>
                    </span>
                  </div>
                  <p className="mt-2 max-w-prose text-sm whitespace-pre-line text-ink">
                    {project.description}
                  </p>
                  <p className="mt-2 text-xs text-ink-muted">
                    Tags: {project.skillTags.map((t) => SKILL_LABELS[t]).join(', ')}
                    {r && r.matchedGapSkills.length > 0
                      ? ` · covers ${r.matchedGapSkills.map((t) => SKILL_LABELS[t]).join(', ')}`
                      : ' · no gap skills tagged'}
                  </p>
                  {project.url ? (
                    <div className="mt-2">
                      <ExternalLink url={project.url} />
                    </div>
                  ) : null}
                </li>
              );
            })}
          </ul>
        )}
      </section>

      <p className="text-sm text-ink-muted">
        <span className="font-semibold text-ink">Interests: </span>
        {[
          ...p.industryTags.map((t) => INDUSTRY_LABELS[t]),
          ...p.missionTags.map((t) => MISSION_LABELS[t]),
        ].join(', ') || '—'}
      </p>
    </div>
  );
}
