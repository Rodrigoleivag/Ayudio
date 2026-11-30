import { useMutation, useQuery, useQueryClient, type QueryKey } from '@tanstack/react-query'
import { useToast } from '../ui'
import { get } from './client'
import type { Branch, Professional, Service } from './types'

export const useBranches = () => useQuery({ queryKey: ['branches'], queryFn: () => get<Branch[]>('/admin/branches') })
export const useServices = (includeInactive = false) =>
  useQuery({ queryKey: ['services', includeInactive], queryFn: () => get<Service[]>('/admin/services', { include_inactive: includeInactive }) })
export const useProfessionals = (includeInactive = false) =>
  useQuery({
    queryKey: ['professionals', includeInactive],
    queryFn: () => get<Professional[]>('/admin/professionals', { include_inactive: includeInactive }),
  })

/** Mutation with success/error toasts and cache invalidation. */
export function useAction<TVars, TRes = unknown>(
  fn: (v: TVars) => Promise<TRes>, opts: { success?: string; invalidate?: QueryKey[]; onSuccess?: (r: TRes) => void } = {},
) {
  const qc = useQueryClient()
  const toast = useToast()
  return useMutation({
    mutationFn: fn,
    onSuccess: (res) => {
      opts.invalidate?.forEach((k) => qc.invalidateQueries({ queryKey: k }))
      if (opts.success) toast(opts.success)
      opts.onSuccess?.(res)
    },
    onError: (e: Error) => toast(e.message, 'error'),
  })
}
