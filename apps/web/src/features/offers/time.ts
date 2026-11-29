/**
 * Time left until a server deadline, for countdowns next to the absolute date: "6 days left",
 * "5 hours left", "less than an hour left". Null once the deadline has passed (or is missing);
 * the server enforces every deadline, this is only a reading aid.
 */
export function timeLeft(iso: string | null | undefined, now: number = Date.now()): string | null {
  if (!iso) return null;
  const ms = new Date(iso).getTime() - now;
  if (!Number.isFinite(ms) || ms <= 0) return null;
  const hours = Math.floor(ms / 3_600_000);
  if (hours >= 24) {
    const days = Math.floor(hours / 24);
    return `${days} day${days === 1 ? '' : 's'} left`;
  }
  if (hours >= 1) return `${hours} hour${hours === 1 ? '' : 's'} left`;
  return 'less than an hour left';
}
