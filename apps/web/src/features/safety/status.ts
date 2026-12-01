import type { CaseStatus } from '@cofoundry/shared';
import type { BadgeTone } from '../../components/ui';

/**
 * Badge tone for a case status (the label always carries the meaning): waiting for a moderator
 * is caution, in review is informational, resolved is done, dismissed is neutral.
 */
export function caseStatusTone(status: CaseStatus): BadgeTone {
  switch (status) {
    case 'open':
      return 'caution';
    case 'in_review':
      return 'info';
    case 'resolved':
      return 'success';
    default:
      return 'neutral';
  }
}
