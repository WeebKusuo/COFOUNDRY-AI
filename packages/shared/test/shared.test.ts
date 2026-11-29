import { describe, expect, it } from 'vitest';
import {
  ERROR_CODES,
  EVIDENCE_LEVELS,
  EVIDENCE_LEVEL_LABELS,
  INDUSTRY_LABELS,
  INDUSTRY_TAGS,
  MISSION_LABELS,
  MISSION_TAGS,
  SKILL_LABELS,
  discoveryGaps,
  ERROR_STATUS,
  formatBerry,
  formatRupees,
  interviewAllowanceText,
  isValidAccountNumber,
  isValidIfsc,
  isValidVpa,
  SKILL_IDS,
  checkHttpsUrl,
  isApiErrorBody,
  normalizeEmail,
  normalizeText,
  resolveSkillId,
} from '../src/index.js';

describe('constants', () => {
  it('has exactly the twelve canonical skill IDs from Section 03', () => {
    expect(SKILL_IDS).toHaveLength(12);
    expect(new Set(SKILL_IDS).size).toBe(12);
  });

  it('maps every stable error code to an HTTP status from Section 17', () => {
    for (const code of ERROR_CODES) {
      expect(ERROR_STATUS[code]).toBeGreaterThanOrEqual(400);
    }
    expect(ERROR_STATUS.VALIDATION_FAILED).toBe(422);
    expect(ERROR_STATUS.CSRF_INVALID).toBe(403);
    expect(ERROR_STATUS.BODY_TOO_LARGE).toBe(413);
  });

  it('knows the codes added with the FastAPI backend', () => {
    expect(ERROR_STATUS.MFA_REQUIRED).toBe(403);
    expect(ERROR_STATUS.EMAIL_NOT_VERIFIED).toBe(403);
    expect(ERROR_STATUS.INSUFFICIENT_BALANCE).toBe(409);
    expect(ERROR_STATUS.SUBSCRIPTION_REQUIRED).toBe(402);
    expect(
      isApiErrorBody({ error: { code: 'SUBSCRIPTION_REQUIRED', message: 'x' }, requestId: 'r' }),
    ).toBe(true);
  });
});

describe('overall score bands', () => {
  it('labels the evidenceLevel keys as AI score bands, never as evidence strength', () => {
    expect(Object.keys(EVIDENCE_LEVEL_LABELS)).toEqual([...EVIDENCE_LEVELS]);
    expect(EVIDENCE_LEVEL_LABELS).toEqual({
      strong: 'High AI score band',
      moderate: 'Middle AI score band',
      limited: 'Low AI score band',
      insufficient: 'Too little evidence for a band',
    });
  });
});

describe('money and plan helpers', () => {
  it('formats Berry and rupees with Indian grouping', () => {
    expect(formatBerry(125000)).toBe('🍓 1,25,000 Berry');
    expect(formatRupees(499)).toBe('₹499');
  });

  it('validates IFSC, account numbers and UPI ids exactly like the server', () => {
    expect(isValidIfsc('hdfc0001234')).toBe(true);
    expect(isValidIfsc('HDFC1001234')).toBe(false);
    // payouts.py ACCOUNT_RE: 9 to 18 digits.
    expect(isValidAccountNumber('12345678')).toBe(false);
    expect(isValidAccountNumber('123456789')).toBe(true);
    expect(isValidAccountNumber('1234 5678 9012')).toBe(true);
    expect(isValidAccountNumber('1'.repeat(18))).toBe(true);
    expect(isValidAccountNumber('1'.repeat(19))).toBe(false);
    expect(isValidAccountNumber('12345678a')).toBe(false);
    // payouts.py VPA_RE: the handle starts with a letter and has at least 3 characters.
    expect(isValidVpa('asha@okaxis')).toBe(true);
    expect(isValidVpa('asha@ybl')).toBe(true);
    expect(isValidVpa('asha@ok1')).toBe(true);
    expect(isValidVpa('asha@ok')).toBe(false);
    expect(isValidVpa('asha@1bank')).toBe(false);
    expect(isValidVpa('asha')).toBe(false);
  });

  it('summarises the interview allowance', () => {
    const base = {
      plan: 'free' as const,
      freeQuota: 3,
      freeUsed: 1,
      freeRemaining: 2,
      subscription: {
        status: 'none' as const,
        currentPeriodStart: null,
        currentPeriodEnd: null,
        renewsManually: true,
        daysLeft: 0,
      },
      periodQuota: null,
      periodUsed: 0,
      remainingRequests: 2,
      canRequestInterview: true,
      priceInr: 499,
      periodDays: 30,
      benefits: [],
    };
    expect(interviewAllowanceText(base)).toBe('2 of 3 free interview requests left');
    expect(interviewAllowanceText({ ...base, plan: 'subscribed', remainingRequests: null })).toBe(
      'Unlimited interview requests',
    );
  });
});

describe('normalizeText', () => {
  it('trims and applies NFKC', () => {
    expect(normalizeText('  ＡＢＣ ')).toBe('ABC');
    expect(normalizeText('ﬁle')).toBe('file');
  });
});

describe('resolveSkillId', () => {
  it('accepts canonical ids and the fixed aliases case-insensitively', () => {
    expect(resolveSkillId('MongoDB')).toBe('mongodb');
    expect(resolveSkillId('Node.js')).toBe('nodejs');
    expect(resolveSkillId(' REST API ')).toBe('rest-api');
    expect(resolveSkillId('auth')).toBe('authentication');
  });

  it('rejects free text instead of guessing', () => {
    expect(resolveSkillId('nodejs developer')).toBeNull();
    expect(resolveSkillId('python')).toBeNull();
    expect(resolveSkillId('postgres')).toBeNull();
  });
});

describe('checkHttpsUrl', () => {
  it('accepts a plain https URL', () => {
    expect(checkHttpsUrl('https://github.com/example/repo')).toEqual({
      ok: true,
      url: 'https://github.com/example/repo',
    });
  });

  it.each([
    ['http://example.com', 'not_https'],
    ['https://user:pw@example.com', 'credentials'],
    ['https://example.com/a#frag', 'fragment'],
    ['https://example.com:8443/', 'port'],
    ['https://localhost/', 'local_host'],
    ['https://printer.local/', 'local_host'],
    ['https://intranet/', 'local_host'],
    ['https://127.0.0.1/', 'ip_literal'],
    ['https://[::1]/', 'ip_literal'],
    ['https://2130706433/', 'ip_literal'],
    ['https://0x7f.1/', 'ip_literal'],
    ['javascript:alert(1)', 'not_https'],
    ['not a url', 'invalid'],
  ])('rejects %s (%s)', (input, reason) => {
    expect(checkHttpsUrl(input)).toEqual({ ok: false, reason });
  });

  it('rejects URLs longer than 2,048 characters', () => {
    expect(checkHttpsUrl(`https://example.com/${'a'.repeat(2048)}`)).toEqual({
      ok: false,
      reason: 'too_long',
    });
  });
});

describe('isApiErrorBody', () => {
  it('recognises the standard error envelope only', () => {
    expect(isApiErrorBody({ error: { code: 'NOT_FOUND', message: 'x' }, requestId: 'r' })).toBe(
      true,
    );
    expect(isApiErrorBody({ error: { code: 'MADE_UP', message: 'x' } })).toBe(false);
    expect(isApiErrorBody(null)).toBe(false);
  });
});

describe('normalizeEmail', () => {
  it('trims, lowercases and applies NFKC so one account has one key', () => {
    expect(normalizeEmail('  Founder@Demo.CoFoundry.TEST ')).toBe('founder@demo.cofoundry.test');
    expect(normalizeEmail('ｆounder@x.test')).toBe('founder@x.test');
  });
});

describe('profile contract', () => {
  const complete = {
    skills: [{ skillId: 'nodejs', level: 3 }],
    industryTags: ['fintech'],
    missionTags: ['reliability'],
    availableHoursPerWeek: 8,
    commitmentMonths: 3,
    opportunityTypes: ['contributor'],
    discoveryConsent: true,
  };

  it('is discovery-ready only with every non-project field and consent', () => {
    expect(discoveryGaps(complete)).toEqual([]);
    expect(discoveryGaps({ ...complete, skills: [], discoveryConsent: false })).toEqual([
      'skills',
      'discoveryConsent',
    ]);
    expect(
      discoveryGaps({ ...complete, availableHoursPerWeek: null, opportunityTypes: [] }),
    ).toEqual(['availableHoursPerWeek', 'opportunityTypes']);
  });

  it('labels every canonical tag', () => {
    expect(Object.keys(SKILL_LABELS).sort()).toEqual([...SKILL_IDS].sort());
    expect(Object.keys(INDUSTRY_LABELS).sort()).toEqual([...INDUSTRY_TAGS].sort());
    expect(Object.keys(MISSION_LABELS).sort()).toEqual([...MISSION_TAGS].sort());
  });
});
