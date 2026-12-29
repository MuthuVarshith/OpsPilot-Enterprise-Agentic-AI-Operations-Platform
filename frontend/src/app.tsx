import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { lazy, Suspense } from 'react'
import { BrowserRouter, Link, Route, Routes } from 'react-router'
import { Toaster } from 'sonner'
import { Loading, PageHeader } from '@/components/common'
import { AuthProvider, useAuth } from '@/hooks/use-auth'
import { AppLayout } from '@/layouts/app-layout'
import { LoginPage } from '@/pages/login'
import { ApiError } from '@/services/api'

const OverviewPage = lazy(() => import('@/pages/overview'))
const IncidentsPage = lazy(() => import('@/pages/incidents'))
const IncidentPage = lazy(() => import('@/pages/incident'))
const BugsPage = lazy(() => import('@/pages/bugs'))
const InvestigationsPage = lazy(() => import('@/pages/investigations'))
const WorkspacePage = lazy(() => import('@/pages/workspace'))
const ApprovalsPage = lazy(() => import('@/pages/approvals'))
const KnowledgePage = lazy(() => import('@/pages/knowledge'))
const IntegrationsPage = lazy(() => import('@/pages/integrations'))
const AuditPage = lazy(() => import('@/pages/audit'))
const SettingsPage = lazy(() => import('@/pages/settings'))

const client = new QueryClient({
  defaultOptions: {
    queries: { retry: (count, error) => count < 2 && !(error instanceof ApiError && error.status >= 400 && error.status < 500) },
  },
})

const NotFound = () => (
  <PageHeader title="This page does not exist" description={<Link className="underline" to="/">Go to the overview</Link>} />
)

function Pages() {
  const { user, ready } = useAuth()
  if (!ready) return <Loading />
  if (!user) return <LoginPage />
  return (
    <Suspense fallback={<Loading />}>
      <Routes>
        <Route element={<AppLayout />}>
          <Route index element={<OverviewPage />} />
          <Route path="incidents" element={<IncidentsPage />} />
          <Route path="incidents/:id" element={<IncidentPage />} />
          <Route path="bugs" element={<BugsPage />} />
          <Route path="investigations" element={<InvestigationsPage />} />
          <Route path="investigations/:id" element={<WorkspacePage />} />
          <Route path="approvals" element={<ApprovalsPage />} />
          <Route path="knowledge" element={<KnowledgePage />} />
          <Route path="integrations" element={<IntegrationsPage />} />
          <Route path="audit" element={<AuditPage />} />
          <Route path="settings" element={<SettingsPage />} />
          <Route path="*" element={<NotFound />} />
        </Route>
      </Routes>
    </Suspense>
  )
}

export function App() {
  return (
    <QueryClientProvider client={client}>
      <AuthProvider>
        <BrowserRouter><Pages /></BrowserRouter>
        <Toaster position="bottom-right" toastOptions={{ style: { background: 'var(--surface)', color: 'var(--foreground)', borderColor: 'var(--border)' } }} />
      </AuthProvider>
    </QueryClientProvider>
  )
}
