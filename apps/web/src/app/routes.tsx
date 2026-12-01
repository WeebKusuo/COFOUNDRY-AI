import type { RouteObject } from 'react-router';
import { USER_ROLES } from '@cofoundry/shared';
import { AppShell } from '../components/layout/AppShell';
import { PublicLayout } from '../components/layout/PublicLayout';
import { LandingPage } from '../features/landing/LandingPage';
import { DesignSystemPage } from '../features/design-system/DesignSystemPage';
import { NotFoundPage } from '../features/NotFoundPage';
import { WORKSPACES } from '../features/workspace/nav';
import { PlannedScreen, WorkspaceHome } from '../features/workspace/WorkspacePages';
import { SignInPage } from '../features/auth/SignInPage';
import { SignUpPage } from '../features/auth/SignUpPage';
import {
  ForgotPasswordPage,
  ResetPasswordPage,
  VerifyEmailPage,
} from '../features/auth/EmailLinkPages';
import { RequireRole } from '../features/auth/RequireRole';
import { CandidateProfilePage } from '../features/profile/CandidateProfilePage';
import { FounderProfilePage } from '../features/profile/FounderProfilePage';
import { BriefsListPage } from '../features/briefs/BriefsListPage';
import { BriefEditorPage } from '../features/briefs/BriefEditorPage';
import { RecommendationsPage } from '../features/recommendations/RecommendationsPage';
import { InterviewListPage } from '../features/interviews/InterviewListPage';
import { CandidateInterviewPage } from '../features/interviews/CandidateInterviewPage';
import { FounderInterviewPage } from '../features/interviews/FounderInterviewPage';
import { PreparePage } from '../features/interviews/PreparePage';
import { InterviewRoomPage } from '../features/interviews/InterviewRoom';
import { CandidateInboxPage } from '../features/collaboration/CandidateInboxPage';
import { RequestDetailPage, SentRequestsPage } from '../features/collaboration/RequestPages';
import { MatchDetailPage, MatchListPage } from '../features/collaboration/MatchPages';
import { SafetyPage } from '../features/safety/SafetyPage';
import { CaseDetailPage, CaseQueuePage } from '../features/safety/ModerationPages';
import { SecurityPage } from '../features/account/SecurityPage';
import { WalletPage } from '../features/wallet/WalletPage';
import { ReceiptPage } from '../features/wallet/ReceiptPage';
import { PlanPage } from '../features/billing/PlanPage';
import { OffersListPage } from '../features/offers/OffersPages';
import { OfferDetailPage } from '../features/offers/OfferDetailPage';
import { NewOfferPage } from '../features/offers/NewOfferPage';
import { AdminPaymentsPage, AdminUsersPage, AuditLogPage } from '../features/admin/AdminPages';
import { DisputeDetailPage, DisputesPage } from '../features/admin/DisputePages';
import { RouteErrorPage } from './ErrorBoundary';
import type { ReactElement } from 'react';
import type { UserRole } from '@cofoundry/shared';

/** Screens built so far; every other nav destination renders the "not available yet" state. */
const SCREENS: Partial<Record<UserRole, Record<string, ReactElement>>> = {
  candidate: {
    profile: <CandidateProfilePage />,
    inbox: <CandidateInboxPage />,
    matches: <MatchListPage viewer="candidate" />,
    offers: <OffersListPage viewer="candidate" />,
    wallet: <WalletPage viewer="candidate" />,
    account: <SafetyPage />,
  },
  founder: {
    profile: <FounderProfilePage />,
    briefs: <BriefsListPage />,
    candidates: <RecommendationsPage />,
    interviews: <InterviewListPage viewer="founder" />,
    requests: <SentRequestsPage />,
    matches: <MatchListPage viewer="founder" />,
    offers: <OffersListPage viewer="founder" />,
    wallet: <WalletPage viewer="founder" />,
    plan: <PlanPage />,
    account: <SafetyPage />,
  },
  moderator: {
    cases: <CaseQueuePage />,
    account: <SecurityPage />,
  },
  admin: {
    users: <AdminUsersPage />,
    audit: <AuditLogPage />,
    payments: <AdminPaymentsPage />,
    disputes: <DisputesPage />,
    account: <SecurityPage />,
  },
};

/** Detail routes below a nav destination (not nav items themselves). */
const DETAIL_ROUTES: Partial<Record<UserRole, RouteObject[]>> = {
  founder: [
    { path: 'briefs/:briefId', element: <BriefEditorPage /> },
    { path: 'interviews/:interviewId', element: <FounderInterviewPage /> },
    { path: 'requests/:requestId', element: <RequestDetailPage /> },
    { path: 'matches/:matchId', element: <MatchDetailPage /> },
    { path: 'offers/new', element: <NewOfferPage /> },
    { path: 'offers/:offerId', element: <OfferDetailPage viewer="founder" /> },
    { path: 'wallet/receipts/:orderId', element: <ReceiptPage /> },
  ],
  candidate: [
    { path: 'inbox/:interviewId', element: <CandidateInterviewPage /> },
    { path: 'interviews/:interviewId/prepare', element: <PreparePage /> },
    { path: 'interviews/:interviewId/room', element: <InterviewRoomPage /> },
    { path: 'requests/:requestId', element: <RequestDetailPage /> },
    { path: 'matches/:matchId', element: <MatchDetailPage /> },
    { path: 'offers/:offerId', element: <OfferDetailPage viewer="candidate" /> },
  ],
  moderator: [{ path: 'cases/:caseId', element: <CaseDetailPage /> }],
  admin: [{ path: 'disputes/:offerId', element: <DisputeDetailPage /> }],
};

/**
 * Route table. Workspace routes are generated from the navigation config so every nav item has a
 * reachable screen. Workspaces render only for a signed-in user holding that role; the server
 * enforces the same rules on every API route.
 */
const pageRoutes: RouteObject[] = [
  // The landing page brings its own header and footer (dark editorial template).
  { path: '/', element: <LandingPage /> },
  {
    element: <PublicLayout />,
    children: [{ path: 'design-system', element: <DesignSystemPage /> }],
  },
  { path: '/sign-in', element: <SignInPage /> },
  { path: '/sign-up', element: <SignUpPage /> },
  { path: '/verify-email', element: <VerifyEmailPage /> },
  { path: '/forgot-password', element: <ForgotPasswordPage /> },
  { path: '/reset-password', element: <ResetPasswordPage /> },
  ...USER_ROLES.map((role): RouteObject => ({
    path: WORKSPACES[role].basePath,
    element: (
      <RequireRole role={role}>
        <AppShell role={role} />
      </RequireRole>
    ),
    children: [
      ...WORKSPACES[role].nav.map((item): RouteObject =>
        item.path === ''
          ? { index: true, element: <WorkspaceHome role={role} /> }
          : {
              path: item.path,
              element: SCREENS[role]?.[item.path] ?? <PlannedScreen role={role} item={item} />,
            },
      ),
      ...(DETAIL_ROUTES[role] ?? []),
    ],
  })),
  {
    element: <PublicLayout />,
    children: [{ path: '*', element: <NotFoundPage /> }],
  },
];

/** A pathless root: a crash in any screen renders the branded error page and is reported. */
export const routes: RouteObject[] = [{ errorElement: <RouteErrorPage />, children: pageRoutes }];
