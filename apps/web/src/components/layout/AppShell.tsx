import { useEffect, useId, useState } from 'react';
import { NavLink, Outlet, useLocation } from 'react-router';
import { LogOut, Menu, X } from 'lucide-react';
import { USER_ROLES, type SessionUser } from '@cofoundry/shared';
import { useAuth } from '../../lib/auth';
import { Badge, Button } from '../ui';
import { Logo } from '../brand/Logo';
import { cn } from '../../lib/cn';
import {
  NAV_GROUPS,
  WORKSPACES,
  workspaceHref,
  type WorkspaceDefinition,
} from '../../features/workspace/nav';
import { NavItemBadge } from '../../features/workspace/NavBadge';
import { ApiStatus } from './ApiStatus';
import { SkipLink } from './SkipLink';

const ROLE_LABEL = {
  founder: 'Founder',
  candidate: 'Candidate',
  moderator: 'Moderator',
  admin: 'Admin',
} as const;

function SideNav({
  def,
  user,
  onNavigate,
}: {
  def: WorkspaceDefinition;
  user: SessionUser;
  onNavigate?: () => void;
}) {
  const otherRoles = USER_ROLES.filter((r) => r !== def.role && user.roles.includes(r));
  const groups = NAV_GROUPS.map((g) => ({
    ...g,
    items: def.nav.filter((item) => item.group === g.id),
  })).filter((g) => g.items.length > 0);
  return (
    <nav aria-label={`${ROLE_LABEL[def.role]} navigation`} className="flex flex-col gap-7">
      {groups.map((group) => (
        <div key={group.id}>
          <p className="px-3 pb-2 text-[0.8125rem] font-medium text-ink-faint">{group.label}</p>
          <ul className="flex flex-col gap-px">
            {group.items.map((item) => {
              const Icon = item.icon;
              return (
                <li key={item.path}>
                  <NavLink
                    to={workspaceHref(def, item)}
                    end={item.path === ''}
                    onClick={onNavigate}
                    className={({ isActive }) =>
                      cn(
                        'relative flex h-10 items-center gap-3 rounded-sm px-3 text-[0.9375rem] transition-colors',
                        isActive
                          ? 'bg-surface font-medium text-ink before:absolute before:inset-y-2 before:left-0 before:w-0.5 before:rounded-full before:bg-brand'
                          : 'text-ink-muted hover:bg-surface hover:text-ink',
                      )
                    }
                  >
                    {({ isActive }) => (
                      <>
                        <Icon
                          className={cn(
                            'size-[1.125rem]',
                            isActive ? 'text-brand' : 'text-ink-faint',
                          )}
                          aria-hidden="true"
                        />
                        {item.label}
                        <NavItemBadge item={item} />
                      </>
                    )}
                  </NavLink>
                </li>
              );
            })}
          </ul>
        </div>
      ))}
      {otherRoles.length > 0 ? (
        <div className="border-t border-line pt-4">
          <p className="px-3 pb-2 text-[0.8125rem] font-medium text-ink-faint">
            Your other workspaces
          </p>
          <ul className="flex flex-col gap-px">
            {otherRoles.map((role) => (
              <li key={role}>
                <NavLink
                  to={WORKSPACES[role].basePath}
                  onClick={onNavigate}
                  className="flex h-10 items-center rounded-sm px-3 text-[0.9375rem] text-ink-muted hover:bg-surface hover:text-ink"
                >
                  {ROLE_LABEL[role]}
                </NavLink>
              </li>
            ))}
          </ul>
        </div>
      ) : null}
    </nav>
  );
}

function SignOutButton({ compact = false }: { compact?: boolean }) {
  const { signOut } = useAuth();
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  const onClick = async () => {
    setBusy(true);
    setFailed(false);
    try {
      // The route guard then redirects to the sign-in page with a "signed out" notice.
      await signOut();
    } catch {
      setFailed(true);
      setBusy(false);
    }
  };
  return (
    <span className="inline-flex items-center gap-2">
      {failed ? (
        <span role="alert" className="text-sm text-danger">
          Couldn’t sign out. Try again.
        </span>
      ) : null}
      <Button
        variant={compact ? 'secondary' : 'ghost'}
        size="sm"
        loading={busy}
        onClick={onClick}
        icon={<LogOut className="size-4" aria-hidden="true" />}
      >
        Sign out
      </Button>
    </span>
  );
}

/**
 * Signed-in application frame shared by the founder, candidate, moderator and admin workspaces. Rendered
 * only inside <RequireRole>, so a user is always present.
 */
export function AppShell({ role }: { role: keyof typeof WORKSPACES }) {
  const def = WORKSPACES[role];
  const { user } = useAuth();
  const [menuOpen, setMenuOpen] = useState(false);
  const menuId = useId();
  const location = useLocation();

  // Close the mobile menu on navigation and on Escape.
  useEffect(() => setMenuOpen(false), [location.pathname]);
  useEffect(() => {
    if (!menuOpen) return;
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && setMenuOpen(false);
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [menuOpen]);

  if (!user) return null; // RequireRole renders the shell only for a signed-in user.

  return (
    <div className="min-h-dvh bg-canvas">
      <SkipLink />
      <header className="sticky top-0 z-30 border-b border-line bg-canvas/95 backdrop-blur print:hidden">
        <div className="flex h-14 items-center gap-3 px-4 sm:px-6">
          <button
            type="button"
            className="inline-flex size-10 items-center justify-center rounded-sm text-ink hover:bg-surface lg:hidden"
            aria-expanded={menuOpen}
            aria-controls={menuId}
            aria-label={menuOpen ? 'Close navigation' : 'Open navigation'}
            onClick={() => setMenuOpen((v) => !v)}
          >
            {menuOpen ? (
              <X className="size-5" aria-hidden="true" />
            ) : (
              <Menu className="size-5" aria-hidden="true" />
            )}
          </button>
          <Logo />
          <span className="label-tag hidden rounded-sm border border-brand/35 bg-brand-soft px-1.5 py-0.5 text-brand sm:inline">
            {ROLE_LABEL[role]}
          </span>
          <div className="ml-auto flex items-center gap-4">
            <ApiStatus className="hidden xl:inline-flex" />
            <span className="hidden h-6 w-px bg-line xl:block" aria-hidden="true" />
            <span className="hidden text-right leading-tight md:block">
              <span className="block text-sm font-medium text-ink">{user.displayName}</span>
              <span className="block font-mono text-[0.6875rem] text-ink-faint">{user.email}</span>
            </span>
            <span className="max-sm:hidden">
              <SignOutButton />
            </span>
          </div>
        </div>
        {user.accountMode === 'demo' ? (
          <div className="flex flex-wrap items-center gap-2 border-t border-line bg-caution-soft/60 px-4 py-1.5 text-xs text-ink-muted sm:px-6">
            <Badge tone="caution">Demo account</Badge>
            <span>This is a shared, seeded identity. Don’t enter real personal information.</span>
          </div>
        ) : null}
        {menuOpen ? (
          <div
            id={menuId}
            className="max-h-[70dvh] overflow-y-auto border-t border-line bg-canvas px-3 py-4 lg:hidden"
          >
            <SideNav def={def} user={user} onNavigate={() => setMenuOpen(false)} />
            <div className="mt-4 flex flex-wrap items-center justify-between gap-3 border-t border-line px-3 pt-4 sm:hidden">
              <span className="text-sm">
                <span className="block font-medium text-ink">{user.displayName}</span>
                <span className="block font-mono text-[0.6875rem] text-ink-faint">
                  {user.email}
                </span>
              </span>
              <SignOutButton compact />
            </div>
          </div>
        ) : null}
      </header>

      <div className="flex">
        <aside className="sticky top-24 hidden h-[calc(100dvh-6rem)] w-64 shrink-0 overflow-y-auto border-r border-line px-3 py-6 lg:block print:hidden">
          <SideNav def={def} user={user} />
        </aside>

        <main
          id="main"
          tabIndex={-1}
          className="min-w-0 flex-1 px-4 py-8 sm:px-8 lg:px-12 lg:py-10"
        >
          <div className="mx-auto max-w-[1120px]">
            <Outlet />
          </div>
        </main>
      </div>
    </div>
  );
}
