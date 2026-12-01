import { useState, type FormEvent } from 'react';
import {
  BRIEF_LIMITS,
  CURRENCY,
  MINOR_PER_BERRY,
  SPRINT_LIMITS as L,
  SPRINT_PAID_NOTICE,
  formatBerry,
  type CompensationTerms,
  type SprintProposalInput,
} from '@cofoundry/shared';
import { Button, TextAreaField, TextField } from '../../components/ui';
import { MutationError, compensationText, fieldError } from './parts';

/** Local datetime-input value (no seconds) for an ISO instant, in the viewer's timezone. */
function toLocalInput(iso: string): string {
  const d = new Date(iso);
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

const lines = (s: string) =>
  s
    .split('\n')
    .map((x) => x.trim())
    .filter(Boolean);

/**
 * Proposal editor (create and edit). Policy limits are shown up front; the server re-validates
 * everything, including the compensation floor from the brief and the 14-day deadline window.
 * Trial sprints are always paid in whole Berry (no unpaid or credit/reference sprints).
 */
export function SprintForm({
  initial,
  minimum,
  submitLabel,
  pending,
  error,
  onSubmit,
  onCancel,
}: {
  initial: SprintProposalInput | null;
  minimum: CompensationTerms;
  submitLabel: string;
  pending: boolean;
  error: unknown;
  onSubmit: (input: SprintProposalInput) => void;
  onCancel?: () => void;
}) {
  const start = initial ?? {
    title: '',
    scope: '',
    deliverables: [],
    criteria: [],
    expectedHours: 6,
    deadline: new Date(Date.now() + 7 * 24 * 3600_000).toISOString(),
    compensation: minimum,
  };
  const [title, setTitle] = useState(start.title);
  const [scope, setScope] = useState(start.scope);
  const [deliverables, setDeliverables] = useState(start.deliverables.join('\n'));
  const [criteria, setCriteria] = useState(start.criteria.join('\n'));
  const [hours, setHours] = useState(String(start.expectedHours));
  const [deadline, setDeadline] = useState(toLocalInput(start.deadline));
  const c0 = start.compensation;
  // Trial sprints are always paid in whole Berry (1 Berry = ₹1 = 100 paise).
  const floorBerry = minimum.type === 'paid' ? Math.ceil(minimum.amountMinor / MINOR_PER_BERRY) : 1;
  const [berry, setBerry] = useState(
    c0.type === 'paid' ? String(Math.ceil(c0.amountMinor / MINOR_PER_BERRY)) : '',
  );
  const [dueDays, setDueDays] = useState(
    c0.type === 'paid'
      ? String(c0.paymentDueDays)
      : minimum.type === 'paid'
        ? String(minimum.paymentDueDays)
        : '7',
  );
  const [method, setMethod] = useState(
    c0.type === 'paid' ? c0.methodNote : 'Berry held in CoFoundry escrow, released on completion.',
  );
  const [amountError, setAmountError] = useState<string | undefined>();

  const compensation = (): CompensationTerms => ({
    type: 'paid',
    amountMinor: Number(berry) * MINOR_PER_BERRY,
    currency: CURRENCY,
    payer: 'founder',
    paymentDueDays: Number(dueDays),
    methodNote: minimum.type === 'paid' ? minimum.methodNote : method.trim(),
  });

  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (!/^\d+$/.test(berry.trim()) || Number(berry) < 1) {
      setAmountError('Enter a whole number of Berry (at least 1).');
      return;
    }
    if (Number(berry) < floorBerry) {
      setAmountError(`The brief promised ${formatBerry(floorBerry)}; the sprint can’t offer less.`);
      return;
    }
    setAmountError(undefined);
    const at = new Date(deadline);
    onSubmit({
      title: title.trim(),
      scope: scope.trim(),
      deliverables: lines(deliverables),
      criteria: lines(criteria),
      expectedHours: Number(hours),
      deadline: Number.isNaN(at.getTime()) ? deadline : at.toISOString(),
      compensation: compensation(),
    });
  };

  return (
    <form className="flex flex-col gap-5" onSubmit={submit} noValidate>
      <TextField
        label="Title"
        value={title}
        maxLength={L.titleMax}
        error={fieldError(error, 'title')}
        onChange={(e) => setTitle(e.target.value)}
      />
      <TextAreaField
        label="Scope"
        hint={`${L.scopeMin}-${L.scopeMax} characters: what is in and out of this trial.`}
        value={scope}
        maxLength={L.scopeMax}
        counter={`${scope.length}/${L.scopeMax}`}
        error={fieldError(error, 'scope')}
        onChange={(e) => setScope(e.target.value)}
      />
      <TextAreaField
        label="Deliverables (one per line)"
        hint={`${L.itemsMin}-${L.itemsMax} items, up to ${L.itemMax} characters each.`}
        value={deliverables}
        error={fieldError(error, 'deliverables')}
        onChange={(e) => setDeliverables(e.target.value)}
      />
      <TextAreaField
        label="Measurable acceptance criteria (one per line)"
        hint="The founder reviews each criterion as met, partially met or not met."
        value={criteria}
        error={fieldError(error, 'criteria')}
        onChange={(e) => setCriteria(e.target.value)}
      />
      <div className="grid gap-5 sm:grid-cols-2">
        <TextField
          label="Expected effort (total hours)"
          hint={`Whole hours, ${L.hoursMin}-${L.hoursMax}. The cap is fixed by policy.`}
          type="number"
          min={L.hoursMin}
          max={L.hoursMax}
          step={1}
          value={hours}
          error={fieldError(error, 'expectedHours')}
          onChange={(e) => setHours(e.target.value)}
        />
        <TextField
          label="Deadline (your local time)"
          hint="Within 14 days. Approval does not extend it."
          type="datetime-local"
          value={deadline}
          error={fieldError(error, 'deadline')}
          onChange={(e) => setDeadline(e.target.value)}
        />
      </div>
      {/* A hairline above the group instead of a box (the form already sits in a card). */}
      <div className="border-t border-line pt-5">
        <fieldset className="flex min-w-0 flex-col gap-4">
          <legend className="mb-2 text-base font-semibold text-ink">Payment</legend>
          <div className="flex flex-col gap-1">
            <p className="text-sm text-ink">{SPRINT_PAID_NOTICE}</p>
            <p className="text-sm text-ink-muted">
              The brief promised: {compensationText(minimum)}.{' '}
              {minimum.type === 'paid'
                ? `The sprint can pay the same or more (at least ${formatBerry(floorBerry)}), never less.`
                : 'The sprint must still offer an amount in Berry.'}
            </p>
          </div>
          {fieldError(error, 'compensation.type') ? (
            <p className="text-sm font-medium text-danger">
              {fieldError(error, 'compensation.type')}
            </p>
          ) : null}
          <div className="grid gap-5 sm:grid-cols-2">
            <TextField
              label="Amount (Berry)"
              inputMode="numeric"
              pattern="[0-9]*"
              value={berry}
              hint={
                /^\d+$/.test(berry.trim()) && Number(berry) > 0
                  ? `${formatBerry(Number(berry))} = ₹${Number(berry).toLocaleString('en-IN')}, held from the founder’s wallet when the sprint starts.`
                  : '1 Berry = ₹1. Whole Berry only.'
              }
              error={amountError ?? fieldError(error, 'compensation.amountMinor')}
              onChange={(e) => {
                setBerry(e.target.value.trim());
                setAmountError(undefined);
              }}
            />
            <TextField
              label="Payment due (days after submission)"
              type="number"
              min={BRIEF_LIMITS.paymentDueDaysMin}
              max={BRIEF_LIMITS.paymentDueDaysMax}
              value={dueDays}
              hint="Informational: the held Berry is released through escrow."
              error={fieldError(error, 'compensation.paymentDueDays')}
              onChange={(e) => setDueDays(e.target.value)}
            />
            <div className="sm:col-span-2">
              <TextField
                label="Payment note"
                hint={
                  minimum.type === 'paid'
                    ? 'Copied from the brief and shown with the terms; the sprint itself is paid in Berry through escrow.'
                    : 'Shown with the terms. The sprint is paid in Berry through escrow.'
                }
                value={minimum.type === 'paid' ? minimum.methodNote : method}
                readOnly={minimum.type === 'paid'}
                maxLength={BRIEF_LIMITS.methodNoteMax}
                error={fieldError(error, 'compensation.methodNote')}
                onChange={(e) => setMethod(e.target.value)}
              />
            </div>
          </div>
        </fieldset>
      </div>
      <div className="flex flex-wrap gap-3">
        <Button type="submit" loading={pending}>
          {submitLabel}
        </Button>
        {onCancel ? (
          <Button variant="ghost" onClick={onCancel}>
            Discard changes
          </Button>
        ) : null}
      </div>
      <MutationError error={error} title="The proposal was not saved" />
    </form>
  );
}
