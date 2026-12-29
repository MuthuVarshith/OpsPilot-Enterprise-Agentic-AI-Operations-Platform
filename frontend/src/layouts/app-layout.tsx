import {
  BookOpen, Bug, ClipboardList, Gauge, LogOut, Menu, Moon, Plug, ScrollText, Settings, ShieldCheck, Sun, Waypoints, X, type LucideIcon,
} from 'lucide-react'
import { useEffect, useState } from 'react'
import { NavLink, Outlet, useLocation } from 'react-router'
import { Button } from '@/components/ui/button'
import { useAuth } from '@/hooks/use-auth'
import { useApprovals, useSystem } from '@/hooks/queries'
import { cn, label } from '@/lib/utils'

const NAV: { to: string; text: string; icon: LucideIcon; permission?: string }[] = [
  { to: '/', text: 'Overview', icon: Gauge },
  { to: '/incidents', text: 'Incidents', icon: ClipboardList },
  { to: '/bugs', text: 'Bug tickets', icon: Bug },
  { to: '/investigations', text: 'Investigations', icon: Waypoints },
  { to: '/approvals', text: 'Approvals', icon: ShieldCheck, permission: 'approvals:read' },
  { to: '/knowledge', text: 'Knowledge base', icon: BookOpen },
  { to: '/integrations', text: 'Integrations', icon: Plug, permission: 'integrations:read' },
  { to: '/audit', text: 'Audit log', icon: ScrollText, permission: 'audit:read' },
  { to: '/settings', text: 'Settings', icon: Settings },
]

export const Mark = ({ className }: { className?: string }) => (
  <svg viewBox="0 0 32 32" className={className} aria-hidden>
    <path d="M4 9h11M10 16h14M17 23h11" stroke="currentColor" strokeWidth="4" strokeLinecap="round" />
  </svg>
)

function ThemeToggle() {
  const [dark, setDark] = useState(() => document.documentElement.classList.contains('dark'))
  const toggle = () => {
    document.documentElement.classList.toggle('dark', !dark)
    localStorage.setItem('opspilot-theme', dark ? 'light' : 'dark')
    setDark(!dark)
  }
  return (
    <Button variant="ghost" size="icon" onClick={toggle} aria-label={dark ? 'Use the light theme' : 'Use the dark theme'}>
      {dark ? <Sun aria-hidden /> : <Moon aria-hidden />}
    </Button>
  )
}

export function AppLayout() {
  const { user, can, logout } = useAuth()
  const [open, setOpen] = useState(false)
  const location = useLocation()
  const pending = useApprovals({ status: 'pending', limit: 1 }).data?.total ?? 0
  const llm = useSystem().data?.llm
  const notice = llm?.notice ?? (llm?.providers[0]?.mocked ? 'The agents run on a built-in rule engine, not a language model. Add a free Gemini or NVIDIA key on the server to use a real one.' : null)
  useEffect(() => setOpen(false), [location.pathname])

  return (
    <div className="min-h-dvh lg:grid lg:grid-cols-[14.5rem_minmax(0,1fr)]">
      <a href="#main" className="sr-only z-50 bg-surface px-3 py-2 focus:not-sr-only focus:fixed focus:top-2 focus:left-2">Skip to content</a>
      <div className="flex items-center justify-between border-b bg-surface px-4 py-2 lg:hidden">
        <span className="flex items-center gap-2 font-semibold"><Mark className="size-6 text-primary" /> OpsPilot</span>
        <Button variant="ghost" size="icon" onClick={() => setOpen(!open)} aria-expanded={open} aria-controls="nav" aria-label={open ? 'Close menu' : 'Open menu'}>
          {open ? <X aria-hidden /> : <Menu aria-hidden />}
        </Button>
      </div>
      <aside id="nav" className={cn('flex-col border-r bg-surface lg:sticky lg:top-0 lg:flex lg:h-dvh', open ? 'flex' : 'hidden')}>
        <div className="hidden items-center gap-2 px-5 pt-5 pb-4 text-lg font-semibold tracking-tight lg:flex"><Mark className="size-6 text-primary" /> OpsPilot</div>
        <nav aria-label="Main" className="grid gap-0.5 px-2.5 py-2">
          {NAV.filter((n) => !n.permission || can(n.permission)).map(({ to, text, icon: Icon }) => (
            <NavLink key={to} to={to} end={to === '/'}
              className={({ isActive }) => cn('flex items-center gap-2.5 rounded-md px-2.5 py-2 text-[0.9375rem]', isActive ? 'bg-primary-soft font-semibold text-primary' : 'hover:bg-foreground/5')}>
              <Icon className="size-[1.125rem]" aria-hidden />
              {text}
              {to === '/approvals' && pending > 0 && (
                <span className="ml-auto min-w-5 rounded-sm bg-warning-soft px-1.5 text-center text-sm font-semibold text-warning">{pending}<span className="sr-only"> waiting</span></span>
              )}
            </NavLink>
          ))}
        </nav>
        <div className="mt-auto flex items-center gap-1 border-t p-3">
          <div className="min-w-0 flex-1 px-1.5 text-sm leading-tight">
            <p className="truncate font-medium">{user?.full_name}</p>
            <p className="text-muted-foreground">{label(user?.role)}</p>
          </div>
          <ThemeToggle />
          <Button variant="ghost" size="icon" onClick={() => void logout()} aria-label="Sign out"><LogOut aria-hidden /></Button>
        </div>
      </aside>
      <div className="min-w-0">
        {notice && <p className="border-b border-dashed border-hypothesis bg-surface px-4 py-2 text-sm lg:px-8">{notice}</p>}
        <main id="main" tabIndex={-1} className="mx-auto max-w-[100rem] px-4 py-6 outline-none lg:px-8"><Outlet /></main>
      </div>
    </div>
  )
}
