import type { EvaluationStatus, InterviewStatus } from '@cofoundry/shared';
import { Badge, type BadgeTone } from '../../components/ui';

// Waiting for an answer -> caution; under way -> info; done -> success; turned down -> danger;
// closed without an outcome -> neutral.
const LABELS: Record<InterviewStatus, { label: string; tone: BadgeTone }> = {
  invited: { label: 'Invited', tone: 'caution' },
  accepted: { label: 'Accepted', tone: 'info' },
  in_progress: { label: 'Interview in progress', tone: 'info' },
  coding: { label: 'Coding task in progress', tone: 'info' },
  submitted: { label: 'Submitted', tone: 'success' },
  declined: { label: 'Declined', tone: 'danger' },
  expired: { label: 'Expired', tone: 'neutral' },
  cancelled: { label: 'Cancelled', tone: 'neutral' },
};

export function InterviewStatusBadge({ status }: { status: InterviewStatus }) {
  const s = LABELS[status];
  return <Badge tone={s.tone}>{s.label}</Badge>;
}

const EVAL: Record<EvaluationStatus, string> = {
  none: '',
  queued: 'Evaluation queued',
  running: 'Evaluating',
  failed: 'Evaluation failed',
  succeeded: 'Report ready',
};

export function EvaluationBadge({ status }: { status: EvaluationStatus }) {
  if (status === 'none') return null;
  return (
    <Badge tone={status === 'failed' ? 'danger' : status === 'succeeded' ? 'success' : 'info'}>
      {EVAL[status]}
    </Badge>
  );
}

/** mm:ss for a countdown; never negative. */
export function formatClock(ms: number): string {
  const s = Math.max(0, Math.floor(ms / 1000));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
}
