import { useRef, useState } from 'react';
import type { FormEvent } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import {
  PAYOUT_LIMITS as L,
  formatBerry,
  isValidAccountNumber,
  isValidIfsc,
  isValidVpa,
  type PayoutAccountType,
  type PayoutAccountView,
  type WalletView,
  type WithdrawalView,
} from '@cofoundry/shared';
import { Alert, Badge, Button, QueryState, TextField, type BadgeTone } from '../../components/ui';
import { BerryAmount } from '../../components/brand/Berry';
import { ApiError, newIdempotencyKey } from '../../lib/api/client';
import { cn } from '../../lib/cn';
import { formatDate } from '../briefs/status';
import { MutationError, fieldError } from '../collaboration/parts';
import { PasswordField } from '../auth/AuthLayout';
import {
  requestWithdrawal,
  savePayoutAccount,
  usePayoutAccount,
  useRecheckPayoutAccount,
  useRemovePayoutAccount,
  useWithdrawals,
  walletKeys,
} from './api';
import { Panel, SectionHeading } from './layout';

const PAYOUT_STATUS: Record<PayoutAccountView['status'], { label: string; tone: BadgeTone }> = {
  pending_verification: { label: 'Being verified', tone: 'caution' },
  verified: { label: 'Verified', tone: 'success' },
  failed: { label: 'Verification failed', tone: 'danger' },
};

/** Contributor payout details. Only the masked `display` is ever shown after saving. */
export function PayoutDetails() {
  const query = usePayoutAccount();
  const remove = useRemovePayoutAccount();
  const [editing, setEditing] = useState(false);
  return (
    <Panel
      labelledBy="payout-heading"
      heading={
        <SectionHeading
          id="payout-heading"
          title="Payout details"
          description="Where your earnings go when you withdraw. The details are sent to Razorpay to verify them with your bank. CoFoundry doesn’t store your full account number or UPI id — only a masked version (and the IFSC) — so you’ll only ever see them masked."
        />
      }
    >
      <QueryState query={query} loadingLabel="Loading payout details">
        {(account) =>
          account && !editing ? (
            <div className="flex flex-col gap-5">
              <div className="border-b border-line pb-4">
                <p className="flex flex-wrap items-center gap-2 font-medium text-ink">
                  {account.type === 'vpa' ? 'UPI' : 'Bank account'} · {account.display}
                  <Badge tone={PAYOUT_STATUS[account.status].tone}>
                    {PAYOUT_STATUS[account.status].label}
                  </Badge>
                </p>
                <p className="mt-1 text-sm text-ink-muted">
                  {account.holderName}
                  {account.ifsc ? ` · IFSC ${account.ifsc}` : ''}
                  {account.registeredName ? ` · bank name: ${account.registeredName}` : ''} · added{' '}
                  {formatDate(account.createdAt)}
                </p>
              </div>
              {account.status === 'pending_verification' ? (
                <VerificationPending account={account} />
              ) : null}
              <div className="flex flex-wrap gap-3">
                <Button variant="secondary" onClick={() => setEditing(true)}>
                  Replace payout details
                </Button>
                <Button variant="ghost" loading={remove.isPending} onClick={() => remove.mutate()}>
                  Remove
                </Button>
              </div>
              <MutationError error={remove.error} title="Could not remove the payout details" />
            </div>
          ) : (
            <PayoutForm
              onSaved={() => setEditing(false)}
              onCancel={account ? () => setEditing(false) : undefined}
            />
          )
        }
      </QueryState>
    </Panel>
  );
}

/**
 * Details still being verified by RazorpayX: when it was last asked, and a "Re-check" when the
 * server says asking again can help (`canRecheck`).
 */
function VerificationPending({ account }: { account: PayoutAccountView }) {
  const recheck = useRecheckPayoutAccount();
  const checkedAt = account.verificationCheckedAt ?? null;
  return (
    <div className="flex flex-col gap-3">
      <p className="text-sm text-ink-muted">
        RazorpayX is verifying these details with your bank, and CoFoundry asks again automatically
        for a while.{' '}
        {checkedAt
          ? `Last checked with RazorpayX: ${formatDate(checkedAt)}.`
          : 'Not checked with RazorpayX yet.'}{' '}
        On a test server (RazorpayX test mode) payout details can’t be verified, so they stay “Being
        verified”.
      </p>
      {account.canRecheck ? (
        <div>
          <Button variant="secondary" loading={recheck.isPending} onClick={() => recheck.mutate()}>
            Re-check
          </Button>
        </div>
      ) : null}
      {recheck.isSuccess && recheck.data.status === 'pending_verification' ? (
        <p role="status" className="text-sm text-ink">
          Still being verified. We asked RazorpayX again
          {recheck.data.verificationCheckedAt
            ? ` (${formatDate(recheck.data.verificationCheckedAt)})`
            : ''}
          .
        </p>
      ) : null}
      <MutationError error={recheck.error} title="Could not re-check the payout details" />
    </div>
  );
}

interface PayoutErrors {
  holderName?: string | undefined;
  accountNumber?: string | undefined;
  ifsc?: string | undefined;
  vpa?: string | undefined;
  password?: string | undefined;
}

function PayoutForm({ onSaved, onCancel }: { onSaved: () => void; onCancel?: () => void }) {
  const qc = useQueryClient();
  const [type, setType] = useState<PayoutAccountType>('vpa');
  const [holderName, setHolderName] = useState('');
  const [accountNumber, setAccountNumber] = useState('');
  const [ifsc, setIfsc] = useState('');
  const [vpa, setVpa] = useState('');
  const [password, setPassword] = useState('');
  const [errors, setErrors] = useState<PayoutErrors>({});
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);

  const clearSensitive = () => {
    setAccountNumber('');
    setVpa('');
    setPassword('');
  };

  const onSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setFailure(null);
    const name = holderName.trim();
    const errs: PayoutErrors = {
      holderName:
        name.length < L.holderNameMin || name.length > L.holderNameMax
          ? 'Enter the name on the account.'
          : undefined,
      password: password ? undefined : 'Enter your password to confirm.',
    };
    if (type === 'bank_account') {
      errs.accountNumber = isValidAccountNumber(accountNumber)
        ? undefined
        : 'Enter the account number: 9 to 18 digits.';
      errs.ifsc = isValidIfsc(ifsc) ? undefined : 'Enter an 11-character IFSC like HDFC0001234.';
    } else {
      errs.vpa = isValidVpa(vpa) ? undefined : 'Enter a UPI id like name@bank.';
    }
    setErrors(errs);
    if (Object.values(errs).some(Boolean)) return;
    setBusy(true);
    try {
      const saved = await savePayoutAccount(
        type === 'bank_account'
          ? {
              type,
              holderName: name,
              accountNumber: accountNumber.replace(/ /g, ''),
              ifsc: ifsc.trim().toUpperCase(),
              password,
            }
          : { type, holderName: name, vpa: vpa.trim(), password },
      );
      clearSensitive();
      qc.setQueryData(walletKeys.payout, saved);
      onSaved();
    } catch (err) {
      setPassword('');
      setErrors({
        holderName: fieldError(err, 'holderName'),
        accountNumber: fieldError(err, 'accountNumber'),
        ifsc: fieldError(err, 'ifsc'),
        vpa: fieldError(err, 'vpa'),
        password: fieldError(err, 'password'),
      });
      setFailure(
        err instanceof ApiError
          ? err.code === 'VALIDATION_FAILED'
            ? 'Check the highlighted fields.'
            : err.message
          : 'Saving failed. Try again.',
      );
    } finally {
      setBusy(false);
    }
  };

  return (
    <form noValidate onSubmit={onSubmit} className="flex max-w-md flex-col gap-5">
      {/* One choice, labelled like the text fields below it (as the shared ChipGroup does). */}
      <fieldset className="flex flex-col gap-1.5">
        <legend className="label-mono mb-1.5 text-ink">Pay me by</legend>
        <div className="inline-flex w-fit rounded-sm border border-line-strong bg-surface-sunk p-0.5">
          {(
            [
              ['vpa', 'UPI'],
              ['bank_account', 'Bank account'],
            ] as const
          ).map(([value, label]) => (
            <label
              key={value}
              className={cn(
                'cursor-pointer rounded-sm px-3 py-1.5 text-sm font-medium transition-colors',
                'has-[:focus-visible]:outline has-[:focus-visible]:outline-3 has-[:focus-visible]:outline-offset-1 has-[:focus-visible]:outline-focus',
                // Selected is a coral tint (as in the shared ChipGroup), not a solid fill that
                // would compete with the page's one primary button.
                type === value
                  ? 'bg-brand-soft text-ink'
                  : 'text-ink-muted hover:bg-surface-raised hover:text-ink',
              )}
            >
              <input
                type="radio"
                name="payout-type"
                value={value}
                checked={type === value}
                onChange={() => {
                  setType(value);
                  setErrors({});
                }}
                className="sr-only"
              />
              {label}
            </label>
          ))}
        </div>
      </fieldset>
      <TextField
        label="Account holder name"
        autoComplete="name"
        required
        maxLength={L.holderNameMax}
        value={holderName}
        error={errors.holderName}
        onChange={(e) => setHolderName(e.target.value)}
      />
      {type === 'bank_account' ? (
        <>
          <TextField
            label="Account number"
            inputMode="numeric"
            autoComplete="off"
            required
            maxLength={L.accountNumberMax}
            value={accountNumber}
            error={errors.accountNumber}
            hint="9 to 18 digits."
            onChange={(e) => setAccountNumber(e.target.value)}
          />
          <TextField
            label="IFSC"
            autoComplete="off"
            spellCheck={false}
            required
            maxLength={L.ifscLength}
            value={ifsc}
            error={errors.ifsc}
            hint="11 characters, printed on your cheque book or passbook."
            onChange={(e) => setIfsc(e.target.value.toUpperCase())}
          />
        </>
      ) : (
        <TextField
          label="UPI id"
          autoComplete="off"
          spellCheck={false}
          required
          maxLength={L.vpaMax}
          value={vpa}
          error={errors.vpa}
          hint="Like name@okaxis — the part after @ is your UPI app’s handle."
          onChange={(e) => setVpa(e.target.value)}
        />
      )}
      <PasswordField
        label="Your CoFoundry password"
        name="password"
        autoComplete="current-password"
        value={password}
        error={errors.password}
        hint="Required to change where money is sent."
        onChange={setPassword}
      />
      {failure ? <Alert tone="danger" title={failure} live /> : null}
      <div className="flex flex-wrap gap-3">
        {/* Secondary: "Withdraw" below is the candidate wallet's one primary action. */}
        <Button type="submit" variant="secondary" loading={busy}>
          Save payout details
        </Button>
        {onCancel ? (
          <Button
            variant="ghost"
            onClick={() => {
              clearSensitive();
              onCancel();
            }}
          >
            Cancel
          </Button>
        ) : null}
      </div>
    </form>
  );
}

const WITHDRAWAL_STATUS: Record<WithdrawalView['status'], { label: string; tone: BadgeTone }> = {
  processing: { label: 'Processing', tone: 'info' },
  processed: { label: 'Paid out', tone: 'success' },
  failed: { label: 'Failed — Berry returned', tone: 'danger' },
  reversed: { label: 'Returned by the bank — Berry back', tone: 'caution' },
};

/**
 * Withdrawals refused before anything was reserved: payouts can't be sent right now (503) or
 * withdrawals are switched off (403). The Berry never left the earnings.
 */
function isWithdrawalUnavailable(err: unknown): boolean {
  return (
    err instanceof ApiError && (err.code === 'SERVICE_UNAVAILABLE' || err.code === 'FORBIDDEN')
  );
}

/** Contributor withdrawals; says plainly when they are not available yet. */
export function Withdrawals({ w }: { w: WalletView }) {
  return (
    <Panel
      labelledBy="withdraw-heading"
      heading={
        <SectionHeading
          id="withdraw-heading"
          title="Withdrawals"
          description="Move your earnings to your bank account or UPI."
        />
      }
    >
      {w.withdrawalsEnabled ? (
        <WithdrawForm w={w} />
      ) : (
        <Alert tone="info" title="Withdrawals are not available yet">
          Your earnings ({formatBerry(w.earnings)}) stay safe in your wallet. Add your payout
          details now; you’ll be able to withdraw as soon as withdrawals open.
        </Alert>
      )}
      <WithdrawalList />
    </Panel>
  );
}

function WithdrawForm({ w }: { w: WalletView }) {
  const qc = useQueryClient();
  const [amount, setAmount] = useState('');
  const [password, setPassword] = useState('');
  const [errors, setErrors] = useState<{ amount?: string; password?: string }>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [done, setDone] = useState<WithdrawalView | null>(null);
  // One key per withdrawal attempt, kept for a retry of the same amount.
  const keyRef = useRef<{ key: string; amount: number } | null>(null);

  const onSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setError(null);
    setDone(null);
    const value = Number(amount);
    const errs = {
      amount:
        !/^\d+$/.test(amount) || value < 1
          ? 'Enter a whole number of Berry.'
          : value > w.withdrawable
            ? `You can withdraw at most ${formatBerry(w.withdrawable)}.`
            : undefined,
      password: password ? undefined : 'Enter your password to confirm.',
    };
    setErrors(errs);
    if (errs.amount || errs.password) return;
    if (keyRef.current?.amount !== value)
      keyRef.current = { key: newIdempotencyKey(), amount: value };
    setBusy(true);
    try {
      const result = await requestWithdrawal({ amountBerry: value, password }, keyRef.current.key);
      keyRef.current = null;
      setAmount('');
      setDone(result);
      void qc.invalidateQueries({ queryKey: walletKeys.all });
    } catch (err) {
      setErrors({ amount: fieldError(err, 'amountBerry'), password: fieldError(err, 'password') });
      setError(err);
      // Refused before reserving anything: re-read the balances and the withdrawals flag.
      if (isWithdrawalUnavailable(err)) void qc.invalidateQueries({ queryKey: walletKeys.all });
    } finally {
      setPassword('');
      setBusy(false);
    }
  };

  return (
    <form noValidate onSubmit={onSubmit} className="flex max-w-md flex-col gap-5">
      <p className="flex flex-wrap items-center gap-x-2 gap-y-1 text-sm text-ink-muted">
        Available to withdraw:{' '}
        <strong className="font-medium">
          <BerryAmount amount={w.withdrawable} className="text-base" />
        </strong>
      </p>
      <TextField
        label="Berry to withdraw"
        inputMode="numeric"
        pattern="[0-9]*"
        required
        value={amount}
        error={errors.amount}
        onChange={(e) => setAmount(e.target.value.trim())}
      />
      <PasswordField
        label="Your CoFoundry password"
        name="withdraw-password"
        autoComplete="current-password"
        value={password}
        error={errors.password}
        onChange={setPassword}
      />
      {done ? (
        <Alert tone="success" title={`Withdrawal of ${formatBerry(done.amountBerry)} started`} live>
          Bank transfers usually arrive within a working day.
        </Alert>
      ) : null}
      {isWithdrawalUnavailable(error) ? (
        <Alert tone="info" title="Withdrawals are not available right now" live>
          Nothing was taken from your earnings: your Berry stays in your wallet. Try again later.
        </Alert>
      ) : !errors.amount && !errors.password ? (
        <MutationError error={error} title="Could not start the withdrawal" />
      ) : null}
      <div>
        {/* Coral only while there is something to withdraw; a disabled coral button is noise. */}
        <Button
          type="submit"
          variant={w.withdrawable < 1 ? 'secondary' : 'primary'}
          loading={busy}
          disabled={w.withdrawable < 1}
        >
          Withdraw
        </Button>
      </div>
    </form>
  );
}

function WithdrawalList() {
  const query = useWithdrawals();
  return (
    <div>
      <QueryState
        query={query}
        loadingLabel="Loading withdrawals"
        isEmpty={(d) => d.length === 0}
        empty={
          <p className="border-t border-line pt-4 text-sm text-ink-muted">No withdrawals yet.</p>
        }
      >
        {(items) => (
          <>
            <ul className="divide-y divide-line border-y border-line">
              {items.map((d) => (
                <li
                  key={d.id}
                  className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 py-3"
                >
                  <span className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
                    <BerryAmount amount={d.amountBerry} />
                    <span className="tabular font-mono text-xs text-ink-faint">
                      {formatDate(d.createdAt)}
                    </span>
                  </span>
                  <span className="flex min-w-0 flex-wrap items-center gap-2">
                    <Badge tone={WITHDRAWAL_STATUS[d.status].tone}>
                      {WITHDRAWAL_STATUS[d.status].label}
                    </Badge>
                    {d.failureReason ? (
                      <span className="text-sm text-ink-muted">{d.failureReason}</span>
                    ) : d.status === 'reversed' ? (
                      <span className="text-sm text-ink-muted">
                        The bank sent it back after it was paid out; the Berry is in your earnings
                        again.
                      </span>
                    ) : null}
                  </span>
                </li>
              ))}
            </ul>
            <p className="mt-3 text-sm text-ink-muted">
              A bank can still return a payout marked “Paid out”. If that happens it shows as
              “Returned by the bank” and the Berry goes back to your earnings.
            </p>
          </>
        )}
      </QueryState>
    </div>
  );
}
