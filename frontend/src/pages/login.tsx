import { useState, type FormEvent } from 'react'
import { Button } from '@/components/ui/button'
import { Field, Input } from '@/components/ui/form'
import { useAuth } from '@/hooks/use-auth'
import { Mark } from '@/layouts/app-layout'
import { errorText } from '@/services/api'

export function LoginPage() {
  const { login } = useAuth()
  const [error, setError] = useState('')
  const [pending, setPending] = useState(false)

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    setPending(true)
    setError('')
    try {
      await login(String(form.get('email')), String(form.get('password')))
    } catch (e) {
      setError(errorText(e))
      setPending(false)
    }
  }

  return (
    <main className="grid min-h-dvh content-center px-6 py-10 sm:px-[12vw]">
      <div className="w-full max-w-sm">
        <Mark className="mb-5 size-11 text-primary" />
        <h1 className="text-2xl">Sign in to OpsPilot</h1>
        <p className="mt-1 mb-6 text-muted-foreground">Investigate incidents, approve fixes and check that they worked.</p>
        <form onSubmit={submit} className="grid gap-4">
          <Field label="Email">{(p) => <Input {...p} name="email" type="email" autoComplete="username" required autoFocus />}</Field>
          <Field label="Password">{(p) => <Input {...p} name="password" type="password" autoComplete="current-password" required />}</Field>
          {error && <p role="alert" className="text-sm text-critical">{error}</p>}
          <Button type="submit" pending={pending}>Sign in</Button>
        </form>
      </div>
    </main>
  )
}
