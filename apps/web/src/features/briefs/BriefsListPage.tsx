import { useState, type FormEvent } from 'react';
import { Link, useNavigate } from 'react-router';
import { FileText, Plus } from 'lucide-react';
import { BRIEF_LIMITS as L, type BriefOwnerSummary, type BriefStatus } from '@cofoundry/shared';
import { ApiError } from '../../lib/api/client';
import {
  Alert,
  Badge,
  Button,
  Card,
  EmptyState,
  ErrorState,
  LoadingState,
  PageHeader,
  Tabs,
  TextField,
} from '../../components/ui';
import { useCreateBrief, useMyBriefs } from './api';
import { BriefStatusBadge, formatDate } from './status';

type Filter = 'all' | BriefStatus;

export function BriefsListPage() {
  const briefs = useMyBriefs();
  const [filter, setFilter] = useState<Filter>('all');
  const [creating, setCreating] = useState(false);

  const all = briefs.data?.pages.flatMap((p) => p.data) ?? [];
  const count = (s: BriefStatus) => all.filter((b) => b.status === s).length;
  const visible = filter === 'all' ? all : all.filter((b) => b.status === filter);

  const list = (
    <>
      {visible.length === 0 ? (
        <p className="border-b border-line pb-6 text-[0.9375rem] text-ink-muted">
          {filter === 'all' ? 'No briefs yet.' : `No ${filter} briefs.`}
        </p>
      ) : (
        <ul className="divide-y divide-line border-b border-line">
          {visible.map((b) => (
            <BriefCard key={b.id} brief={b} />
          ))}
        </ul>
      )}
      {briefs.hasNextPage ? (
        <div className="mt-6">
          <Button
            variant="secondary"
            loading={briefs.isFetchingNextPage}
            onClick={() => void briefs.fetchNextPage()}
          >
            Load more
          </Button>
        </div>
      ) : null}
    </>
  );

  return (
    <>
      <PageHeader
        title="Briefs"
        description={
          <>
            Write a draft, publish it with fixed terms, and close it when you stop looking.
            Published terms can’t be edited — clone a brief to change them.
          </>
        }
        actions={
          !creating ? (
            <Button
              icon={<Plus className="size-4" aria-hidden="true" />}
              onClick={() => setCreating(true)}
            >
              New brief
            </Button>
          ) : null
        }
      />

      <div className="flex flex-col gap-8">
        {creating ? <NewBriefForm onCancel={() => setCreating(false)} /> : null}

        {briefs.isPending ? (
          <LoadingState label="Loading your briefs" />
        ) : briefs.isError ? (
          <ErrorState
            error={briefs.error}
            onRetry={() => void briefs.refetch()}
            retrying={briefs.isFetching}
          />
        ) : all.length === 0 && !creating ? (
          <EmptyState
            icon={<FileText className="size-5" aria-hidden="true" />}
            title="No briefs yet"
            action={
              // "New brief" in the page header stays the one primary action.
              <Button
                variant="secondary"
                icon={<Plus className="size-4" aria-hidden="true" />}
                onClick={() => setCreating(true)}
              >
                Create your first brief
              </Button>
            }
          >
            A brief describes the backend contributor you need, your team’s current skills and the
            terms of a bounded trial.
          </EmptyState>
        ) : (
          // Tighter tab padding on phones so the four filters with counts fit 375px.
          <div className="max-sm:[&_[role=tab]]:px-2">
            <Tabs
              label="Filter briefs by status"
              value={filter}
              onChange={(id) => setFilter(id as Filter)}
              items={[
                { id: 'all', label: 'All', count: all.length, content: list },
                { id: 'draft', label: 'Drafts', count: count('draft'), content: list },
                { id: 'open', label: 'Open', count: count('open'), content: list },
                { id: 'closed', label: 'Closed', count: count('closed'), content: list },
              ]}
            />
          </div>
        )}
      </div>
    </>
  );
}

/** One brief as a row: status, title (the whole row is the link target), teaser and last change. */
function BriefCard({ brief }: { brief: BriefOwnerSummary }) {
  const [verb, at] =
    brief.status === 'draft'
      ? ['Edited', brief.updatedAt]
      : brief.status === 'open'
        ? ['Published', brief.publishedAt]
        : ['Closed', brief.closedAt];
  return (
    <li className="relative grid gap-x-8 gap-y-2 py-4 sm:grid-cols-[minmax(0,1fr)_auto] sm:items-start">
      <div className="flex min-w-0 flex-col gap-1.5">
        <div className="flex flex-wrap items-center gap-2">
          <BriefStatusBadge status={brief.status} version={brief.version} />
          {brief.clonedFromId ? <Badge>Cloned</Badge> : null}
        </div>
        <h2 className="text-base font-semibold text-ink">
          <Link
            to={`/founder/briefs/${brief.id}`}
            className="rounded-sm decoration-line-strong underline-offset-4 after:absolute after:inset-0 hover:underline"
          >
            {brief.title}
          </Link>
        </h2>
        <p className="line-clamp-2 max-w-[68ch] text-sm text-ink-muted">
          {brief.teaser || 'No teaser yet.'}
        </p>
      </div>
      <p className="text-sm text-ink-muted sm:pt-0.5 sm:text-right">
        {verb} <span className="tabular font-mono text-xs text-ink-faint">{formatDate(at)}</span>
      </p>
    </li>
  );
}

function NewBriefForm({ onCancel }: { onCancel: () => void }) {
  const create = useCreateBrief();
  const navigate = useNavigate();
  const [title, setTitle] = useState('');
  const [error, setError] = useState<string | null>(null);

  const onSubmit = async (event: FormEvent) => {
    event.preventDefault();
    const trimmed = title.trim();
    if (!trimmed) return setError('Title is required.');
    if (Array.from(trimmed).length > L.titleMax) {
      return setError(`Use at most ${L.titleMax} characters.`);
    }
    setError(null);
    try {
      const brief = await create.mutateAsync({ title: trimmed });
      void navigate(`/founder/briefs/${brief.id}`);
    } catch (err) {
      setError(
        err instanceof ApiError
          ? (err.fieldErrors?.['body.title']?.[0] ?? err.message)
          : 'Creating the brief failed. Try again.',
      );
    }
  };

  return (
    <Card as="section" aria-label="New brief" className="max-w-2xl">
      <form noValidate onSubmit={onSubmit} className="flex flex-col gap-5">
        <TextField
          label="Brief title"
          required
          value={title}
          counter={`${Array.from(title).length}/${L.titleMax}`}
          hint="You can change everything else in the draft before publishing."
          error={error ?? undefined}
          onChange={(e) => setTitle(e.target.value)}
          placeholder="e.g. Payment reconciliation API"
        />
        {create.isError && !(create.error instanceof ApiError) ? (
          <Alert tone="danger" title="Creating the brief failed. Try again." live />
        ) : null}
        <div className="flex flex-wrap gap-3">
          <Button type="submit" loading={create.isPending}>
            Create draft
          </Button>
          <Button variant="ghost" onClick={onCancel}>
            Cancel
          </Button>
        </div>
      </form>
    </Card>
  );
}
