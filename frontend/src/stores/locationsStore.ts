import { useMemo } from 'react';
import AsyncStorage from '@react-native-async-storage/async-storage';
import { create } from 'zustand';
import { api } from '../services/api';
import type { BusinessLocation } from '../types';

// The business's locations (Н11): shops, sites, branches. Loaded once per
// company - the forms pick from them; a business without locations never
// sees a picker. A form starts at the location on the person's own card in
// the team (where they work); without one, at the location picked last on
// this device - someone at one shop picks it once.

const LAST_KEY = 'fakturaplus.lastLocation.v1';

interface LocationsState {
  companyId: string | null;
  locations: BusinessLocation[];
  lastUsed: string | null;
  // The location on the viewer's card in the team.
  mine: string | null;
  load: (companyId: string | null) => Promise<void>;
  reload: () => Promise<void>;
  remember: (locationId: string | null) => void;
}

export const useLocationsStore = create<LocationsState>((set, get) => ({
  companyId: null,
  locations: [],
  lastUsed: null,
  mine: null,

  load: async (companyId) => {
    if (companyId !== get().companyId) set({ companyId, locations: [], lastUsed: null, mine: null });
    if (!companyId) return;
    try {
      const [locations, stored, mine] = await Promise.all([
        api.getLocations(),
        AsyncStorage.getItem(`${LAST_KEY}:${companyId}`).catch(() => null),
        api.getMyLocation().then((answer) => answer.location_id).catch(() => null),
      ]);
      if (get().companyId !== companyId) return;  // moved to another company meanwhile
      set({
        locations,
        lastUsed: stored && locations.some((l) => l.id === stored && l.is_active) ? stored : null,
        mine: mine && locations.some((l) => l.id === mine && l.is_active) ? mine : null,
      });
    } catch {
      // Offline or a hiccup: keep what is shown.
    }
  },

  reload: async () => {
    await get().load(get().companyId);
  },

  remember: (locationId) => {
    set({ lastUsed: locationId });
    const companyId = get().companyId;
    if (companyId) AsyncStorage.setItem(`${LAST_KEY}:${companyId}`, locationId ?? '').catch(() => undefined);
  },
}));

// The open locations a form picks from (a closed one stays on what was
// already entered for it), and the one a new record starts with.
export function useLocationChoice() {
  const locations = useLocationsStore((state) => state.locations);
  const lastUsed = useLocationsStore((state) => state.lastUsed);
  const mine = useLocationsStore((state) => state.mine);
  return useMemo(() => {
    const active = locations.filter((l) => l.is_active);
    const fallback = active.find((l) => l.id === mine)?.id ?? active.find((l) => l.id === lastUsed)?.id ?? active[0]?.id ?? null;
    return { all: locations, active, fallback };
  }, [locations, lastUsed, mine]);
}

export function locationName(locations: BusinessLocation[], id: string | null | undefined): string | null {
  if (!id) return null;
  return locations.find((l) => l.id === id)?.name ?? null;
}
