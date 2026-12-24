import type { ComponentProps } from 'react'
import { cn } from '@/lib/utils'

export const Table = ({ className, ...props }: ComponentProps<'table'>) => (
  <div className="relative overflow-x-auto"><table className={cn('w-full border-collapse text-sm', className)} {...props} /></div>
)
export const Th = ({ className, ...props }: ComponentProps<'th'>) => (
  <th scope="col" className={cn('border-b px-3 py-2 text-left font-medium whitespace-nowrap text-muted-foreground', className)} {...props} />
)
export const Td = ({ className, ...props }: ComponentProps<'td'>) => (
  <td className={cn('border-b border-border/70 px-3 py-2.5 align-top', className)} {...props} />
)
