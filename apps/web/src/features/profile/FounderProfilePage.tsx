import { useState } from 'react';
import type { FormEvent } from 'react';
import { PROFILE_LIMITS as L, checkHttpsUrl, type FounderProfileData } from '@cofoundry/shared';
import { ApiError } from '../../lib/api/client';
import {
  Alert,
  Button,
  ErrorState,
  ExternalLink,
  LoadingState,
  PageHeader,
  TextAreaField,
  TextField,
} from '../../components/ui';
import { useFounderProfile, useSaveFounderProfile } from './api';
import { FormSection } from './FormLayout';

export function FounderProfilePage() {
  const [generation, setGeneration] = useState(0);
  const query = useFounderProfile();
  if (query.isPending) return <LoadingState label="Loading your profile" />;
  if (query.isError) {
    return (
      <ErrorState
        error={query.error}
        onRetry={() => void query.refetch()}
        retrying={query.isFetching}
      />
    );
  }
  // Re-key only on an explicit reload, so a successful save keeps its confirmation on screen.
  const reload = async () => {
    await query.refetch();
    setGeneration((g) => g + 1);
  };
  return (
    <FounderProfileEditor key={generation} profile={query.data} onReload={() => void reload()} />
  );
}

const count = (s: string) => Array.from(s).length;

/**
 * Founder profile (Section 14): bio and an optional company link. Terms completeness and the
 * completed-trials count are computed from briefs and sprints, never typed in.
 */
function FounderProfileEditor({
  profile,
  onReload,
}: {
  profile: FounderProfileData;
  onReload: () => void;
}) {
  const save = useSaveFounderProfile();
  const [bio, setBio] = useState(profile.bio);
  const [companyUrl, setCompanyUrl] = useState(profile.companyUrl ?? '');
  const [errors, setErrors] = useState<Record<string, string[]>>({});
  const [status, setStatus] = useState<'idle' | 'saved' | 'conflict' | 'failed'>('idle');
  const [failure, setFailure] = useState('');

  const dirty = bio !== profile.bio || companyUrl.trim() !== (profile.companyUrl ?? '');

  const onSubmit = async (event: FormEvent) => {
    event.preventDefault();
    const local: Record<string, string[]> = {};
    if (count(bio.trim()) > L.bioMax)
      local['body.bio'] = [`Bio can be at most ${L.bioMax} characters.`];
    const url = companyUrl.trim();
    if (url && !checkHttpsUrl(url).ok)
      local['body.companyUrl'] = ['Enter a public link starting with https://.'];
    setErrors(local);
    if (Object.keys(local).length > 0) return;
    try {
      await save.mutateAsync({ expectedRevision: profile.revision, bio, companyUrl: url || null });
      setStatus('saved');
    } catch (err) {
      if (err instanceof ApiError && err.code === 'VALIDATION_FAILED')
        setErrors(err.fieldErrors ?? {});
      else if (err instanceof ApiError && err.code === 'VERSION_CONFLICT') setStatus('conflict');
      else {
        setFailure(err instanceof ApiError ? err.message : 'Saving failed. Try again.');
        setStatus('failed');
      }
    }
  };

  return (
    <form noValidate onSubmit={onSubmit}>
      <PageHeader
        title="Founder profile"
        description={
          <>
            Candidates see this next to your briefs. Links are labelled self-reported; CoFoundry
            does not verify founders.
          </>
        }
      />

      <div className="flex flex-col gap-3 [&:not(:empty)]:mb-8">
        {status === 'saved' ? <Alert tone="success" title="Profile saved" live /> : null}
        {status === 'failed' ? <Alert tone="danger" title={failure} live /> : null}
        {status === 'conflict' ? (
          <Alert
            tone="caution"
            title="Your profile changed somewhere else"
            live
            action={
              <Button variant="secondary" size="sm" onClick={onReload}>
                Load the latest version
              </Button>
            }
          />
        ) : null}
      </div>

      <div className="divide-y divide-line border-b border-line">
        <FormSection label="About you" description="Who you are and what you are building.">
          <TextAreaField
            label="Bio"
            value={bio}
            counter={`${count(bio)}/${L.bioMax}`}
            error={errors['body.bio']}
            onChange={(e) => {
              setBio(e.target.value);
              setStatus('idle');
            }}
          />
          <TextField
            label="Company link (optional)"
            type="url"
            inputMode="url"
            placeholder="https://"
            value={companyUrl}
            hint="Shown as a self-reported link."
            error={errors['body.companyUrl']}
            onChange={(e) => {
              setCompanyUrl(e.target.value);
              setStatus('idle');
            }}
          />
          {profile.companyUrl ? (
            <div className="text-sm">
              <span className="text-ink-muted">Saved link: </span>
              <ExternalLink url={profile.companyUrl} />
            </div>
          ) : null}
        </FormSection>

        <FormSection
          label="Shown to candidates"
          description="Calculated by CoFoundry from your briefs and trials. You can’t edit these."
        >
          <dl className="divide-y divide-line border-y border-line">
            <div className="flex flex-col gap-1 py-3.5 sm:flex-row sm:items-baseline sm:justify-between sm:gap-6">
              <dt className="text-[0.9375rem] text-ink">Brief terms completeness</dt>
              <dd className="text-sm text-ink-muted">Shown once you publish a brief.</dd>
            </div>
            <div className="flex flex-col gap-1 py-3.5 sm:flex-row sm:items-baseline sm:justify-between sm:gap-6">
              <dt className="text-[0.9375rem] text-ink">Completed trials</dt>
              <dd className="text-sm text-ink-muted">Counted once trial sprints are available.</dd>
            </div>
          </dl>
        </FormSection>
      </div>

      <div className="flex flex-wrap items-center gap-3 pt-6 xl:pl-[18rem]">
        <Button type="submit" loading={save.isPending} disabled={!dirty && profile.revision > 0}>
          Save profile
        </Button>
        <span role="status" className="text-sm text-ink-muted">
          {dirty
            ? 'Unsaved changes'
            : profile.revision === 0
              ? 'Not saved yet'
              : `Saved, revision ${profile.revision}`}
        </span>
      </div>
    </form>
  );
}
