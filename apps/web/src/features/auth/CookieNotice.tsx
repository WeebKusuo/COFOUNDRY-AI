/**
 * The cookies CoFoundry sets, for the account-security page and the sign-in and sign-up screens.
 * Both are strictly necessary for signing in; there are no advertising or analytics cookies.
 * Names follow the server: the `__Host-` names in production, the plain ones on development and
 * test servers (which run without HTTPS).
 */

const COOKIES = [
  {
    name: '__Host-cofoundry',
    devName: 'cofoundry-dev',
    title: 'Session',
    body: 'Keeps you signed in. It stops working after 30 minutes without activity, and after 8 hours at most.',
  },
  {
    name: '__Host-cofoundry-device',
    devName: 'cofoundry-device',
    title: 'Device',
    body: 'Remembers the browsers you signed in on, for one year, so strangers guessing your password from elsewhere can’t lock you out, and so we can tell you about sign-ins from a new browser or device. It can’t sign anyone in by itself.',
  },
] as const;

export function CookieList() {
  return (
    <div className="flex flex-col gap-3 text-sm">
      <ul aria-label="Cookies we use" className="flex flex-col gap-3">
        {COOKIES.map((c) => (
          <li key={c.name} className="rounded-sm border border-line p-3">
            <p className="font-medium text-ink">
              {c.title} cookie: <code className="font-mono text-xs break-all">{c.name}</code>
            </p>
            <p className="mt-1 text-ink-muted">{c.body}</p>
            <p className="mt-1 text-xs text-ink-muted">
              Strictly necessary · HttpOnly, so page scripts can’t read it · called{' '}
              <code className="font-mono break-all">{c.devName}</code> on development servers
            </p>
          </li>
        ))}
      </ul>
      <p className="text-ink-muted">
        Both are needed to sign in, so there is no setting to turn them off. We don’t use
        advertising or analytics cookies. Your light or dark theme choice is kept in this browser’s
        local storage, not in a cookie.
      </p>
    </div>
  );
}

/** Collapsed cookie notice for the signed-out account screens. */
export function CookieNotice() {
  return (
    <details>
      <summary className="cursor-pointer rounded-sm font-medium text-ink underline decoration-line-strong underline-offset-4 hover:decoration-ink">
        Cookies we use
      </summary>
      <div className="mt-3">
        <CookieList />
      </div>
    </details>
  );
}
