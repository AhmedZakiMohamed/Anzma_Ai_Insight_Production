import { createBrowserRouter } from 'react-router'
import { AppShell } from '@/components/shell/AppShell'
import { AuthGuard } from '@/features/auth/AuthGuard'
import { LoginPage } from '@/features/auth/LoginPage'
import { PlaceholderPage } from '@/features/shared/PlaceholderPage'

export const router = createBrowserRouter([
  { path: '/login', element: <LoginPage /> },
  {
    element: <AuthGuard />,
    children: [
      {
        element: <AppShell />,
        children: [
          { index: true, element: <PlaceholderPage title="page.overview.title" empty="page.overview.empty" /> },
          { path: 'alerts', element: <PlaceholderPage title="page.alerts.title" empty="page.alerts.empty" /> },
          { path: 'incidents', element: <PlaceholderPage title="page.incidents.title" empty="page.incidents.empty" /> },
          { path: 'equipment', element: <PlaceholderPage title="page.equipment.title" empty="page.equipment.empty" /> },
          { path: 'freshness', element: <PlaceholderPage title="page.freshness.title" empty="page.freshness.empty" /> },
          { path: 'chat', element: <PlaceholderPage title="page.chat.title" empty="page.chat.empty" /> },
          { path: '*', element: <PlaceholderPage title="page.notfound.title" empty="page.notfound.empty" /> },
        ],
      },
    ],
  },
])
