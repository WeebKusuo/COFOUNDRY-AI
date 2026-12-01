import { useOffersSummary } from '../offers/api';
import type { NavItem } from './nav';

/**
 * The live count next to a navigation label (`NavItem.badge`): how many offers wait for the
 * viewer (GET /offers/summary `actionRequired`). Polled as background activity, so it never keeps
 * an idle session alive. Renders nothing while loading, on errors and at zero.
 */
export function NavItemBadge({ item }: { item: NavItem }) {
  return item.badge === 'offers' ? <OffersCount /> : null;
}

function OffersCount() {
  const summary = useOffersSummary();
  const n = summary.data?.actionRequired ?? 0;
  if (n <= 0) return null;
  return (
    <span className="tabular ml-auto inline-flex h-5 min-w-5 items-center justify-center rounded-sm bg-brand px-1.5 font-mono text-[0.6875rem] font-semibold text-on-brand">
      {n > 99 ? '99+' : n}
      <span className="sr-only">{n === 1 ? ' offer needs you' : ' offers need you'}</span>
    </span>
  );
}
