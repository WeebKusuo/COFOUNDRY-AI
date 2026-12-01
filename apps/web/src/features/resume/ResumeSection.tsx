import { useId, useRef, useState, type ReactNode } from 'react';
import { Download, FileText, ShieldCheck, Trash2, Upload } from 'lucide-react';
import {
  RESUME_LIMITS,
  RESUME_PROCESSING_NOTICE,
  formatBytes,
  type CandidateResumeData,
  type ResumeMetadata,
} from '@cofoundry/shared';
import { ApiError } from '../../lib/api/client';
import { cn } from '../../lib/cn';
import {
  buttonClasses,
  Alert,
  Badge,
  Button,
  Card,
  CardHeader,
  CheckboxField,
  ErrorState,
  LoadingState,
} from '../../components/ui';
import { RESUME_FILE_URL, useDeleteResume, useResume, useResumeText, useUploadResume } from './api';
import { formatDate } from '../briefs/status';
import { FormSection } from '../profile/FormLayout';

/**
 * Private resume management inside the candidate profile (Phase 4 amendment). The resume is
 * independent of the profile save: uploads, replacements and deletion take effect immediately.
 *
 * `layout="section"` renders it as one part of the profile editor (heading left, content right,
 * hairline separated); the default card suits pages built from cards, such as interview prep.
 */
export function ResumeSection({
  title = 'Resume',
  description = 'A private PDF used only to prepare interview questions about your projects and experience. AI interviews need one.',
  onChanged,
  layout = 'card',
}: {
  title?: ReactNode;
  description?: string;
  /** Called after a successful upload, replacement or deletion. */
  onChanged?: () => void;
  layout?: 'card' | 'section';
} = {}) {
  const query = useResume();
  const badge = (
    <Badge tone="info" icon={<ShieldCheck className="size-3.5" aria-hidden="true" />}>
      Private
    </Badge>
  );
  const body = query.isPending ? (
    <LoadingState label="Loading your resume" />
  ) : query.isError ? (
    <ErrorState
      error={query.error}
      onRetry={() => void query.refetch()}
      retrying={query.isFetching}
    />
  ) : (
    // Inside the profile form, "Save profile" stays the one primary action.
    <ResumeManager
      state={query.data}
      onChanged={onChanged}
      primary={layout === 'card'}
      boxed={layout === 'section'}
    />
  );
  if (layout === 'section') {
    return (
      <FormSection label="Resume" title={title} description={description} badge={badge}>
        {body}
      </FormSection>
    );
  }
  return (
    <Card as="section" aria-label="Resume">
      <CardHeader title={title} description={description} action={badge} />
      {body}
    </Card>
  );
}

function clientFileError(file: File): string | null {
  const isPdf = file.type === 'application/pdf' || /\.pdf$/i.test(file.name);
  if (!isPdf) return 'Choose a PDF file.';
  if (file.size === 0) return 'The file is empty.';
  if (file.size > RESUME_LIMITS.maxBytes) return 'Resumes can be at most 5 MB.';
  return null;
}

function ResumeManager({
  state,
  onChanged,
  primary,
  boxed,
}: {
  state: CandidateResumeData;
  onChanged: (() => void) | undefined;
  /** Whether "Upload resume" is the view's primary (coral) action. */
  primary: boolean;
  /** Bordered upload panel; off inside a Card, where a hairline separates it instead. */
  boxed: boolean;
}) {
  const upload = useUploadResume();
  const remove = useDeleteResume();
  const inputId = useId();
  const inputRef = useRef<HTMLInputElement>(null);
  const [file, setFile] = useState<File | null>(null);
  const [consent, setConsent] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<'uploaded' | 'deleted' | null>(null);
  const [replacing, setReplacing] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [showText, setShowText] = useState(false);

  const resume = state.resume;
  const choosing = !resume || replacing;

  const onUpload = async () => {
    setDone(null);
    if (!file) return setError('Choose a PDF file.');
    const fileError = clientFileError(file);
    if (fileError) return setError(fileError);
    if (!consent) return setError('Agree to the resume processing notice to upload.');
    setError(null);
    try {
      await upload.mutateAsync({ file, expectedVersion: state.currentVersion });
      setFile(null);
      setReplacing(false);
      setShowText(false);
      if (inputRef.current) inputRef.current.value = '';
      setDone('uploaded');
      onChanged?.();
    } catch (err) {
      setError(
        err instanceof ApiError
          ? (err.fieldErrors?.file?.[0] ?? err.fieldErrors?.consent?.[0] ?? err.message)
          : 'Uploading failed. Try again.',
      );
    }
  };

  const onDelete = async () => {
    setDone(null);
    setError(null);
    try {
      await remove.mutateAsync();
      setConfirmDelete(false);
      setShowText(false);
      setConsent(false);
      setDone('deleted');
      onChanged?.();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Deleting failed. Try again.');
    }
  };

  return (
    <div className="flex flex-col gap-5">
      {done === 'uploaded' ? <Alert tone="success" title="Resume saved" live /> : null}
      {done === 'deleted' ? (
        <Alert tone="success" title="Resume deleted" live>
          The file and its extracted text were removed, and your resume consent was withdrawn.
        </Alert>
      ) : null}
      {error ? <Alert tone="danger" title={error} live /> : null}

      {resume ? <ResumeDetails resume={resume} /> : null}
      {!resume ? (
        <p className="text-sm text-ink-muted">
          No resume uploaded yet. AI interviews prepare their questions from your resume, so you
          will need one before starting an interview.
        </p>
      ) : null}

      {choosing ? (
        <div
          className={cn(
            'flex flex-col gap-5',
            boxed ? 'rounded-lg border border-line p-4 sm:p-5' : 'border-t border-line pt-5',
          )}
        >
          <p className="max-w-prose text-sm text-ink">{RESUME_PROCESSING_NOTICE}</p>
          <CheckboxField
            label="I agree to the resume processing notice"
            checked={consent}
            onChange={(e) => setConsent(e.target.checked)}
          />
          <div className="flex flex-col gap-1.5">
            <label htmlFor={inputId} className="label-mono text-ink">
              {resume ? 'Replacement PDF' : 'Resume PDF'}
            </label>
            <input
              ref={inputRef}
              id={inputId}
              type="file"
              accept="application/pdf,.pdf"
              aria-describedby={`${inputId}-hint`}
              className="block w-full max-w-md text-sm text-ink-muted file:mr-3 file:h-8 file:cursor-pointer file:rounded-sm file:border file:border-line file:bg-surface file:px-3 file:font-sans file:text-[0.8125rem] file:font-semibold file:text-ink file:transition-colors hover:file:border-line-strong hover:file:bg-surface-raised"
              onChange={(e) => {
                setFile(e.target.files?.[0] ?? null);
                setError(null);
              }}
            />
            <p id={`${inputId}-hint`} className="text-sm text-ink-muted">
              PDF only, up to 5 MB. Password-protected PDFs can’t be read. The first{' '}
              {RESUME_LIMITS.maxPages} pages are used.
            </p>
          </div>
          <div className="flex flex-wrap gap-3">
            <Button
              variant={primary ? 'primary' : 'secondary'}
              icon={<Upload className="size-4" aria-hidden="true" />}
              loading={upload.isPending}
              disabled={!file || !consent}
              onClick={() => void onUpload()}
            >
              {resume ? 'Replace resume' : 'Upload resume'}
            </Button>
            {replacing ? (
              <Button variant="ghost" onClick={() => setReplacing(false)}>
                Cancel
              </Button>
            ) : null}
          </div>
        </div>
      ) : null}

      {resume && !replacing ? (
        <div className="flex flex-wrap gap-2">
          <a href={RESUME_FILE_URL} download className={buttonClasses('secondary', 'sm')}>
            <Download className="size-4" aria-hidden="true" /> Download
          </a>
          <Button
            variant="secondary"
            size="sm"
            icon={<FileText className="size-4" aria-hidden="true" />}
            aria-expanded={showText}
            onClick={() => setShowText((v) => !v)}
          >
            {showText ? 'Hide extracted text' : 'View extracted text'}
          </Button>
          <Button variant="secondary" size="sm" onClick={() => setReplacing(true)}>
            Replace
          </Button>
          <Button
            variant="ghost"
            size="sm"
            icon={<Trash2 className="size-4" aria-hidden="true" />}
            onClick={() => setConfirmDelete(true)}
          >
            Delete
          </Button>
        </div>
      ) : null}

      {confirmDelete ? (
        <Alert
          tone="caution"
          title="Delete your resume?"
          action={
            <div className="flex flex-wrap gap-2">
              <Button
                size="sm"
                variant="danger"
                loading={remove.isPending}
                onClick={() => void onDelete()}
              >
                Delete resume
              </Button>
              <Button size="sm" variant="ghost" onClick={() => setConfirmDelete(false)}>
                Keep it
              </Button>
            </div>
          }
        >
          The file and its extracted text are removed now. You will need to upload a resume again
          before your next interview.
        </Alert>
      ) : null}

      {showText && resume ? <ExtractedText /> : null}
    </div>
  );
}

/** A label/value row of the resume details. */
const ROW = 'grid gap-1 py-2.5 sm:grid-cols-[9rem_minmax(0,1fr)] sm:items-center sm:gap-6';

function ResumeDetails({ resume }: { resume: ResumeMetadata }) {
  const x = resume.extraction;
  return (
    <div className="flex flex-col gap-4">
      <dl className="divide-y divide-line border-y border-line text-sm">
        <div className={ROW}>
          <dt className="text-ink-muted">File</dt>
          <dd className="break-all text-ink">{resume.filename}</dd>
        </div>
        <div className={ROW}>
          <dt className="text-ink-muted">Size and pages</dt>
          <dd className="text-ink">
            {formatBytes(resume.sizeBytes)} · {x.pageCount} {x.pageCount === 1 ? 'page' : 'pages'}
          </dd>
        </div>
        <div className={ROW}>
          <dt className="text-ink-muted">Uploaded</dt>
          <dd className="text-ink">
            <span className="tabular font-mono text-xs">{formatDate(resume.uploadedAt)}</span> ·
            version {resume.version}
          </dd>
        </div>
        <div className={ROW}>
          <dt className="text-ink-muted">Text extraction</dt>
          <dd className="flex flex-wrap items-center gap-2 text-ink-muted">
            <Badge tone={x.status === 'succeeded' ? 'success' : 'caution'}>
              {x.status === 'succeeded' ? 'Text extracted' : 'No text found'}
            </Badge>
            {x.status === 'succeeded' ? `${x.textChars.toLocaleString()} characters` : null}
          </dd>
        </div>
      </dl>
      {x.status === 'no_text' ? (
        <Alert tone="caution" title="This PDF has no readable text">
          It may be a scanned image. Resume-based questions won’t be available; interviews will use
          your profile. Upload a text-based PDF to change that.
        </Alert>
      ) : null}
      {x.truncated ? (
        <p className="text-sm text-ink-muted">
          Only the first {x.pagesProcessed} pages or {RESUME_LIMITS.maxTextChars.toLocaleString()}{' '}
          characters were used.
        </p>
      ) : null}
    </div>
  );
}

function ExtractedText() {
  const text = useResumeText(true);
  if (text.isPending) return <LoadingState label="Loading extracted text" />;
  if (text.isError) return <ErrorState error={text.error} onRetry={() => void text.refetch()} />;
  const r = text.data.redactions;
  return (
    <section aria-label="Extracted text" className="flex flex-col gap-2">
      <p className="text-sm text-ink-muted">
        This is the text an interview service would receive, after removing {r.emails} email
        {r.emails === 1 ? '' : 's'}, {r.phones} phone number{r.phones === 1 ? '' : 's'} and {r.urls}{' '}
        link{r.urls === 1 ? '' : 's'}. Founders never see it.
      </p>
      <pre className="max-h-80 max-w-3xl overflow-auto rounded-lg border border-line bg-surface-sunk p-4 font-sans text-sm leading-relaxed whitespace-pre-wrap text-ink">
        {text.data.redactedText || '(no text)'}
      </pre>
    </section>
  );
}
