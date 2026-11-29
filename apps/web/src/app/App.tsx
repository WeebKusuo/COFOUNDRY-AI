import '../lib/error-reporting-install';
import { useState } from 'react';
import { QueryClientProvider } from '@tanstack/react-query';
import { RouterProvider, createBrowserRouter } from 'react-router';
import { ThemeProvider } from '../lib/theme';
import { AuthProvider } from '../lib/auth';
import { createQueryClient } from '../lib/api/query-client';
import { trackRouter } from '../lib/error-reporting';
import { AppErrorBoundary, reportRouterError } from './ErrorBoundary';
import { routes } from './routes';

export function App() {
  const [queryClient] = useState(createQueryClient);
  const [router] = useState(() => {
    const created = createBrowserRouter(routes);
    // Error reports carry the route template on screen (never the URL). Tracked from creation,
    // so a crash during the very first render is attributed too; the app router lives forever.
    trackRouter(created);
    return created;
  });
  return (
    <AppErrorBoundary>
      <ThemeProvider>
        <QueryClientProvider client={queryClient}>
          <AuthProvider>
            <RouterProvider router={router} onError={reportRouterError} />
          </AuthProvider>
        </QueryClientProvider>
      </ThemeProvider>
    </AppErrorBoundary>
  );
}
