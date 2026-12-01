import { useRef, useState } from 'react';
import type { FormEvent } from 'react';
import { useLocation, useNavigate, useSearchParams } from 'react-router';
import {
  OFFER_LIMITS as L,
  formatBerry,
  type EligibleContributor,
  type EligibleContributorReason,
} from '@cofoundry/shared';
import {
  Alert,
  Badge,
  Button,
  ButtonLink,
  Card,
  PageHeader,
  QueryState,
  TextAreaField,
  TextField,
} from '../../components/ui';
import { ApiError, newIdempotencyKey } from '../../lib/api/client';
import { cn } from '../../lib/cn';
import { useFocusOnChange } from '../../lib/focus';
import { fieldError } from '../collaboration/parts';
import { useCreateOffer, useEligibleContributors } from './api';
import { NO_UNPAID_WORK_NOTICE } from './OfferDetailPage';

const OBJECT_ID = /^[a-f0-9]{24}$/i;

export const ELIGIBLE_REASON_LABELS: Readonly<Record<EligibleContributorReason, string>> = {
  matched: 'Matched',
  interviewed: 'Interviewed',
  recommended: 'Recommended',
};

/** Where "Make an offer" links point; pre-fills the contributor (and brief). */
export function newOfferHref(contributorUserId: string, briefId?: string | null): string {
  const q = new URLSearchParams({ contributor: contributorUserId });
  if (briefId) q.set('brief', briefId);
  return `/founder/offers/new?${q.toString()}`;
}

interface Errors {
  contributorUserId?: string | undefined;
  title?: string | undefined;
  description?: string | undefined;
  deliverables?: string | undefined;
  dueDate?: string | undefined;
  amountBerry?: string | undefined;
  message?: string | undefined;
}

/** Founder: offer paid, clearly scoped work to a contributor they already know. */
export function NewOfferPage() {
  const [params] = useSearchParams();
  const location = useLocation();
  const navigate = useNavigate();
  const create = useCreateOffer();
  const stateName = (location.state as { contributorName?: string } | null)?.contributorName;
  const prefilledContributor = params.get('contributor') ?? '';
  const briefParam = params.get('brief');
  const briefFilter = briefParam && OBJECT_ID.test(briefParam) ? briefParam : null;
  const prefilled = OBJECT_ID.test(prefilledContributor);
  // Founders pick from the people they may make an offer to (or open the form pre-filled from a
  // report, match or recommendation); the server applies the same rule when the offer is sent.
  const [picking, setPicking] = useState(!prefilled);
  // Set by "Choose someone else": the picker replaces that button, so it takes the focus.
  const [repicked, setRepicked] = useState(false);
  const eligible = useEligibleContributors(briefFilter);

  const [contributorUserId, setContributorUserId] = useState(prefilled ? prefilledContributor : '');
  const [briefId, setBriefId] = useState<string | null>(briefFilter);
  const contributorName =
    (contributorUserId === prefilledContributor ? stateName : undefined) ??
    eligible.data?.find((c) => c.userId === contributorUserId)?.displayName;
  const [title, setTitle] = useState('');
  const [description, setDescription] = useState('');
  const [deliverables, setDeliverables] = useState('');
  const [dueDate, setDueDate] = useState('');
  const [amount, setAmount] = useState('');
  const [message, setMessage] = useState('');
  const [errors, setErrors] = useState<Errors>({});
  // One key for this form's offer: a retry after a network error never creates a second offer.
  const keyRef = useRef(newIdempotencyKey());

  const items = deliverables
    .split('\n')
    .map((d) => d.trim())
    .filter(Boolean);

  const onSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const value = Number(amount);
    const due = dueDate ? new Date(`${dueDate}T23:59:59`) : null;
    const errs: Errors = {
      contributorUserId: OBJECT_ID.test(contributorUserId.trim())
        ? undefined
        : 'Choose who to offer the work to.',
      title:
        title.trim().length < L.titleMin || title.trim().length > L.titleMax
          ? `Use ${L.titleMin}–${L.titleMax} characters.`
          : undefined,
      description:
        description.trim().length < L.descriptionMin
          ? `Describe the work in at least ${L.descriptionMin} characters.`
          : undefined,
      deliverables:
        items.length === 0
          ? 'List at least one deliverable.'
          : items.length > L.deliverablesMax
            ? `List at most ${L.deliverablesMax} deliverables.`
            : items.some((d) => d.length < L.deliverableMin || d.length > L.deliverableMax)
              ? `Each deliverable needs ${L.deliverableMin}–${L.deliverableMax} characters.`
              : undefined,
      dueDate: due && due.getTime() <= Date.now() ? 'Choose a date in the future.' : undefined,
      amountBerry:
        !/^\d+$/.test(amount) || value < L.amountMin || value > L.amountMax
          ? 'Enter a whole number of Berry.'
          : undefined,
    };
    setErrors(errs);
    if (Object.values(errs).some(Boolean)) return;
    try {
      const offer = await create.mutateAsync({
        idempotencyKey: keyRef.current,
        body: {
          contributorUserId: contributorUserId.trim(),
          briefId: briefId && OBJECT_ID.test(briefId) ? briefId : null,
          title: title.trim(),
          description: description.trim(),
          deliverables: items,
          dueDate: due ? due.toISOString() : null,
          amountBerry: value,
          message: message.trim(),
        },
      });
      void navigate(`/founder/offers/${offer.id}`);
    } catch (err) {
      const pick = (f: string) => fieldError(err, f);
      setErrors({
        contributorUserId: pick('contributorUserId'),
        title: pick('title'),
        description: pick('description'),
        deliverables: pick('deliverables'),
        dueDate: pick('dueDate'),
        amountBerry: pick('amountBerry'),
        message: pick('message'),
      });
      // A rejected body may be edited and resent: that is a different request, so a new key.
      if (err instanceof ApiError && !err.isRetryable) keyRef.current = newIdempotencyKey();
    }
  };

  const value = Number(amount);
  return (
    <>
      <PageHeader
        back={{ to: '/founder/offers', label: 'Offers' }}
        title={<>Make an offer{contributorName ? ` to ${contributorName}` : ''}</>}
        description="Offer paid work with clear deliverables. The contributor can accept, counter or decline. You can offer work to people you interviewed, matched with or were recently recommended."
      />
      <div className="flex max-w-3xl flex-col gap-6">
        <Alert tone="info" title="No unpaid work">
          {NO_UNPAID_WORK_NOTICE}
        </Alert>
        <Card as="section" aria-label="Offer details">
          <form noValidate onSubmit={onSubmit} className="flex flex-col gap-6">
            {picking ? (
              <QueryState
                query={eligible}
                loadingLabel="Loading the people you can make an offer to"
              >
                {(rows) => (
                  <ContributorPicker
                    rows={rows}
                    value={contributorUserId}
                    error={errors.contributorUserId}
                    focusOnMount={repicked}
                    onChange={(row) => {
                      setContributorUserId(row.userId);
                      // The offer belongs to the brief of the strongest relationship.
                      setBriefId(row.briefId);
                    }}
                  />
                )}
              </QueryState>
            ) : (
              <div className="flex flex-wrap items-center justify-between gap-3 border-b border-line pb-5">
                <p className="text-sm text-ink-muted">
                  Contributor:{' '}
                  <strong className="font-semibold text-ink">
                    {contributorName ?? 'selected contributor'}
                  </strong>
                  {briefId ? ' · linked to your brief' : ''}
                </p>
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => {
                    setPicking(true);
                    setRepicked(true);
                    setContributorUserId('');
                    setBriefId(briefFilter);
                  }}
                >
                  Choose someone else
                </Button>
              </div>
            )}
            {errors.contributorUserId && !picking ? (
              <Alert tone="danger" title={errors.contributorUserId} live />
            ) : null}
            <TextField
              label="Title"
              required
              value={title}
              maxLength={L.titleMax}
              counter={`${title.length}/${L.titleMax}`}
              error={errors.title}
              placeholder="e.g. Webhook retry worker"
              onChange={(e) => setTitle(e.target.value)}
            />
            <TextAreaField
              label="Description"
              required
              value={description}
              maxLength={L.descriptionMax}
              counter={`${description.length}/${L.descriptionMax}`}
              error={errors.description}
              onChange={(e) => setDescription(e.target.value)}
            />
            <TextAreaField
              label="Deliverables"
              required
              value={deliverables}
              error={errors.deliverables}
              hint={`One per line, up to ${L.deliverablesMax}.`}
              onChange={(e) => setDeliverables(e.target.value)}
            />
            <TextField
              label="Due date (optional)"
              type="date"
              value={dueDate}
              error={errors.dueDate}
              onChange={(e) => setDueDate(e.target.value)}
            />
            <TextField
              label="Amount (Berry)"
              inputMode="numeric"
              pattern="[0-9]*"
              required
              value={amount}
              error={errors.amountBerry}
              hint={
                /^\d+$/.test(amount) && value > 0
                  ? `${formatBerry(value)} = ₹${value.toLocaleString('en-IN')}`
                  : '1 Berry = ₹1.'
              }
              onChange={(e) => setAmount(e.target.value.trim())}
            />
            <TextAreaField
              label="Message (optional)"
              value={message}
              maxLength={L.messageMax}
              counter={`${message.length}/${L.messageMax}`}
              error={errors.message}
              onChange={(e) => setMessage(e.target.value)}
            />
            {create.isError && !Object.values(errors).some(Boolean) ? (
              <Alert
                tone="danger"
                title={
                  create.error instanceof ApiError && create.error.code === 'NOT_FOUND'
                    ? 'You can’t make an offer to this contributor'
                    : 'Sending the offer failed'
                }
                live
              >
                {create.error instanceof ApiError && create.error.code === 'NOT_FOUND'
                  ? 'Offers are possible only to contributors you interviewed, matched with or were recently recommended.'
                  : create.error instanceof ApiError
                    ? create.error.message
                    : 'Try again in a moment.'}
              </Alert>
            ) : null}
            <div className="border-t border-line pt-5">
              <Button type="submit" loading={create.isPending}>
                Send offer
              </Button>
            </div>
          </form>
        </Card>
      </div>
    </>
  );
}

/**
 * Radio list of the contributors the founder may make an offer to, each with the relationship
 * that makes it possible (matched, interviewed or recommended).
 */
function ContributorPicker({
  rows,
  value,
  error,
  focusOnMount,
  onChange,
}: {
  rows: EligibleContributor[];
  value: string;
  error: string | undefined;
  /** Move focus to the first choice (or the empty-state text) when the picker appears. */
  focusOnMount: boolean;
  onChange: (row: EligibleContributor) => void;
}) {
  const errorId = 'offer-contributor-error';
  // Only one of these is on screen, so only that one is focused.
  const firstRef = useFocusOnChange<HTMLInputElement>(null, focusOnMount);
  const emptyRef = useFocusOnChange<HTMLParagraphElement>(null, focusOnMount);
  if (rows.length === 0) {
    return (
      <div className="flex flex-col items-start gap-3 border-y border-line py-5">
        <p ref={emptyRef} tabIndex={-1} className="text-sm text-ink focus:outline-none">
          There is nobody you can make an offer to yet. Offers are possible to contributors you
          interviewed, matched with or were recently recommended.
        </p>
        <div>
          <ButtonLink to="/founder/candidates" variant="secondary" size="sm">
            Find candidates
          </ButtonLink>
        </div>
        {error ? (
          <p id={errorId} className="text-sm font-medium text-danger">
            {error}
          </p>
        ) : null}
      </div>
    );
  }
  return (
    <fieldset
      className="flex min-w-0 flex-col gap-3"
      aria-describedby={error ? errorId : undefined}
    >
      <legend className="mb-3 text-base font-semibold text-ink">
        Contributor <span className="ml-1 text-sm font-normal text-ink-faint">(required)</span>
      </legend>
      {/* Choices as hairline rows (no box inside the card); the chosen row takes the coral tint. */}
      <ul className="flex max-h-80 flex-col divide-y divide-line overflow-y-auto border-y border-line">
        {rows.map((row, i) => {
          const checked = row.userId === value;
          return (
            <li key={row.userId}>
              <label
                className={cn(
                  'flex cursor-pointer flex-wrap items-center gap-3 px-4 py-3 text-sm transition-colors',
                  'has-[:focus-visible]:outline has-[:focus-visible]:outline-2 has-[:focus-visible]:-outline-offset-2 has-[:focus-visible]:outline-focus',
                  checked ? 'bg-brand-soft' : 'hover:bg-surface-raised',
                )}
              >
                <input
                  ref={i === 0 ? firstRef : undefined}
                  type="radio"
                  name="offer-contributor"
                  value={row.userId}
                  checked={checked}
                  onChange={() => onChange(row)}
                  className="size-4 shrink-0 accent-brand"
                />
                <span className="font-medium text-ink">{row.displayName}</span>
                <Badge tone={row.reason === 'matched' ? 'success' : 'info'}>
                  {ELIGIBLE_REASON_LABELS[row.reason]}
                </Badge>
                {row.reasons.length > 1 ? (
                  <span className="text-xs text-ink-muted">
                    also{' '}
                    {row.reasons
                      .slice(1)
                      .map((r) => ELIGIBLE_REASON_LABELS[r].toLowerCase())
                      .join(', ')}
                  </span>
                ) : null}
              </label>
            </li>
          );
        })}
      </ul>
      {error ? (
        <p id={errorId} className="text-sm font-medium text-danger">
          {error}
        </p>
      ) : null}
    </fieldset>
  );
}
