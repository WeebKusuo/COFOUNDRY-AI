import { ShieldCheck } from 'lucide-react';
import {
  CASE_STATUS_LABELS,
  CASE_TARGET_TYPE_LABELS,
  REPORT_CATEGORY_LABELS,
  type CaseReporterView,
} from '@cofoundry/shared';
import { Alert, Badge, Button, EmptyState, PageHeader, QueryState } from '../../components/ui';
import { formatDate } from '../briefs/status';
import { MutationError } from '../collaboration/parts';
import { useBlocks, useMyCases, useUnblock } from './api';
import { caseStatusTone } from './status';
import { AccountSecurity } from '../account/SecuritySections';

/** Heading and one-line explanation at the top of a safety section. */
function SectionIntro({ id, title, children }: { id: string; title: string; children: string }) {
  return (
    <div className="mb-5">
      <h2 id={id} className="text-lg font-semibold text-ink">
        {title}
      </h2>
      <p className="mt-1 max-w-[68ch] text-sm text-ink-muted">{children}</p>
    </div>
  );
}

function Blocks() {
  const query = useBlocks();
  const unblock = useUnblock();
  return (
    <section aria-labelledby="blocks-heading">
      <SectionIntro id="blocks-heading" title="People you blocked">
        Blocking stops new interaction in both directions. Unblocking removes only your block and
        does not restore anything that ended.
      </SectionIntro>
      <QueryState
        query={query}
        isEmpty={(d) => d.length === 0}
        empty={
          <p className="border-t border-line pt-4 text-sm text-ink-muted">
            You have not blocked anyone.
          </p>
        }
      >
        {(items) => (
          <ul className="divide-y divide-line border-t border-line">
            {items.map((b) => (
              <li
                key={b.targetUserId}
                className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 py-3"
              >
                <span className="flex min-w-0 flex-col text-ink">
                  {b.displayName}
                  <span className="text-sm text-ink-muted">
                    since{' '}
                    <span className="tabular font-mono text-xs text-ink-faint">
                      {formatDate(b.createdAt)}
                    </span>
                  </span>
                </span>
                <Button
                  variant="secondary"
                  size="sm"
                  loading={unblock.isPending && unblock.variables === b.targetUserId}
                  onClick={() => unblock.mutate(b.targetUserId)}
                >
                  Unblock {b.displayName}
                </Button>
              </li>
            ))}
          </ul>
        )}
      </QueryState>
      <div className="mt-3 empty:hidden">
        <MutationError error={unblock.error} title="Could not unblock" />
      </div>
    </section>
  );
}

function CaseItem({ c }: { c: CaseReporterView }) {
  return (
    <li className="flex flex-col gap-4 py-5">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
        <Badge tone={caseStatusTone(c.status)}>{CASE_STATUS_LABELS[c.status]}</Badge>
        <span className="text-[0.9375rem] font-medium text-ink">
          {c.kind === 'correction' ? 'Correction request' : 'Report'} ·{' '}
          {CASE_TARGET_TYPE_LABELS[c.targetType]}
          {c.category ? ` · ${REPORT_CATEGORY_LABELS[c.category]}` : ''}
        </span>
        <span className="text-sm text-ink-muted">
          opened{' '}
          <span className="tabular font-mono text-xs text-ink-faint">{formatDate(c.openedAt)}</span>
        </span>
      </div>
      <div>
        <p className="label-mono text-ink-muted">Your claim (not a verified finding)</p>
        <p className="mt-1 max-w-[70ch] whitespace-pre-wrap text-ink">{c.text}</p>
      </div>
      {c.resolutionText ? (
        <div className="border-l-2 border-line-strong pl-4">
          <p className="label-mono text-ink-muted">
            Moderator decision ·{' '}
            <span className="tabular font-mono text-xs font-normal text-ink-faint">
              {formatDate(c.resolvedAt)}
            </span>
          </p>
          <p className="mt-1 max-w-[70ch] whitespace-pre-wrap text-ink">{c.resolutionText}</p>
          {c.displayCorrection ? (
            <p className="mt-2 text-sm text-ink">
              Correction shown on the report: {c.displayCorrection}
            </p>
          ) : null}
        </div>
      ) : null}
      {c.hold ? (
        <p className="text-sm text-ink-muted">
          Evidence on hold (
          {CASE_TARGET_TYPE_LABELS[c.hold.scope as keyof typeof CASE_TARGET_TYPE_LABELS] ??
            c.hold.scope}
          ): {c.hold.reason} Next review by {formatDate(c.hold.reviewAt)}.
        </p>
      ) : null}
    </li>
  );
}

function Cases() {
  const query = useMyCases();
  return (
    <section aria-labelledby="cases-heading">
      <SectionIntro id="cases-heading" title="Your reports and correction requests">
        Only you and the assigned moderator can read these. The person reported never sees them.
      </SectionIntro>
      <QueryState
        query={query}
        isEmpty={(d) => d.length === 0}
        empty={
          <EmptyState icon={<ShieldCheck className="size-5" aria-hidden="true" />} title="No cases">
            Report a problem from a request, match, sprint or interview page. Request a correction
            from your own interview report.
          </EmptyState>
        }
      >
        {(items) => (
          <ul className="divide-y divide-line border-t border-line">
            {items.map((c) => (
              <CaseItem key={c.id} c={c} />
            ))}
          </ul>
        )}
      </QueryState>
    </section>
  );
}

/**
 * Section 02 Safety/account screen: sign-in security (password, two-step verification,
 * sessions), then the block list, reports and correction history.
 */
export function SafetyPage() {
  return (
    <>
      <PageHeader
        title="Safety & account"
        description="Sign-in security, blocks, reports and correction requests."
      />
      <div className="flex flex-col gap-14">
        <div className="flex flex-col gap-6">
          <h2 className="border-b border-line pb-2 text-sm font-semibold text-ink-muted">
            Sign-in &amp; security
          </h2>
          <AccountSecurity />
        </div>
        <div className="flex flex-col gap-6">
          <h2 className="border-b border-line pb-2 text-sm font-semibold text-ink-muted">Safety</h2>
          <Alert tone="info" title="Data export and account deletion">
            Self-service export and deletion are not available in this version yet.
          </Alert>
          <div className="flex flex-col gap-12">
            <Blocks />
            <Cases />
          </div>
        </div>
      </div>
    </>
  );
}
