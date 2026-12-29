import { cn } from '@/lib/utils'

interface Edit { path: string; old: string; new: string }
interface NewFile { path: string; content: string }

/** Reads the edits and the new test out of the arguments of a tool call, if it has any. */
export function asChange(args: Record<string, unknown>): { edits: Edit[]; test: NewFile | null } | null {
  const edits = Array.isArray(args.edits) ? (args.edits as Edit[]) : []
  const test = args.test && typeof args.test === 'object' ? (args.test as NewFile) : null
  return edits.length || test ? { edits, test } : null
}

const tone = (line: string) => (line.startsWith('+') ? 'bg-good-soft text-good' : line.startsWith('-') ? 'bg-critical-soft text-critical' : line.startsWith('@@') ? 'text-muted-foreground' : '')
const lines = (text: string) => text.replace(/\n$/, '').split('\n')

export function DiffLines({ items, title }: { items: string[]; title: string }) {
  return (
    <figure className="min-w-0 border">
      <figcaption className="border-b bg-sunken px-3 py-1.5 font-mono text-[0.8125rem] leading-5 break-all">{title}</figcaption>
      <pre tabIndex={0} className="max-h-[28rem] overflow-auto py-1.5 font-mono text-[0.8125rem] leading-5">
        <code className="grid w-max min-w-full">{items.map((line, i) => <span key={i} className={cn('px-3', tone(line))}>{line || ' '}</span>)}</code>
      </pre>
    </figure>
  )
}

/** The exact edits and the new test, as they were handed over. */
export function CodeChange({ edits, test }: { edits: Edit[]; test: NewFile | null }) {
  return (
    <div className="grid min-w-0 gap-3">
      {edits.map((e, i) => <DiffLines key={i} title={e.path} items={[...lines(e.old).map((l) => `- ${l}`), ...(e.new ? lines(e.new).map((l) => `+ ${l}`) : [])]} />)}
      {test && <DiffLines title={`${test.path}, new file`} items={lines(test.content).map((l) => `+ ${l}`)} />}
    </div>
  )
}

/** Splits a unified diff into one block per file. */
export function splitDiff(diff: string): { path: string; lines: string[] }[] {
  const files: { path: string; lines: string[] }[] = []
  const all = lines(diff)
  let hunk = false
  all.forEach((line, i) => {
    if (line.startsWith('--- ') && all[i + 1]?.startsWith('+++ ')) {
      hunk = false
      const isNew = line.includes('/dev/null')
      files.push({ path: all[i + 1]!.slice(4).replace(/^b\//, '') + (isNew ? ', new file' : ''), lines: [] })
    } else if (line.startsWith('@@')) {
      hunk = true
      files.at(-1)?.lines.push(line)
    } else if (hunk) files.at(-1)?.lines.push(line)
  })
  return files
}

export const Diff = ({ text }: { text: string }) => <div className="grid min-w-0 gap-3">{splitDiff(text).map((f) => <DiffLines key={f.path} title={f.path} items={f.lines} />)}</div>
