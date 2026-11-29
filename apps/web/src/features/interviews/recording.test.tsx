import { describe, expect, it, vi } from 'vitest';
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { INTERVIEW_INTRO_TEXT, type InterviewSessionView, type TurnView } from '@cofoundry/shared';
import { renderRoute } from '../../test/render';
import { demoUser, installFakeApi } from '../../test/fake-api';
import type * as AudioModule from './audio';

vi.mock('./monaco-setup', () => {
  throw new Error('no monaco in tests');
});

// jsdom has no microphone or MediaRecorder: a granted microphone and a recorder that finishes
// when "Done answering" is pressed.
vi.mock('./audio', async (importOriginal) => {
  const actual = await importOriginal<typeof AudioModule>();
  const stream = { getTracks: () => [] } as unknown as MediaStream;
  return {
    ...actual,
    useMicrophone: () => ({
      state: 'ready' as const,
      level: 0,
      getLevel: () => 0,
      request: async () => stream,
      stop: () => undefined,
      stream: () => stream,
    }),
    recordAnswer: () => {
      let finish: (b: Blob) => void = () => undefined;
      const done = new Promise<Blob>((resolve) => {
        finish = resolve;
      });
      return { stop: () => finish(new Blob(['voice'], { type: 'audio/webm' })), done };
    },
  };
});

const ID = 'a'.repeat(24);
const candidate = demoUser(['candidate'], { email: 'asha@demo.test', displayName: 'Asha' });
const AUDIO = `/interviews/${ID}/turns/1/audio`;

const intro: TurnView = {
  index: 0,
  kind: 'intro',
  questionType: null,
  topic: null,
  intent: null,
  difficulty: null,
  prompt: INTERVIEW_INTRO_TEXT,
  parentIndex: null,
  resumeEvidence: null,
  askedAt: '',
  answer: null,
  draft: null,
  recordingsUsed: null,
};

function room(recordingsUsed: number | null, draft: TurnView['draft'] = null) {
  const question: TurnView = {
    ...intro,
    index: 1,
    kind: 'question',
    questionType: 'resume_project',
    intent: 'new_topic',
    prompt: 'Walk me through the reconciliation API you built.',
    draft,
    recordingsUsed,
  };
  return {
    id: ID,
    status: 'in_progress',
    viewerRole: 'candidate',
    serverNow: new Date().toISOString(),
    allowedActions: ['answer'],
    consent: {
      policyVersion: 'interview-ai-v1',
      items: { assessment: true, external_ai_processing: true, speech_transcription: true },
      grantedAt: '',
      disclosedProviders: [],
      withdrawnAt: null,
    },
    readiness: {
      speechToText: { available: true, message: null },
      textToSpeech: { available: false, message: null },
    },
    conversationDeadline: new Date(Date.now() + 600_000).toISOString(),
    turns: [intro, question],
    currentTurnIndex: 1,
    generation: { status: 'idle', message: null },
    coding: null,
    activeElsewhere: false,
    progress: {
      stage: 'conversation',
      questionsAsked: 1,
      questionsAnswered: 0,
      maxQuestions: 10,
      minQuestions: 6,
      topicsCovered: [],
    },
  } as unknown as InterviewSessionView;
}

const ok = (data: unknown) => ({ status: 200, body: { data, requestId: 'r' } });
const fail = (status: number, code: string, message: string, fieldErrors?: unknown) => ({
  status,
  body: { error: { code, message, ...(fieldErrors ? { fieldErrors } : {}) }, requestId: 'r' },
});

/**
 * A live room whose audio uploads answer with `outcomes` in turn. Like the server, an outcome
 * with `counts` uses up one recording attempt for the question (refused ones included).
 */
function server(
  outcomes: Array<{ counts: boolean; response: { status: number; body: unknown } }>,
  usedAtStart = 0,
) {
  let used = usedAtStart;
  const uploads: unknown[] = [];
  const routes = (method: string, path: string, body: unknown) => {
    if (path === `/interviews/${ID}` && method === 'GET') return ok(room(used));
    if (path === AUDIO && method === 'POST') {
      uploads.push(body);
      const next = outcomes.shift();
      if (!next) return fail(500, 'INTERNAL_ERROR', 'unexpected upload');
      if (next.counts) used += 1;
      return next.response;
    }
    return undefined;
  };
  return { routes, uploads };
}

async function enterAndRecord() {
  await userEvent.click(await screen.findByRole('button', { name: 'Enter the interview room' }));
  await recordOnce();
}

async function recordOnce() {
  const start = await screen.findByRole('button', { name: /Start answering|Record again/ });
  await waitFor(() => expect(start).toBeEnabled());
  await userEvent.click(start);
  await userEvent.click(await screen.findByRole('button', { name: 'Done answering' }));
}

const REFUSED = 'This recording could not be processed. Record again or type your answer.';
const UNAVAILABLE = 'Transcription is unavailable right now. Try again or type your answer.';

describe('interview room recordings', () => {
  it('counts a refused recording toward the limit and offers typing instead of retrying', async () => {
    const s = server([
      {
        counts: true,
        response: fail(422, 'VALIDATION_FAILED', REFUSED, {
          audio: ['Unreadable or unsupported recording.'],
        }),
      },
    ]);
    installFakeApi({ user: candidate, routes: s.routes });
    renderRoute(`/candidate/interviews/${ID}/room`);
    await enterAndRecord();

    const alert = await screen.findByRole('alert');
    expect(within(alert).getByText('This recording could not be read')).toBeInTheDocument();
    expect(alert).toHaveTextContent(REFUSED);
    // The session was re-read, so the refused attempt is already counted.
    expect(alert).toHaveTextContent(
      'This attempt counted toward your 3 recordings. You have 2 of 3 recordings left for this question.',
    );
    expect(screen.getByText('2 of 3 recordings left for this question.')).toBeInTheDocument();
    expect(s.uploads).toHaveLength(1);

    await userEvent.click(within(alert).getByRole('button', { name: 'Type your answer instead' }));
    // The button removes itself: focus moves to the answer box it opened, not to <body>.
    expect(screen.getByLabelText('Type your answer')).toHaveFocus();
  });

  it('points to the transcript above it when a re-recording fails after a draft', async () => {
    const draft: TurnView['draft'] = {
      text: 'I built the reconciliation API.',
      segments: [],
      confidence: 'high',
      noSpeech: false,
      durationSec: 12,
      recordingsUsed: 1,
    };
    let used = 1;
    const routes = (method: string, path: string) => {
      if (path === `/interviews/${ID}` && method === 'GET') return ok(room(used, draft));
      if (path === AUDIO && method === 'POST') {
        used += 1;
        return fail(422, 'VALIDATION_FAILED', REFUSED);
      }
      return undefined;
    };
    installFakeApi({ user: candidate, routes });
    renderRoute(`/candidate/interviews/${ID}/room`);
    await enterAndRecord();
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('You can still correct the transcript above and submit it.');
    const transcript = screen.getByLabelText('Transcript (you can correct it)');
    expect(
      transcript.compareDocumentPosition(alert) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    expect(within(alert).queryByRole('button', { name: 'Type your answer instead' })).toBeNull();
  });

  it('says when a recording was too long', async () => {
    const s = server([
      {
        counts: true,
        response: fail(422, 'VALIDATION_FAILED', 'Answers can be at most 3 minutes long.'),
      },
    ]);
    installFakeApi({ user: candidate, routes: s.routes });
    renderRoute(`/candidate/interviews/${ID}/room`);
    await enterAndRecord();
    const alert = await screen.findByRole('alert');
    expect(within(alert).getByText('This recording is too long')).toBeInTheDocument();
    expect(alert).toHaveTextContent('Answers can be at most 3 minutes long.');
  });

  it('disables recording when refused attempts used up the question, even without a draft', async () => {
    installFakeApi({ user: candidate, routes: server([], 3).routes });
    renderRoute(`/candidate/interviews/${ID}/room`);
    await userEvent.click(await screen.findByRole('button', { name: 'Enter the interview room' }));
    expect(await screen.findByRole('button', { name: 'Start answering' })).toBeDisabled();
    expect(
      screen.getByText(
        'No recordings left for this question. Correct the transcript or type your answer.',
      ),
    ).toBeInTheDocument();
  });

  it('falls back to typing when transcription is unavailable and warns that a repeat may count', async () => {
    const s = server([
      // The first outage on a question gives the attempt back ...
      { counts: false, response: fail(503, 'SERVICE_UNAVAILABLE', UNAVAILABLE) },
      // ... a second one counts.
      { counts: true, response: fail(503, 'SERVICE_UNAVAILABLE', UNAVAILABLE) },
    ]);
    installFakeApi({ user: candidate, routes: s.routes });
    renderRoute(`/candidate/interviews/${ID}/room`);
    await enterAndRecord();

    let alert = await screen.findByRole('alert');
    expect(within(alert).getByText('Transcription is unavailable right now')).toBeInTheDocument();
    expect(alert).toHaveTextContent(
      'This attempt was not counted, but if transcription fails again on this question, that attempt may count toward your 3 recordings.',
    );
    // The room keeps going with a typed answer.
    expect(screen.getByLabelText('Type your answer')).toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: 'Answer by voice' }));
    await recordOnce();
    await waitFor(() =>
      expect(screen.getByRole('alert')).toHaveTextContent(
        'This attempt counted toward your 3 recordings. You have 2 of 3 recordings left for this question.',
      ),
    );
    alert = screen.getByRole('alert');
    expect(within(alert).getByText('Transcription is unavailable right now')).toBeInTheDocument();
    expect(screen.getByLabelText('Type your answer')).toBeInTheDocument();
    expect(s.uploads).toHaveLength(2);
  });

  it('explains the per-question limit when the server refuses another recording', async () => {
    const s = server(
      [
        {
          // Another window used the last attempt: the re-read session shows all 3 used.
          counts: true,
          response: fail(
            409,
            'INVALID_STATE',
            'You can record at most 3 times per question. Edit or type the transcript instead.',
          ),
        },
      ],
      2,
    );
    installFakeApi({ user: candidate, routes: s.routes });
    renderRoute(`/candidate/interviews/${ID}/room`);
    await enterAndRecord();
    const alert = await screen.findByRole('alert');
    expect(within(alert).getByText('No recordings left for this question')).toBeInTheDocument();
    expect(alert).toHaveTextContent('Edit or type the transcript instead.');
    expect(screen.getByLabelText('Type your answer')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Answer by voice' }));
    expect(screen.getByRole('button', { name: 'Start answering' })).toBeDisabled();
  });
});
