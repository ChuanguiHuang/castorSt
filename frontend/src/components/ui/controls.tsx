import { forwardRef, type ComponentProps, type ReactElement, type ReactNode } from 'react'
import * as Popover from '@radix-ui/react-popover'
import { cva, type VariantProps } from 'class-variance-authority'
import { clsx } from 'clsx'
import { twMerge } from 'tailwind-merge'

const buttonVariants = cva(
  'inline-flex shrink-0 items-center justify-center gap-1.5 rounded-lg transition-colors disabled:pointer-events-none disabled:opacity-35',
  {
    variants: {
      variant: {
        ghost: 'text-secondary hover:bg-muted hover:text-foreground',
        outline: 'border border-line bg-surface text-secondary hover:bg-muted',
        soft: 'text-primary bg-accent hover:brightness-95',
      },
      size: { icon: 'size-8', sm: 'h-8 px-2.5 text-[13px] font-medium' },
    },
    defaultVariants: { variant: 'ghost', size: 'icon' },
  },
)

type ButtonProps = ComponentProps<'button'> & VariantProps<typeof buttonVariants>
export const Button = forwardRef<HTMLButtonElement, ButtonProps>(
  ({ variant, size, className, title, ...props }, ref) => (
    <button type="button" ref={ref} title={title} aria-label={title}
      className={twMerge(clsx(buttonVariants({ variant, size }), className))} {...props} />
  ),
)

export function Menu({ trigger, children, align = 'end', label, open, onOpenChange }: {
  trigger: ReactElement
  children: ReactNode
  align?: 'start' | 'end'
  label: string
  open?: boolean
  onOpenChange?: (value: boolean) => void
}) {
  return (
    <Popover.Root open={open} onOpenChange={onOpenChange}>
      <Popover.Trigger asChild>{trigger}</Popover.Trigger>
      <Popover.Portal>
        <Popover.Content aria-label={label} sideOffset={6} align={align} collisionPadding={12}
          className="popover z-50 rounded-xl border border-line bg-surface p-1.5 text-sm text-foreground">
          {children}
        </Popover.Content>
      </Popover.Portal>
    </Popover.Root>
  )
}

export function MenuItem({ children, ...props }: ComponentProps<'button'>) {
  return <Popover.Close asChild><button className="menu-item" {...props}>{children}</button></Popover.Close>
}

export function Notice({ error, retry }: { error: Error, retry: () => void }) {
  return <div role="alert" className="m-auto p-6 text-center text-sm text-secondary">
    <p className="mb-3">{error.message}</p>
    <Button variant="outline" size="sm" onClick={retry}>重试</Button>
  </div>
}
