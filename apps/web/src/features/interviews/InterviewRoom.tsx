import { useCallback, useEffect, useId, useMemo, useRef, useState } from 'react';
import { Link, useParams } from 'react-router';
import {
  CircleStop,
  Keyboard,
  Mic,
  RefreshCw,
  SkipForward,
  Volume2,
  Wifi,
  WifiOff,
} from 'lucide-react';
import {
  INTERVIEW_LIMITS,
  LIVE_STATUSES,
  QUESTION_TYPE_LABELS,
  TURN_INTENT_LABELS,
  type InterviewSessionView,
  type TurnView,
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
} from '../../components/ui';
import { ApiError } from '../../lib/api/client';
import { fetchSpeech, roomClientId, useHeartbeat, useInterview, useInterviewActions } from './api';
import { micProblem, recordAnswer, useMicrophone } from './audio';
import { CameraSelfView } from './camera';
import { CodingRound } from './CodingRound';
import { InterviewerAvatar, type RoomActivity } from './InterviewerAvatar';
import { speakLine, speechPlayer, stopVoices, voiceLevel } from './player';
import { formatClock } from './status';

function useOnline() {
  const [online, setOnline] = useState(() => navigator.onLine);
  useEffect(() => {
    const on = () => setOnline(true);
    const off = () => setOnline(false);
    window.addEventListener('online', on);
    window.addEventListener('offline', off);
    return () => {
      window.removeEventListener('online', on);
      window.removeEventListener('offline', off);
    };
  }, []);
  return online;
}

/** Remaining time from server deadlines, corrected for the client clock offset. */
function useCountdown(deadline: string | null, serverNow: string) {
  const offset = useMemo(() => new Date(serverNow).getTime() - Date.now(), [serverNow]);
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const t = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(t);
  }, []);
  return deadline ? new Date(deadline).getTime() - (now + offset) : null;
}

function Transcript({ turns }: { turns: TurnView[] }) {
  return (
    <section
      aria-labelledby="transcript-heading"
      className="flex flex-col gap-3 border-t border-line pt-6"
    >
      <h2 id="transcript-heading" className="text-lg font-semibold text-ink">
        Transcript
      </h2>
      <ol
        className="flex max-h-[28rem] flex-col divide-y divide-line overflow-y-auto pr-1"
        aria-live="polite"
      >
        {turns.map((t) => (
          <li key={t.index} className="flex flex-col gap-1.5 py-3 first:pt-0">
            <p className="text-sm">
              <span className="font-semibold text-ink">Interviewer: </span>
              <span className="text-ink">{t.prompt}</span>
            </p>
            {t.answer ? (
              <p className="text-sm text-ink-muted">
                <span className="font-semibold text-ink">You: </span>
                {t.answer.skipped ? <em>Skipped</em> : t.answer.text}
              </p>
            ) : null}
          </li>
        ))}
      </ol>
    </section>
  );
}

type RecordingProblemKind = 'refused' | 'too_long' | 'unavailable' | 'limit' | 'other';

interface RecordingProblem {
  kind: RecordingProblemKind;
  message: string;
  /** Recording attempts used for the question before the failed upload. */
  usedBefore: number;
}

/**
 * Sorts an upload failure into what the candidate can do next. The API answers 422 when it
 * refuses the recording (unreadable or unsupported audio, or too long), 503 when transcription is
 * unavailable, and 409 once the per-question recordings are used up. The speech service's own
 * reason is not passed through; the API message is shown as is.
 */
function recordingProblemOf(err: unknown, usedBefore: number): RecordingProblem {
  if (!(err instanceof ApiError)) {
    return {
      kind: 'other',
      message: 'Transcription failed. Try again or type your answer.',
      usedBefore,
    };
  }
  const kind: RecordingProblemKind =
    err.status === 503 || err.code === 'SERVICE_UNAVAILABLE'
      ? 'unavailable'
      : err.code === 'VALIDATION_FAILED'
        ? /at most [\d.]+ minutes?/i.test(err.message)
          ? 'too_long'
          : 'refused'
        : err.code === 'INVALID_STATE' && /record at most \d+ times/i.test(err.message)
          ? 'limit'
          : 'other';
  return { kind, message: err.message, usedBefore };
}

const RECORDING_PROBLEM_TITLES: Record<RecordingProblemKind, string> = {
  refused: 'This recording could not be read',
  too_long: 'This recording is too long',
  unavailable: 'Transcription is unavailable right now',
  limit: 'No recordings left for this question',
  other: 'The recording was not transcribed',
};

function RecordingProblemAlert({
  problem,
  used,
  hasDraft,
  typed,
  onType,
}: {
  problem: RecordingProblem;
  /** Attempts used for this question now (re-read from the server after the failure). */
  used: number;
  hasDraft: boolean;
  typed: boolean;
  onType: () => void;
}) {
  const max = INTERVIEW_LIMITS.maxRecordingsPerTurn;
  const left = Math.max(0, max - used);
  const counted = used > problem.usedBefore;
  const leftText =
    left === 0
      ? 'You have no recordings left for this question.'
      : `You have ${left} of ${max} recordings left for this question.`;
  const fallback = hasDraft
    ? 'You can still correct the transcript above and submit it.'
    : typed
      ? 'The answer box is open for typing; “Answer by voice” tries the microphone again.'
      : 'Typing your answer works just as well.';
  let detail = '';
  if (problem.kind === 'unavailable') {
    detail = counted
      ? `This attempt counted toward your ${max} recordings. ${leftText}`
      : `This attempt was not counted, but if transcription fails again on this question, that attempt may count toward your ${max} recordings.`;
  } else if (problem.kind !== 'limit') {
    detail = counted ? `This attempt counted toward your ${max} recordings. ${leftText}` : leftText;
  }
  return (
    <Alert
      tone={problem.kind === 'other' ? 'danger' : 'caution'}
      title={RECORDING_PROBLEM_TITLES[problem.kind]}
      live
      action={
        !typed && !hasDraft ? (
          <Button
            variant="secondary"
            size="sm"
            icon={<Keyboard className="size-4" aria-hidden="true" />}
            onClick={onType}
          >
            Type your answer instead
          </Button>
        ) : null
      }
    >
      <p>{problem.message}</p>
      {detail ? <p className="mt-1">{detail}</p> : null}
      <p className="mt-1">{fallback}</p>
    </Alert>
  );
}

function Room({ view }: { view: InterviewSessionView }) {
  const clientId = roomClientId(view.id);
  const actions = useInterviewActions(view.id, clientId);
  const heartbeat = useHeartbeat();
  const mic = useMicrophone();
  const online = useOnline();
  const [entered, setEntered] = useState(false);
  const [speaking, setSpeaking] = useState(false);
  const [recording, setRecording] = useState<{ stop: () => void } | null>(null);
  const [typed, setTyped] = useState(view.consent?.items.speech_transcription !== true);
  const [text, setText] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [recordingProblem, setRecordingProblem] = useState<RecordingProblem | null>(null);
  const [confirmFinish, setConfirmFinish] = useState(false);
  const spoken = useRef(new Set<number>());
  // "Type your answer instead" removes itself, so focus moves to the answer box it opens.
  const answerId = useId();
  const focusAnswer = useRef(false);
  useEffect(() => {
    if (!typed || !focusAnswer.current) return;
    focusAnswer.current = false;
    document.getElementById(answerId)?.focus();
  }, [typed, answerId]);

  const voiceConsent = view.consent?.items.speech_transcription === true;
  const voiceAllowed = voiceConsent && view.readiness?.speechToText.available === true;
  const ttsAvailable = view.readiness?.textToSpeech.available === true;
  const mp = micProblem(mic.state);
  const current =
    view.currentTurnIndex !== null
      ? (view.turns.find((t) => t.index === view.currentTurnIndex) ?? null)
      : null;
  const remaining = useCountdown(view.conversationDeadline, view.serverNow);
  // Attempts used for this question, refused ones included (the draft only counts successes).
  const recordingsUsed = current?.recordingsUsed ?? current?.draft?.recordingsUsed ?? 0;
  const recordingsLeft = Math.max(0, INTERVIEW_LIMITS.maxRecordingsPerTurn - recordingsUsed);
  const thinking =
    view.generation.status === 'running' || actions.upload.isPending || actions.answer.isPending;

  // Keep this window marked as the connected one, only while the interview is live: on the
  // submitted or ended screen a running timer would never stop. The heartbeat is a timer, not
  // user activity, so it does not extend the sign-in session's idle window (see useHeartbeat).
  const live = LIVE_STATUSES.has(view.status);
  useEffect(() => {
    if (view.activeElsewhere || !live) return;
    const t = window.setInterval(
      () => void heartbeat(view.id, clientId).catch(() => undefined),
      INTERVIEW_LIMITS.heartbeatSeconds * 1000,
    );
    return () => window.clearInterval(t);
  }, [heartbeat, view.id, clientId, view.activeElsewhere, live]);

  // Draft transcript arrives from the server after an upload.
  useEffect(() => {
    if (current?.draft) setText(current.draft.text);
  }, [current?.draft]);
  useEffect(() => {
    setText('');
    setError(null);
    setRecordingProblem(null);
  }, [view.currentTurnIndex]);

  // Server voice when available, otherwise the browser's on-device voice; always shown as text.
  const speak = useCallback(
    async (turn: TurnView) => {
      setSpeaking(true);
      try {
        await speakLine(ttsAvailable, () => fetchSpeech(view.id, turn.index), turn.prompt);
      } finally {
        setSpeaking(false);
      }
    },
    [ttsAvailable, view.id],
  );
  // Leaving the room cancels queued lines too, not only the one playing.
  const alive = useRef(true);
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
      stopVoices();
    };
  }, []);

  // Speak each new interviewer turn once, in order (the intro, then every question): a question
  // that arrives while the intro is still playing waits for it instead of cutting it off.
  const queue = useRef<Promise<void>>(Promise.resolve());
  useEffect(() => {
    if (!entered) return;
    for (const t of view.turns) {
      if (spoken.current.has(t.index) || t.answer) continue;
      spoken.current.add(t.index);
      queue.current = queue.current.then(() => (alive.current ? speak(t) : undefined));
    }
  }, [entered, view.turns, speak]);

  async function enter() {
    await speechPlayer.unlock().catch(() => undefined);
    for (const t of view.turns) if (t.answer) spoken.current.add(t.index);
    // Rejoining after answering: do not replay the introduction.
    if (view.turns.some((t) => t.answer)) spoken.current.add(0);
    if (voiceAllowed) await mic.request();
    setEntered(true);
  }

  async function startRecording() {
    setError(null);
    setRecordingProblem(null);
    const stream = mic.stream() ?? (await mic.request());
    if (!stream || !current) {
      setError('The microphone is not available. Type your answer instead.');
      setTyped(true);
      return;
    }
    const rec = recordAnswer(stream, {
      maxSeconds: INTERVIEW_LIMITS.audioMaxSeconds,
      silenceSeconds: 8,
      level: mic.getLevel,
    });
    setRecording(rec);
    const blob = await rec.done;
    setRecording(null);
    const usedBefore = recordingsUsed;
    try {
      await actions.upload.mutateAsync({ turn: current.index, audio: blob });
    } catch (err) {
      // The session is re-read before this runs, so recordingsUsed already includes the attempt.
      const problem = recordingProblemOf(err, usedBefore);
      setRecordingProblem(problem);
      // Keep the interview moving: without a transcript to correct, fall back to typing.
      if ((problem.kind === 'unavailable' || problem.kind === 'limit') && !current.draft) {
        setTyped(true);
      }
    }
  }

  async function submit(skip = false) {
    if (!current) return;
    setError(null);
    try {
      await actions.answer.mutateAsync({
        turn: current.index,
        text: skip ? '' : text,
        inputMode: typed || !current.draft ? 'typed' : 'voice',
        ...(skip ? { skip: true } : {}),
      });
    } catch (err) {
      setError(
        err instanceof ApiError
          ? err.message
          : 'Could not submit. Check your connection and retry.',
      );
    }
  }

  if (view.activeElsewhere) {
    return (
      <PageHeader
        title="This interview is open in another window"
        description="Only one window can run the interview. Continue here to take over; the other window will stop."
        actions={
          <Button loading={actions.attach.isPending} onClick={() => actions.attach.mutate()}>
            Continue here
          </Button>
        }
      />
    );
  }

  if (view.status === 'coding') return <CodingRound view={view} clientId={clientId} />;
  if (view.status === 'submitted') {
    return (
      <PageHeader
        title="Interview submitted — thank you"
        description="Your answers and code are being evaluated. You can read the same report as the founder once it is ready."
        actions={<ButtonLink to={`/candidate/inbox/${view.id}`}>View status and report</ButtonLink>}
      />
    );
  }
  if (view.status !== 'in_progress') {
    return (
      <Alert tone="caution" title="This interview is not in progress">
        <Link to={`/candidate/inbox/${view.id}`} className="underline">
          Back to the invitation
        </Link>
      </Alert>
    );
  }

  if (!entered) {
    return (
      <div className="mx-auto flex max-w-xl flex-col items-center gap-6 py-6 text-center">
        <InterviewerAvatar activity="idle" level={() => 0} />
        <div className="flex flex-col items-center gap-3">
          <h1 className="text-title-sm text-ink sm:text-title">Your AI interviewer is ready</h1>
          <p className="max-w-prose text-ink-muted">
            Turn your sound on: each question is read aloud and shown as text.{' '}
            {voiceAllowed
              ? 'Your browser will ask for microphone access.'
              : 'You will type your answers.'}
          </p>
        </div>
        {voiceConsent && !voiceAllowed ? (
          <Alert tone="caution" title="Voice answers are off" className="w-full text-left">
            {view.readiness?.speechToText.message}
          </Alert>
        ) : null}
        <Button size="lg" onClick={() => void enter()}>
          Enter the interview room
        </Button>
      </div>
    );
  }

  const activity: RoomActivity = speaking
    ? 'speaking'
    : recording
      ? 'listening'
      : thinking
        ? 'thinking'
        : current
          ? 'waiting'
          : 'idle';
  const level = () => (speaking ? voiceLevel() : recording ? mic.getLevel() : 0);
  const answered = view.progress.questionsAnswered;

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-wrap items-center justify-between gap-x-6 gap-y-3 border-b border-line pb-4">
        <div className="flex flex-wrap items-center gap-3 text-sm text-ink-muted">
          <Badge>
            Question {Math.max(1, view.progress.questionsAsked)} of up to{' '}
            {view.progress.maxQuestions}
          </Badge>
          <span aria-live="off">{answered} answered</span>
        </div>
        <div className="flex items-center gap-5 text-sm">
          <span className="flex items-center gap-1.5 text-ink-muted">
            {online ? (
              <Wifi className="size-4" aria-hidden="true" />
            ) : (
              <WifiOff className="size-4 text-danger" aria-hidden="true" />
            )}
            {online ? 'Connected' : 'Offline — reconnecting'}
          </span>
          <span
            className="font-mono text-2xl font-medium tabular-nums text-ink"
            aria-label="Time left in the conversation"
          >
            {remaining === null ? '--:--' : formatClock(remaining)}
          </span>
        </div>
      </div>

      {!online ? (
        <Alert tone="caution" title="You are offline" live>
          Your progress is saved on the server. The timer keeps running; reconnect to continue.
        </Alert>
      ) : null}

      <div className="grid gap-10 lg:grid-cols-[minmax(0,1fr)_18rem]">
        <div className="flex min-w-0 flex-col gap-8">
          <div className="flex flex-col items-center gap-6 py-2 text-center">
            <InterviewerAvatar activity={activity} level={level} />
            {current ? (
              <div className="flex w-full max-w-2xl flex-col items-center gap-3">
                <div className="flex flex-wrap justify-center gap-2">
                  {current.questionType ? (
                    <Badge>{QUESTION_TYPE_LABELS[current.questionType]}</Badge>
                  ) : null}
                  {current.intent && current.intent !== 'new_topic' ? (
                    <Badge>{TURN_INTENT_LABELS[current.intent]}</Badge>
                  ) : null}
                </div>
                <h1 className="text-2xl leading-snug text-ink sm:text-title-sm sm:leading-snug">
                  {current.prompt}
                </h1>
                <Button
                  variant="ghost"
                  size="sm"
                  icon={<Volume2 className="size-4" aria-hidden="true" />}
                  disabled={speaking}
                  onClick={() => void speak(current)}
                >
                  Repeat question
                </Button>
              </div>
            ) : view.generation.status === 'failed' ? (
              <Alert
                tone="danger"
                title="The next question could not be prepared"
                className="w-full max-w-2xl text-left"
                action={
                  <Button
                    variant="secondary"
                    icon={<RefreshCw className="size-4" aria-hidden="true" />}
                    loading={actions.nextQuestion.isPending}
                    onClick={() => actions.nextQuestion.mutate()}
                  >
                    Retry
                  </Button>
                }
              >
                {view.generation.message}
              </Alert>
            ) : (
              <p className="text-ink-muted" role="status">
                {view.turns.length <= 1
                  ? 'The interviewer is reading your resume and preparing the first question…'
                  : 'Preparing the next question…'}
              </p>
            )}
          </div>

          {current ? (
            <Card as="section" aria-labelledby="answer-heading" className="flex flex-col gap-5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h2 id="answer-heading" className="text-lg font-semibold text-ink">
                  Your answer
                </h2>
                {voiceAllowed ? (
                  <Button
                    variant="ghost"
                    size="sm"
                    icon={
                      typed ? (
                        <Mic className="size-4" aria-hidden="true" />
                      ) : (
                        <Keyboard className="size-4" aria-hidden="true" />
                      )
                    }
                    onClick={() => setTyped((t) => !t)}
                  >
                    {typed ? 'Answer by voice' : 'Type instead'}
                  </Button>
                ) : null}
              </div>
              {!typed ? (
                <div className="flex flex-wrap items-center gap-3">
                  {recording ? (
                    <Button
                      variant="danger"
                      icon={<CircleStop className="size-4" aria-hidden="true" />}
                      onClick={() => recording.stop()}
                    >
                      Done answering
                    </Button>
                  ) : (
                    <Button
                      // One coral action at a time: recording leads until a transcript exists.
                      variant={current.draft ? 'secondary' : 'primary'}
                      icon={<Mic className="size-4" aria-hidden="true" />}
                      disabled={speaking || thinking || recordingsLeft === 0}
                      loading={actions.upload.isPending}
                      onClick={() => void startRecording()}
                    >
                      {current.draft ? 'Record again' : 'Start answering'}
                    </Button>
                  )}
                  <span className="text-sm text-ink-muted">
                    {recording
                      ? 'Recording… it stops after a long pause, or press Done.'
                      : actions.upload.isPending
                        ? 'Transcribing…'
                        : recordingsLeft === 0
                          ? 'No recordings left for this question. Correct the transcript or type your answer.'
                          : recordingsUsed > 0
                            ? `${recordingsLeft} of ${INTERVIEW_LIMITS.maxRecordingsPerTurn} recordings left for this question.`
                            : `Up to ${INTERVIEW_LIMITS.audioMaxSeconds / 60} minutes per answer.`}
                  </span>
                </div>
              ) : null}
              {voiceConsent && !voiceAllowed ? (
                <p className="text-sm text-ink-muted">{view.readiness?.speechToText.message}</p>
              ) : null}
              {mp && voiceConsent ? (
                <Alert tone="caution" title={mp.title} live>
                  {mp.body}
                </Alert>
              ) : null}
              {current.draft?.noSpeech ? (
                <Alert tone="caution" title="No speech was detected">
                  Record again closer to the microphone, or type your answer.
                </Alert>
              ) : null}
              {current.draft && current.draft.confidence !== 'high' && !current.draft.noSpeech ? (
                <p className="max-w-[70ch] text-sm text-caution">
                  Some words may have been recognised incorrectly
                  {current.draft.text.includes('[unclear audio]')
                    ? ' and unclear parts are marked [unclear audio]'
                    : ''}
                  . Please check and correct the transcript — recognition problems are not counted
                  as mistakes.
                </p>
              ) : null}
              {typed || current.draft ? (
                <TextAreaField
                  id={answerId}
                  label={typed ? 'Type your answer' : 'Transcript (you can correct it)'}
                  value={text}
                  maxLength={INTERVIEW_LIMITS.answerMaxChars}
                  counter={`${text.length}/${INTERVIEW_LIMITS.answerMaxChars}`}
                  onChange={(e) => setText(e.target.value)}
                />
              ) : null}
              {recordingProblem ? (
                <RecordingProblemAlert
                  problem={recordingProblem}
                  used={recordingsUsed}
                  hasDraft={!!current.draft}
                  typed={typed}
                  onType={() => {
                    focusAnswer.current = true;
                    setTyped(true);
                  }}
                />
              ) : null}
              {error ? (
                <Alert tone="danger" title="Something went wrong" live>
                  {error}
                </Alert>
              ) : null}
              <div className="flex flex-wrap gap-3 border-t border-line pt-5">
                <Button
                  // In voice mode the coral action is recording until a transcript exists.
                  variant={!typed && !current.draft ? 'secondary' : 'primary'}
                  disabled={text.trim().length === 0 || thinking || !!recording}
                  loading={actions.answer.isPending}
                  onClick={() => void submit()}
                >
                  Submit answer
                </Button>
                <Button
                  variant="ghost"
                  icon={<SkipForward className="size-4" aria-hidden="true" />}
                  disabled={thinking || !!recording}
                  onClick={() => void submit(true)}
                >
                  Skip question
                </Button>
              </div>
            </Card>
          ) : null}
        </div>

        <aside className="flex min-w-0 flex-col gap-6 lg:border-l lg:border-line lg:pl-8">
          <section aria-label="Your camera">
            <CameraSelfView resume compact />
          </section>
          <Transcript turns={view.turns} />
          {view.allowedActions.includes('finish_conversation') ? (
            <div className="flex flex-col gap-3 border-t border-line pt-6">
              <p className="text-sm text-ink-muted">
                Finished early? Move on to the coding task. Any open question is marked skipped.
              </p>
              {confirmFinish ? (
                <div className="flex flex-wrap gap-2">
                  <Button
                    size="sm"
                    variant="secondary"
                    loading={actions.finish.isPending}
                    onClick={() => actions.finish.mutate()}
                  >
                    Yes, go to coding
                  </Button>
                  <Button size="sm" variant="ghost" onClick={() => setConfirmFinish(false)}>
                    Keep talking
                  </Button>
                </div>
              ) : (
                <Button
                  size="sm"
                  variant="secondary"
                  className="self-start"
                  onClick={() => setConfirmFinish(true)}
                >
                  Finish conversation
                </Button>
              )}
            </div>
          ) : null}
        </aside>
      </div>
    </div>
  );
}

export function InterviewRoomPage() {
  const { interviewId = '' } = useParams();
  const clientId = roomClientId(interviewId);
  const query = useInterview(interviewId, { clientId, poll: true });
  return <QueryState query={query}>{(view) => <Room view={view} />}</QueryState>;
}
