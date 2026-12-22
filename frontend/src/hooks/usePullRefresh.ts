// A screen refreshed by pulling it down: its own load again, with the
// spinner shown until the load is done (or fails - the screen tells why).
import { useCallback, useState } from 'react';

export function usePullRefresh(load: () => unknown) {
  const [refreshing, setRefreshing] = useState(false);
  const onRefresh = useCallback(async () => {
    setRefreshing(true);
    try {
      await load();
    } finally {
      setRefreshing(false);
    }
  }, [load]);
  return { refreshing, onRefresh };
}
