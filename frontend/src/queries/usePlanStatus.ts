import { useQuery } from '@tanstack/react-query';
import { api } from '../services/api';

// The company's plan after the pilot - read once for Home's card, the
// plan screen and Profile.
export const planStatusQueryKey = ['planStatus'] as const;

export function usePlanStatus(companyId?: string | null) {
  return useQuery({
    queryKey: [...planStatusQueryKey, companyId ?? null],
    queryFn: () => api.getPlanStatus(),
    enabled: Boolean(companyId),
    staleTime: 60_000,
  });
}
