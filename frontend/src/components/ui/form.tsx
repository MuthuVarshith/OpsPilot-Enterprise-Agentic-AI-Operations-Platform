import { useId, type ComponentProps, type ReactNode } from 'react'
import { cn } from '@/lib/utils'

const control = 'w-full rounded-md border border-muted-foreground/45 bg-surface px-3 text-sm placeholder:text-muted-foreground disabled:opacity-60 aria-invalid:border-critical'

export const Input = ({ className, ...props }: ComponentProps<'input'>) => <input className={cn(control, 'h-9', className)} {...props} />
export const Textarea = ({ className, ...props }: ComponentProps<'textarea'>) => <textarea className={cn(control, 'min-h-24 py-2', className)} {...props} />
export const Select = ({ className, ...props }: ComponentProps<'select'>) => <select className={cn(control, 'h-9 pr-8', className)} {...props} />

export function Field({ label, hint, error, className, children }: {
  label: string; hint?: string; error?: string; className?: string
  children: (props: { id: string; 'aria-describedby'?: string; 'aria-invalid'?: boolean }) => ReactNode
}) {
  const id = useId()
  const note = error ?? hint
  return (
    <div className={cn('grid gap-1.5', className)}>
      <label htmlFor={id} className="text-sm font-medium">{label}</label>
      {children({ id, 'aria-describedby': note ? `${id}-note` : undefined, 'aria-invalid': error ? true : undefined })}
      {note && <p id={`${id}-note`} className={cn('text-sm', error ? 'text-critical' : 'text-muted-foreground')}>{note}</p>}
    </div>
  )
}
