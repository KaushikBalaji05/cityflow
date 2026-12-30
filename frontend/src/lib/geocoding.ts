import { Location } from '@/types/journey';

export interface GeocodedPlace {
  place_id: string;
  name: string;
  display_address: string;
  lat: number;
  lon: number;
  category: string;
  confidence: number | null;
  provider: string;
  attribution: string;
}

export interface AutocompleteResponse {
  results: GeocodedPlace[];
  meta: {
    degraded?: boolean;
    cache_hit?: boolean;
    timings_ms?: Record<string, number>;
  };
}

export type PlaceKind = 'metro' | 'bus' | 'neighbourhood' | 'landmark';

export interface PlaceClassification {
  kind: PlaceKind;
  label: string;
}

export interface QuickLocation extends Location {
  id: string;
  subtitle: string;
  kind: PlaceKind;
}

export const POPULAR_BENGALURU_LOCATIONS: QuickLocation[] = [
  {
    id: 'popular:majestic',
    name: 'Kempegowda Bus Station (Majestic)',
    subtitle: 'Majestic, Bengaluru · Major Bus & Metro Hub',
    lat: 12.9772,
    lon: 77.5713,
    kind: 'bus',
  },
  {
    id: 'popular:indiranagar',
    name: 'Indiranagar Metro Station',
    subtitle: '100 Feet Rd, Indiranagar · Purple Line',
    lat: 12.978308,
    lon: 77.638659,
    kind: 'metro',
  },
  {
    id: 'popular:mg-road',
    name: 'MG Road Metro Station',
    subtitle: 'MG Road, Bengaluru · Purple Line',
    lat: 12.9755,
    lon: 77.6066,
    kind: 'metro',
  },
  {
    id: 'popular:koramangala',
    name: 'Koramangala',
    subtitle: 'Koramangala, Bengaluru · Neighbourhood',
    lat: 12.9352,
    lon: 77.6245,
    kind: 'neighbourhood',
  },
  {
    id: 'popular:whitefield',
    name: 'Whitefield (Kadugodi) Metro Station',
    subtitle: 'Kadugodi, Whitefield, Bengaluru · Purple Line',
    lat: 12.99519,
    lon: 77.757822,
    kind: 'metro',
  },
  {
    id: 'popular:electronic-city',
    name: 'Electronic City',
    subtitle: 'Hosur Rd, Bengaluru · Tech Hub',
    lat: 12.8452,
    lon: 77.6602,
    kind: 'neighbourhood',
  },
  {
    id: 'popular:silk-board',
    name: 'Central Silk Board',
    subtitle: 'Silk Board Junction, Bengaluru · Transit Hub',
    lat: 12.9172,
    lon: 77.6227,
    kind: 'bus',
  },
];

const CACHE_TTL_MS = 5 * 60 * 1000;
const CACHE_MAX_SIZE = 100;
const RECENT_STORAGE_KEY = 'cityflow:recent-locations:v1';
const MAX_RECENT_ITEMS = 5;

const queryCache = new Map<string, { data: AutocompleteResponse; expiresAt: number }>();

export function normalizeSearchQuery(query: string): string {
  return query.trim().toLowerCase().replace(/\s+/g, ' ');
}

export function clearAutocompleteCache(): void {
  queryCache.clear();
}

export function getCachedAutocomplete(query: string): AutocompleteResponse | null {
  const key = normalizeSearchQuery(query);
  if (key.length < 3) return null;
  const entry = queryCache.get(key);
  if (!entry) return null;
  if (Date.now() > entry.expiresAt) {
    queryCache.delete(key);
    return null;
  }
  // Refresh LRU position
  queryCache.delete(key);
  queryCache.set(key, entry);
  return entry.data;
}

function setCachedAutocomplete(query: string, data: AutocompleteResponse): void {
  if (data.meta?.degraded && data.results.length === 0) return;
  const key = normalizeSearchQuery(query);
  if (key.length < 3) return;
  queryCache.delete(key);
  queryCache.set(key, { data, expiresAt: Date.now() + CACHE_TTL_MS });
  if (queryCache.size > CACHE_MAX_SIZE) {
    const oldestKey = queryCache.keys().next().value;
    if (oldestKey !== undefined) queryCache.delete(oldestKey);
  }
}

export async function autocomplete(
  query: string,
  signal: AbortSignal
): Promise<AutocompleteResponse> {
  const cached = getCachedAutocomplete(query);
  if (cached) return cached;

  const response = await fetch(
    `/api/v1/geocode/autocomplete?q=${encodeURIComponent(query)}&limit=6`,
    { signal }
  );
  if (!response.ok) throw new Error('Location search unavailable');
  const data = (await response.json()) as AutocompleteResponse;
  const seen = new Set<string>();
  data.results = (data.results || []).filter((p: GeocodedPlace) => {
    if (seen.has(p.place_id)) return false;
    seen.add(p.place_id);
    return true;
  });
  setCachedAutocomplete(query, data);
  return data;
}

export function classifyPlace(place: Pick<GeocodedPlace, 'category' | 'name'>): PlaceClassification {
  const cat = (place.category || '').toLowerCase();
  const name = (place.name || '').toLowerCase();
  const combined = `${cat} ${name}`;

  if (/\b(metro|subway|bmrcl|railway|rail)\b/.test(combined)) {
    return { kind: 'metro', label: 'Metro' };
  }
  if (/\b(bus|ttmc|bus_stop|bus_station|platform|stand)\b/.test(combined) || /\bstop\b/.test(name)) {
    return { kind: 'bus', label: 'Bus Stop' };
  }
  if (
    /\b(suburb|neighbourhood|neighborhood|quarter|city_district|locality|district|village|town|residential|postcode|administrative)\b/.test(
      cat
    )
  ) {
    return { kind: 'neighbourhood', label: 'Area' };
  }
  return { kind: 'landmark', label: 'Landmark' };
}

export function getRecentLocations(): QuickLocation[] {
  if (typeof window === 'undefined' || !window.localStorage) return [];
  try {
    const raw = window.localStorage.getItem(RECENT_STORAGE_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed
      .filter(
        (item): item is QuickLocation =>
          Boolean(item) &&
          typeof item.name === 'string' &&
          typeof item.lat === 'number' &&
          typeof item.lon === 'number'
      )
      .slice(0, MAX_RECENT_ITEMS);
  } catch {
    return [];
  }
}

export function saveRecentLocation(loc: Location, kind: PlaceKind = 'landmark', subtitle = ''): QuickLocation[] {
  if (typeof window === 'undefined' || !window.localStorage || !loc.name) return [];
  const item: QuickLocation = {
    id: `recent:${loc.name}:${loc.lat.toFixed(4)},${loc.lon.toFixed(4)}`,
    name: loc.name,
    lat: loc.lat,
    lon: loc.lon,
    attribution: loc.attribution,
    provider: loc.provider,
    kind,
    subtitle: subtitle || `${loc.lat.toFixed(4)}, ${loc.lon.toFixed(4)}`,
  };
  try {
    const existing = getRecentLocations().filter(
      (r) =>
        (r.name || '').toLowerCase() !== item.name!.toLowerCase() &&
        (Math.abs(r.lat - item.lat) > 0.0005 || Math.abs(r.lon - item.lon) > 0.0005)
    );
    const updated = [item, ...existing].slice(0, MAX_RECENT_ITEMS);
    window.localStorage.setItem(RECENT_STORAGE_KEY, JSON.stringify(updated));
    return updated;
  } catch {
    return [];
  }
}

export function clearRecentLocations(): void {
  if (typeof window === 'undefined' || !window.localStorage) return;
  try {
    window.localStorage.removeItem(RECENT_STORAGE_KEY);
  } catch {
    // Ignore storage errors in restricted environments
  }
}
