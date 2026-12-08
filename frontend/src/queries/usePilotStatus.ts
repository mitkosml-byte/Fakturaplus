import { useQuery } from '@tanstack/react-query';
import { api } from '../services/api';

// The pilot as the company sees it - read once for every card on Home that
// needs it (the question of the sixth week, the AI pause).
export const pilotStatusQueryKey = ['pilotStatus'] as const;

export function usePilotStatus(companyId?: string | null) {
  return useQuery({
    queryKey: [...pilotStatusQueryKey, companyId ?? null],
    queryFn: () => api.getPilotStatus(),
    enabled: Boolean(companyId),
    staleTime: 60_000,
  });
}
