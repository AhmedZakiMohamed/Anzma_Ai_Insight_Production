import { Ban, CircleCheck, Hourglass, type LucideIcon } from 'lucide-react'
import type { UserStatus } from '@/api/normalize'

export const USER_STATUS_ICON: Record<UserStatus, LucideIcon> = { pending: Hourglass, active: CircleCheck, disabled: Ban }
