import { cn } from '../../../lib/cn';
import { FACTORS, WORKSPACE_NAV, WORKSPACE_STATS } from '../content';
import { ACCENT_TEXT, Container, SectionHeading } from '../primitives';

/** "Clarity, before you commit." — a static mock of the founder workspace. */
export function WorkspaceSection() {
  return (
    <Container
      as="section"
      id="workspace"
      className="scroll-mt-16 py-12"
      aria-labelledby="workspace-title"
    >
      <SectionHeading
        id="workspace-title"
        className="mb-12 max-w-2xl"
        title="Clarity, before you commit."
        lead={
          <p className="text-sm font-normal text-lp-ink-muted sm:text-base">
            A founder workspace built around the brief, the evidence, and the next conversation.
          </p>
        }
      />

      <div className="overflow-hidden rounded-lp-lg border border-lp-line bg-lp-surface shadow-2xl">
        {/* Title bar */}
        <div className="flex items-center justify-between border-b border-lp-line bg-lp-surface-sunk px-4 py-3">
          <div className="flex items-center gap-3">
            <span className="font-lp-mono text-xs text-lp-ink-muted">CoFoundry.AI</span>
            <span aria-hidden="true" className="font-lp-mono text-lp-line-strong">
              /
            </span>
            <span className="font-lp-mono text-xs text-lp-ink">
              Founder Workspace [ ILLUSTRATIVE DEMO DATA ]
            </span>
          </div>
          <div className="flex items-center gap-2">
            <span aria-hidden="true" className="size-2.5 rounded-full bg-emerald-500/80" />
            <span className="font-lp-mono text-[11px] text-lp-ink-faint">Demo Workspace</span>
          </div>
        </div>

        <div className="grid min-h-[460px] grid-cols-1 md:grid-cols-12">
          {/* Sidebar */}
          <div className="border-r border-lp-line bg-lp-surface/50 p-4 font-sans text-xs md:col-span-3">
            <div className="mb-3 font-lp-mono text-[10px] tracking-widest text-lp-ink-faint uppercase">
              Workspace Nav
            </div>
            <ul className="space-y-1">
              {WORKSPACE_NAV.map((item) => (
                <li key={item.label}>
                  {item.active ? (
                    <a
                      href="#workspace"
                      aria-current="true"
                      className="flex items-center justify-between rounded-lp border border-lp-line bg-lp-surface-sunk px-3 py-2 font-medium text-lp-brand"
                    >
                      <span>{item.label}</span>
                      <span className="rounded-lp bg-lp-brand/10 px-1.5 font-lp-mono text-[10px] text-lp-brand">
                        {item.badge}
                      </span>
                    </a>
                  ) : (
                    <a
                      href="#workspace"
                      className="block rounded-lp px-3 py-2 text-lp-ink-muted transition-colors hover:bg-lp-surface-sunk hover:text-lp-ink"
                    >
                      {item.label}
                    </a>
                  )}
                </li>
              ))}
            </ul>
            <div className="mt-12 border-t border-lp-line pt-4">
              <div className="mb-1 font-lp-mono text-[10px] text-lp-ink-faint uppercase">
                Contract Status
              </div>
              <div className="text-xs text-lp-ink">Paid trial work required</div>
              <div className="mt-1 text-[11px] text-lp-ink-muted">
                Scope &amp; compensation agreed in writing
              </div>
            </div>
          </div>

          {/* Main panel */}
          <div className="bg-lp-surface-sunk p-6 md:col-span-9">
            <div className="mb-6 flex flex-wrap items-center justify-between gap-4 border-b border-lp-line pb-4">
              <div>
                <span className="font-lp-mono text-xs text-lp-brand">
                  Candidate Dossier [ ILLUSTRATIVE DEMO DATA ]
                </span>
                <h3 className="mt-0.5 text-lg font-semibold text-lp-ink">
                  Backend Contributor Alignment
                </h3>
                <p className="text-xs text-lp-ink-muted">
                  Candidate profile example — matches brief technical criteria
                </p>
              </div>
              <div className="flex items-center gap-3">
                {WORKSPACE_STATS.map((s) => (
                  <div
                    key={s.label}
                    className="rounded-lp border border-lp-line bg-lp-surface px-3 py-2 text-right"
                  >
                    <span className="block font-lp-mono text-[10px] text-lp-ink-faint uppercase">
                      {s.label}
                    </span>
                    <span className={cn('font-lp-mono text-lg font-medium', ACCENT_TEXT[s.accent])}>
                      {s.value}
                    </span>
                  </div>
                ))}
              </div>
            </div>

            <div className="rounded-lp-lg border border-lp-line bg-lp-surface p-4 font-lp-mono text-xs">
              <div className="mb-3 flex items-center justify-between font-sans text-xs font-medium text-lp-ink">
                <span>Transparent Factor Deconstruction</span>
                <span className="font-lp-mono text-[11px] text-lp-ink-muted">
                  Weight sum = 1.00
                </span>
              </div>
              <div className="space-y-2.5">
                {FACTORS.map((f, i) => (
                  <div
                    key={f.name}
                    className="grid grid-cols-12 items-center gap-2 rounded-lp border border-lp-line/50 bg-lp-surface-sunk/60 p-2.5"
                  >
                    <div className="col-span-5 font-sans">
                      <span className="font-medium text-lp-ink">{f.name}</span>
                      <span className="block font-lp-mono text-[10px] text-lp-ink-faint">
                        Factor {i + 1} of {FACTORS.length}: Weight {f.percent}%
                      </span>
                    </div>
                    <div className="col-span-4 text-[11px] text-lp-ink-muted">
                      {f.value} × {f.weight}
                    </div>
                    <div className={cn('col-span-3 text-right font-medium', ACCENT_TEXT[f.accent])}>
                      +{f.points} PTS
                    </div>
                  </div>
                ))}
              </div>
              <div className="mt-4 flex items-center justify-between border-t border-lp-line pt-3">
                <span className="font-sans text-[11px] text-lp-ink-faint">
                  Unedited interview transcript &amp; coding exercise review available to candidate
                  &amp; founder simultaneously.
                </span>
                <button
                  type="button"
                  className="rounded-lp border border-lp-line-strong bg-lp-surface px-3 py-1.5 font-sans text-xs text-lp-ink transition-colors hover:border-lp-brand"
                >
                  Review joint transcript ↗
                </button>
              </div>
            </div>
          </div>
        </div>
      </div>
    </Container>
  );
}
