import { cn } from '../../../lib/cn';
import { RIBBON_BOTTOM, RIBBON_TOP } from '../content';

function Track({ items, hidden = false }: { items: string[]; hidden?: boolean }) {
  return (
    <div aria-hidden={hidden || undefined} className="inline-flex items-center gap-8 px-4">
      {items.map((item, i) => (
        <span key={i} className="contents">
          <span>{item}</span>
          <span aria-hidden="true">•</span>
        </span>
      ))}
    </div>
  );
}

/** One tilted, endlessly scrolling band. The track is doubled so the loop is seamless. */
function Ribbon({
  items,
  direction,
  className,
}: {
  items: string[];
  direction: 'left' | 'right';
  className: string;
}) {
  return (
    <div
      className={cn(
        '-ml-[5%] flex w-[110%] overflow-hidden py-3.5 font-lp-mono text-xs font-medium tracking-wider whitespace-nowrap uppercase sm:text-sm',
        className,
      )}
    >
      <div
        className={cn(
          'flex w-max shrink-0 items-center motion-reduce:animate-none',
          direction === 'left' ? 'animate-lp-marquee-left' : 'animate-lp-marquee-right',
        )}
      >
        <Track items={items} />
        <Track items={items} hidden />
      </div>
    </div>
  );
}

/** Two opposing angled ticker ribbons (orange moving left, violet moving right). */
export function Ribbons() {
  return (
    <div className="relative my-12 overflow-hidden py-11">
      <Ribbon
        items={RIBBON_TOP}
        direction="left"
        className="rotate-[1.2deg] bg-lp-brand text-lp-canvas shadow-lg"
      />
      <Ribbon
        items={RIBBON_BOTTOM}
        direction="right"
        className="-mt-2 -rotate-[1.2deg] bg-lp-violet text-lp-ink shadow-xl"
      />
    </div>
  );
}
