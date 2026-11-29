import { ApiError } from '../../lib/api/client';
import { cn } from '../../lib/cn';
import { Alert } from './Alert';

/**
 * "Reference <requestId>" for a failed API call: the id support uses to find the server's log
 * line. Renders nothing for other errors or when the server sent no requestId.
 */
export function ErrorReference({ error, className }: { error: unknown; className?: string }) {
  if (!(error instanceof ApiError) || !error.requestId) return null;
  return (
    <span className={cn('mt-2 block text-xs text-ink-faint', className)}>
      Reference {error.requestId}
    </span>
  );
}

/** One error message for a failed mutation (409/422 messages come from the server). */
export function MutationError({
  error,
  title = 'That did not work',
}: {
  error: unknown;
  title?: string;
}) {
  if (!(error instanceof ApiError)) return null;
  return (
    <Alert tone="danger" title={title} live>
      {error.message}
      <ErrorReference error={error} />
    </Alert>
  );
}
