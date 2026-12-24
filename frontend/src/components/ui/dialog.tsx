import { X } from 'lucide-react'
import { Dialog as Primitive } from 'radix-ui'
import type { ReactNode } from 'react'
import { cn } from '@/lib/utils'

export function Dialog({ open, onOpenChange, title, description, side, children }: {
  open: boolean; onOpenChange: (open: boolean) => void; title: string; description?: string; side?: boolean; children: ReactNode
}) {
  return (
    <Primitive.Root open={open} onOpenChange={onOpenChange}>
      <Primitive.Portal>
        <Primitive.Overlay className="fixed inset-0 z-40 bg-[#0c1413]/55" />
        <Primitive.Content
          {...(description ? {} : { 'aria-describedby': undefined })}
          className={cn(
            'fixed z-50 grid gap-4 overflow-y-auto border bg-surface p-5 shadow-xl',
            side
              ? 'inset-y-0 right-0 w-full max-w-2xl content-start'
              : 'top-1/2 left-1/2 max-h-[90vh] w-[calc(100%-2rem)] max-w-lg -translate-x-1/2 -translate-y-1/2 rounded-lg',
          )}
        >
          <div className="pr-8">
            <Primitive.Title className="text-lg">{title}</Primitive.Title>
            {description && <Primitive.Description className="mt-1 text-sm text-muted-foreground">{description}</Primitive.Description>}
          </div>
          {children}
          <Primitive.Close className="absolute top-4 right-4 rounded-sm p-1 hover:bg-foreground/7" aria-label="Close">
            <X className="size-4" aria-hidden />
          </Primitive.Close>
        </Primitive.Content>
      </Primitive.Portal>
    </Primitive.Root>
  )
}
