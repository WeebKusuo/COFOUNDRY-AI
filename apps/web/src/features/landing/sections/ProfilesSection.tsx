import { cn } from '../../../lib/cn';
import { CANDIDATE_PROFILE, FOUNDER_PROFILE, MATCH_SCORE } from '../content';
import { ACCENT_TEXT, Container, Em, Initials, SectionHeading } from '../primitives';

type Profile = typeof FOUNDER_PROFILE | typeof CANDIDATE_PROFILE;

function ProfileCard({ profile }: { profile: Profile }) {
  return (
    <div className="relative rounded-lp-lg border border-lp-line bg-lp-surface p-6 lg:col-span-5">
      <div className="mb-4 flex items-center gap-3">
        <Initials className={ACCENT_TEXT[profile.accent]}>{profile.initials}</Initials>
        <div>
          <div className="font-lp-mono text-[10px] tracking-wider text-lp-ink-faint uppercase">
            {profile.tag}
          </div>
          <h3 className="text-base font-semibold text-lp-ink">{profile.title}</h3>
        </div>
      </div>
      <dl className="space-y-2 border-t border-lp-line pt-4 font-lp-mono text-xs text-lp-ink-muted">
        {profile.rows.map(([label, value]) => (
          <div key={label} className="flex justify-between">
            <dt>{label}</dt>
            <dd className="text-lp-ink">{value}</dd>
          </div>
        ))}
      </dl>
    </div>
  );
}

export function ProfilesSection() {
  return (
    <Container as="section" className="py-12" aria-labelledby="profiles-title">
      <SectionHeading
        id="profiles-title"
        className="mx-auto mb-16 max-w-2xl text-center"
        titleClassName="mb-4"
        title={
          <>
            Two profiles. <Em>One clear score.</Em>
          </>
        }
        lead={
          <p className="text-sm leading-relaxed text-lp-ink-muted sm:text-base">
            A transparent match. A shared report. A paid trial sprint. You see how the score is
            built, both sides read the evidence. You decide whether to build together.
          </p>
        }
      />

      <div className="relative grid grid-cols-1 items-center gap-6 lg:grid-cols-11">
        <ProfileCard profile={FOUNDER_PROFILE} />
        <div className="z-10 -my-3 flex flex-col items-center justify-center lg:col-span-1 lg:my-0">
          <div className="rounded-lp-lg border-2 border-lp-brand bg-lp-surface p-3 text-center shadow-lp-glow-coral">
            <span className="block font-lp-mono text-[9px] tracking-widest text-lp-ink-muted uppercase">
              Match
            </span>
            <span className={cn('block font-lp-mono text-lp-xl font-semibold', ACCENT_TEXT.brand)}>
              {MATCH_SCORE}
            </span>
            <span className="mt-0.5 block font-lp-mono text-[8px] text-lp-ink-faint">
              Ranking Aid
            </span>
          </div>
        </div>
        <ProfileCard profile={CANDIDATE_PROFILE} />
      </div>
    </Container>
  );
}
