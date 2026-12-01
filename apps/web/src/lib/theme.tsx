import { createContext, useContext, useEffect, useMemo } from 'react';
import type { ReactNode } from 'react';

export type ThemePreference = 'light' | 'dark' | 'system';
export type ResolvedTheme = 'light' | 'dark';

interface ThemeContextValue {
  preference: ThemePreference;
  resolved: ResolvedTheme;
  setPreference: (preference: ThemePreference) => void;
}

const ThemeContext = createContext<ThemeContextValue | null>(null);

/**
 * The application is dark-only (design/redesign/REDESIGN_AUDIT.md §0, decision 5): there is no
 * theme choice, and any preference saved by an earlier version is ignored. The context keeps its
 * shape so consumers (the code editor picks its Monaco theme from `resolved`) need no change.
 */
const DARK: ThemeContextValue = {
  preference: 'dark',
  resolved: 'dark',
  setPreference: () => undefined,
};

/** Key an earlier version used to remember the theme choice in local storage. */
const LEGACY_STORAGE_KEY = 'cofoundry-theme';

export function ThemeProvider({ children }: { children: ReactNode }) {
  useEffect(() => {
    document.documentElement.setAttribute('data-theme', 'dark');
    // Nothing is kept in local storage any more (the cookie notice says so): drop the old value.
    try {
      window.localStorage.removeItem(LEGACY_STORAGE_KEY);
    } catch {
      /* storage unavailable: nothing to remove */
    }
  }, []);
  const value = useMemo(() => DARK, []);
  return <ThemeContext.Provider value={value}>{children}</ThemeContext.Provider>;
}

export function useTheme(): ThemeContextValue {
  const ctx = useContext(ThemeContext);
  if (!ctx) throw new Error('useTheme must be used inside <ThemeProvider>.');
  return ctx;
}
