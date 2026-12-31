import { createBrowserRouter } from 'react-router'
import { AskAnzmaPage } from '@/features/support/AskAnzmaPage'
import { SetupPage } from '@/features/setup/SetupPage'
import { RouteError } from '@/components/states'
import { AppShell } from '@/components/shell/AppShell'
import { AuditPage } from '@/features/admin/AuditPage'
import { RolesPage } from '@/features/admin/RolesPage'
import { UsersPage } from '@/features/admin/UsersPage'
import { AccountPage } from '@/features/account/AccountPage'
import { AnalyticsPage } from '@/features/analytics/AnalyticsPage'
import { AlertsPage } from '@/features/alerts/AlertsPage'
import { AuthGuard } from '@/features/auth/AuthGuard'
import { ForgotPasswordPage } from '@/features/auth/ForgotPasswordPage'
import { LoginPage } from '@/features/auth/LoginPage'
import { SetPasswordPage } from '@/features/auth/SetPasswordPage'
import { ChatPage } from '@/features/chat/ChatPage'
import { FreshnessPage } from '@/features/freshness/FreshnessPage'
import { DeviceProblemsPage } from '@/features/devices/DeviceProblemsPage'
import { EquipmentPage } from '@/features/equipment/EquipmentPage'
import { IncidentsPage } from '@/features/incidents/IncidentsPage'
import { DashboardsPage } from '@/features/dashboards/DashboardsPage'
import { ConnectionDetailPage } from '@/features/connections/ConnectionDetailPage'
import { ConnectionsPage } from '@/features/connections/ConnectionsPage'
import { ConnectionWizardPage } from '@/features/connections/ConnectionWizardPage'
import { OverviewPage } from '@/features/overview/OverviewPage'
import { TeamsPage } from '@/features/teams/TeamsPage'
import { MyTicketsPage } from '@/features/tickets/MyTicketsPage'
import { TicketsPage } from '@/features/tickets/TicketsPage'
import { ModuleGuard } from '@/features/shared/ModuleGuard'
import { PlaceholderPage } from '@/features/shared/PlaceholderPage'

export const router = createBrowserRouter([
  {
    errorElement: <RouteError />,
    children: [
  { path: '/login', element: <LoginPage /> },
  // Public account pages: outside the auth guard and the shell.
  { path: '/forgot-password', element: <ForgotPasswordPage /> },
  { path: '/reset-password', element: <SetPasswordPage purpose="reset" /> },
  { path: '/accept-invite', element: <SetPasswordPage purpose="accept" /> },
  // The address invitation emails use (INVITATION_ACCEPT_PATH default).
  { path: '/accept-invitation', element: <SetPasswordPage purpose="accept" /> },
  {
    element: <AuthGuard />,
    children: [
      {
        element: <AppShell />,
        children: [
          { index: true, element: <OverviewPage /> },
          { path: 'dashboards', element: <DashboardsPage /> },
          { path: 'dashboards/:id', element: <OverviewPage /> },
          { path: 'alerts', element: <ModuleGuard module="alerts"><AlertsPage /></ModuleGuard> },
          { path: 'incidents', element: <ModuleGuard module="incidents"><IncidentsPage /></ModuleGuard> },
          { path: 'tickets', element: <TicketsPage /> },
          { path: 'tickets/mine', element: <MyTicketsPage /> },
          { path: 'equipment', element: <ModuleGuard module="equipment"><EquipmentPage /></ModuleGuard> },
          { path: 'device-problems', element: <ModuleGuard module="equipment"><DeviceProblemsPage /></ModuleGuard> },
          { path: 'freshness', element: <ModuleGuard module="freshness"><FreshnessPage /></ModuleGuard> },
          { path: 'analytics', element: <ModuleGuard module="analytics"><AnalyticsPage /></ModuleGuard> },
          { path: 'chat', element: <ModuleGuard module="chat"><ChatPage /></ModuleGuard> },
          { path: 'connections', element: <ConnectionsPage /> },
          { path: 'connections/new', element: <ConnectionWizardPage /> },
          { path: 'connections/:id', element: <ConnectionDetailPage /> },
          { path: 'connections/:id/edit', element: <ConnectionWizardPage /> },
          { path: 'support', element: <AskAnzmaPage /> },
          { path: 'account', element: <AccountPage /> },
          { path: 'admin/users', element: <UsersPage /> },
          { path: 'admin/roles', element: <RolesPage /> },
          { path: 'admin/teams', element: <TeamsPage /> },
          { path: 'admin/setup', element: <SetupPage /> },
          { path: 'admin/audit', element: <AuditPage /> },
          { path: '*', element: <PlaceholderPage title="page.notfound.title" empty="page.notfound.empty" /> },
        ],
      },
    ],
  },
    ],
  },
], { basename: import.meta.env.BASE_URL })
