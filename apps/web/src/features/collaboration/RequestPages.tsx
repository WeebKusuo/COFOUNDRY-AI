import { useState } from 'react';
import { Link, useParams } from 'react-router';
import { MessagesSquare } from 'lucide-react';
import {
  COLLABORATION_LIMITS,
  EVIDENCE_LEVEL_LABELS,
  MATCH_NOT_EMPLOYMENT_NOTICE,
  formatScore,
  type EvidenceLevel,
  type MatchRequestView,
} from '@cofoundry/shared';
import {
  Alert,
  Button,
  ButtonLink,
  Card,
  EmptyState,
  PageHeader,
  QueryState,
  TextAreaField,
  TextField,
} from '../../components/ui';
import { formatDate } from '../briefs/status';
import { BlockControl, ReportControl } from '../safety/SafetyActions';
import {
  useRequest,
  useRequestActions,
  useRequestForInterview,
  useRequests,
  useSendRequest,
} from './api';
import {
  Fact,
  FactList,
  MutationError,
  RequestStatusBadge,
  SectionTitle,
  TermsList,
  Timeline,
  UnavailableNotice,
  fieldError,
} from './parts';

const base = (role: 'founder' | 'candidate') => (role === 'founder' ? '/founder' : '/candidate');

/** Founder "Requests" screen and the candidate inbox tab: own requests only. */
export function RequestList({ box }: { box: 'inbox' | 'sent' }) {
  const query = useRequests(box);
  const role = box === 'sent' ? 'founder' : 'candidate';
  return (
    <QueryState
      query={query}
      isEmpty={(d) => d.length === 0}
      empty={
        <EmptyState
          icon={<MessagesSquare className="size-5" aria-hidden="true" />}
          title="No collaboration requests yet"
        >
          {box === 'sent'
            ? 'After you read a completed interview report, you can send the candidate a collaboration request.'
            : 'When a founder invites you to collaborate after your interview, the request appears here.'}
        </EmptyState>
      }
    >
      {(items) => (
        <ul className="divide-y divide-line border-b border-line">
          {items.map((r) => (
            <li
              key={r.id}
              className="group relative flex flex-col items-start gap-2 py-4 first:pt-0 sm:flex-row sm:items-center sm:justify-between sm:gap-6"
            >
              <div className="min-w-0">
                <h2 className="text-base font-semibold text-ink">
                  <Link
                    to={`${base(role)}/requests/${r.id}`}
                    className="rounded-sm after:absolute after:inset-0 group-hover:underline"
                  >
                    {role === 'founder' ? r.candidate.displayName : r.briefTitle}
                  </Link>
                </h2>
                <p className="mt-0.5 text-sm text-ink-muted">
                  {role === 'founder' ? r.briefTitle : `From ${r.founder.displayName}`} · sent{' '}
                  {formatDate(r.createdAt)}
                  {r.status === 'pending' ? ` · expires ${formatDate(r.expiresAt)}` : ''}
                </p>
              </div>
              <RequestStatusBadge status={r.status} />
            </li>
          ))}
        </ul>
      )}
    </QueryState>
  );
}

export function SentRequestsPage() {
  return (
    <>
      <PageHeader
        title="Collaboration requests"
        description="Requests you sent after reviewing interview reports. Each expires 7 days after it was sent; you can withdraw it while it is pending."
      />
      <RequestList box="sent" />
    </>
  );
}

function ReportFacts({ r }: { r: MatchRequestView }) {
  return (
    <FactList>
      <Fact label="Overall technical assessment" mono>
        {formatScore(r.report.overallScore)}
      </Fact>
      <Fact label="AI score band">
        {r.report.evidenceLevel
          ? (EVIDENCE_LEVEL_LABELS[r.report.evidenceLevel as EvidenceLevel] ??
            r.report.evidenceLevel)
          : '—'}
      </Fact>
      <Fact label="Report version" mono>
        {r.report.reportVersion}
      </Fact>
      {r.report.openCorrections > 0 ? (
        <Fact label="Open corrections">
          {r.report.openCorrections} correction request(s) are open. They do not change scores or
          decide anything; read them with the report.
        </Fact>
      ) : null}
    </FactList>
  );
}

function RequestBody({ r }: { r: MatchRequestView }) {
  const actions = useRequestActions(r.id);
  const [reason, setReason] = useState('');
  const founder = r.viewerRole === 'founder';
  const other = founder ? r.candidate : r.founder;
  const can = (a: string) => r.allowedActions.includes(a as never);
  const error = actions.accept.error ?? actions.decline.error ?? actions.withdraw.error;
  const reportLink = founder
    ? `/founder/interviews/${r.interviewId}`
    : `/candidate/inbox/${r.interviewId}`;
  return (
    <>
      <PageHeader
        back={{
          to: founder ? '/founder/requests' : '/candidate/inbox?tab=requests',
          label: founder ? 'Requests' : 'Inbox',
        }}
        title={
          <>
            {founder ? `${r.candidate.displayName} · ` : ''}
            {r.briefTitle}
          </>
        }
        status={<RequestStatusBadge status={r.status} />}
        description={
          <>
            {founder ? 'Sent' : `From ${r.founder.displayName}`} {formatDate(r.createdAt)}
            {r.status === 'pending' ? ` · expires ${formatDate(r.expiresAt)}` : null}
          </>
        }
      />
      <div className="flex flex-col gap-8">
        {r.unavailable ? <UnavailableNotice /> : null}
        {r.status === 'accepted' && r.matchId ? (
          <Alert
            tone="success"
            title="Matched"
            action={
              <ButtonLink to={`${base(r.viewerRole)}/matches/${r.matchId}`} size="sm">
                Open the match
              </ButtonLink>
            }
          >
            {MATCH_NOT_EMPLOYMENT_NOTICE}
          </Alert>
        ) : null}
        <div className="grid gap-10 lg:grid-cols-[minmax(0,1fr)_18rem] lg:gap-12">
          <div className="flex min-w-0 flex-col gap-10">
            <section aria-labelledby="req-msg" className="flex flex-col gap-3">
              <SectionTitle id="req-msg" title="Message" />
              <p className="max-w-[68ch] whitespace-pre-wrap text-ink">
                {r.message || 'No message.'}
              </p>
              {r.responseReason ? (
                <p className="text-sm text-ink-muted">
                  {r.status === 'declined' ? 'Decline' : 'Withdrawal'} note: {r.responseReason}
                </p>
              ) : null}
            </section>
            <section aria-labelledby="req-terms" className="flex flex-col gap-4">
              <SectionTitle
                id="req-terms"
                title="Terms"
                description="Frozen from the brief when the request was sent. Accepting means agreeing to collaborate on these terms."
              />
              <TermsList terms={r.terms} />
            </section>
            <section aria-labelledby="req-report" className="flex flex-col gap-4">
              <SectionTitle
                id="req-report"
                title="Interview report"
                description="The request is based on this report version."
                action={
                  <ButtonLink to={reportLink} variant="secondary" size="sm">
                    Open report
                  </ButtonLink>
                }
              />
              <ReportFacts r={r} />
            </section>
            {can('accept') || can('decline') || can('withdraw') ? (
              <Card as="section" aria-labelledby="req-actions" className="flex flex-col gap-5">
                <SectionTitle
                  id="req-actions"
                  title="Your decision"
                  description={
                    can('accept')
                      ? `Accepting creates a match with ${r.founder.displayName}. ${MATCH_NOT_EMPLOYMENT_NOTICE}`
                      : undefined
                  }
                />
                <TextField
                  label={
                    can('withdraw')
                      ? 'Reason for withdrawing (optional)'
                      : 'Reason for declining (optional)'
                  }
                  value={reason}
                  maxLength={COLLABORATION_LIMITS.reasonMax}
                  error={fieldError(error, 'reason')}
                  onChange={(e) => setReason(e.target.value)}
                />
                <div className="flex flex-wrap gap-3">
                  {can('accept') ? (
                    <Button
                      loading={actions.accept.isPending}
                      onClick={() => actions.accept.mutate()}
                    >
                      Accept and match
                    </Button>
                  ) : null}
                  {can('decline') ? (
                    <Button
                      variant="secondary"
                      loading={actions.decline.isPending}
                      onClick={() => actions.decline.mutate(reason.trim())}
                    >
                      Decline
                    </Button>
                  ) : null}
                  {can('withdraw') ? (
                    <Button
                      variant="danger"
                      loading={actions.withdraw.isPending}
                      onClick={() => actions.withdraw.mutate(reason.trim())}
                    >
                      Withdraw request
                    </Button>
                  ) : null}
                </div>
                <MutationError error={error} />
              </Card>
            ) : null}
          </div>
          <div className="flex min-w-0 flex-col gap-8 lg:border-l lg:border-line lg:pl-8">
            <section aria-labelledby="req-timeline" className="flex flex-col gap-4">
              <SectionTitle id="req-timeline" title="Timeline" />
              <Timeline entries={r.timeline} />
            </section>
            {!r.unavailable ? (
              <div className="flex flex-wrap gap-3 border-t border-line pt-6">
                <ReportControl
                  targetType="user"
                  targetId={other.userId}
                  label={`Report ${other.displayName}`}
                />
                <BlockControl userId={other.userId} name={other.displayName} />
              </div>
            ) : null}
          </div>
        </div>
      </div>
    </>
  );
}

export function RequestDetailPage() {
  const { requestId = '' } = useParams();
  const query = useRequest(requestId);
  return <QueryState query={query}>{(r) => <RequestBody r={r} />}</QueryState>;
}

/** On the founder's completed report: send (or open) the collaboration request. */
export function SendRequestPanel({
  briefId,
  interviewId,
  candidateUserId,
  candidateName,
  quarantined,
}: {
  briefId: string;
  interviewId: string;
  candidateUserId: string;
  candidateName: string;
  quarantined: boolean;
}) {
  const sent = useRequestForInterview(interviewId);
  const send = useSendRequest();
  const [message, setMessage] = useState('');
  const existing = sent.data ?? send.data;
  if (existing) {
    return (
      <Alert
        tone={existing.status === 'accepted' ? 'success' : 'info'}
        title={`Collaboration request: ${existing.status}`}
        action={
          <ButtonLink to={`/founder/requests/${existing.id}`} size="sm" variant="secondary">
            Open request
          </ButtonLink>
        }
      >
        Each candidate and brief pair gets one request.
      </Alert>
    );
  }
  if (quarantined) {
    return (
      <Alert tone="caution" title="Report quarantined">
        A moderator quarantined this report after a dispute, so it cannot support a new
        collaboration request.
      </Alert>
    );
  }
  return (
    <Card as="section" aria-labelledby="send-req" className="flex flex-col gap-5">
      <SectionTitle
        id="send-req"
        title={`Invite ${candidateName} to collaborate`}
        description="The candidate sees the brief terms, your message and this report version. The request expires after 7 days."
      />
      <TextAreaField
        label="Message (optional)"
        value={message}
        maxLength={COLLABORATION_LIMITS.requestMessageMax}
        counter={`${message.length}/${COLLABORATION_LIMITS.requestMessageMax}`}
        error={fieldError(send.error, 'message')}
        onChange={(e) => setMessage(e.target.value)}
      />
      <Button
        className="self-start"
        loading={send.isPending}
        onClick={() =>
          send.mutate({ briefId, interviewId, candidateUserId, message: message.trim() })
        }
      >
        Send collaboration request
      </Button>
      <MutationError error={send.error} title="Could not send the request" />
    </Card>
  );
}
