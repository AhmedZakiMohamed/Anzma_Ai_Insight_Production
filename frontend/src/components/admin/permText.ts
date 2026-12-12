import { tDynamic } from '@/lib/i18n'

export const categoryLabel = (c: string) => tDynamic(`perm.category.${c}`, 'perm.category.other')
