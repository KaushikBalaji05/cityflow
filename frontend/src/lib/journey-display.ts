import { BusFront, CarFront, Footprints, TrainFront } from 'lucide-react';
import type { Feature, LineString } from 'geojson';
import type { Journey, RouteLeg, TransportMode } from '@/types/journey';

export const modes: Record<
  TransportMode,
  { label: string; shortLabel: string; hint: string; icon: typeof Footprints; color: string; bg: string }
> = {
  metro: {
    label: 'Metro',
    shortLabel: 'Metro',
    hint: 'Namma Metro (Purple, Green, Yellow & Pink lines)',
    icon: TrainFront,
    color: '#7c3aed',
    bg: '#f3eefe',
  },
  bus: {
    label: 'BMTC Bus',
    shortLabel: 'Bus',
    hint: 'City buses operated by BMTC',
    icon: BusFront,
    color: '#2563eb',
    bg: '#eaf2fe',
  },
  walk: {
    label: 'Walk',
    shortLabel: 'Walk',
    hint: 'Walking paths and station access',
    icon: Footprints,
    color: '#64748b',
    bg: '#f1f5f9',
  },
  drive: {
    label: 'Cab / Auto',
    shortLabel: 'Cab / Auto',
    hint: 'Estimated road trip by cab or auto',
    icon: CarFront,
    color: '#d97706',
    bg: '#fef3e2',
  },
};

export const PURPLE_LINE_COLOR = '#7c3aed';
export const GREEN_LINE_COLOR = '#15803d';
export const YELLOW_LINE_COLOR = '#eab308';
export const PINK_LINE_COLOR = '#db2777';

export function metroLineColor(text?: string | null): string {
  const value = text || '';
  if (/green/i.test(value)) return GREEN_LINE_COLOR;
  if (/yellow/i.test(value)) return YELLOW_LINE_COLOR;
  if (/pink/i.test(value)) return PINK_LINE_COLOR;
  return PURPLE_LINE_COLOR;
}

export function legColor(leg: RouteLeg): string {
  if (leg.mode === 'metro') {
    return metroLineColor(leg.route_name);
  }
  return modes[leg.mode].color;
}

export function distance(meters: number): string {
  return meters < 1000 ? `${Math.round(meters)} m` : `${(meters / 1000).toFixed(1)} km`;
}

export function duration(seconds: number): string {
  const minutes = Math.max(1, Math.round(seconds / 60));
  if (seconds < 30) return '< 1 min';
  return minutes >= 60 ? `${Math.floor(minutes / 60)} h ${minutes % 60} min` : `${minutes} min`;
}

export function formatChanges(transfers: number): string {
  if (transfers <= 0) return 'Direct';
  return transfers === 1 ? '1 change' : `${transfers} changes`;
}

export function formatShortLegLabel(leg: RouteLeg): string {
  if (leg.mode === 'metro') {
    if (/green/i.test(leg.route_name)) return 'Green Line';
    if (/yellow/i.test(leg.route_name)) return 'Yellow Line';
    if (/pink/i.test(leg.route_name)) return 'Pink Line';
    if (/purple/i.test(leg.route_name)) return 'Purple Line';
    return 'Metro';
  }
  if (leg.mode === 'bus') {
    const match = leg.route_name.match(/Route ([\w-]+)/i);
    return match ? `Bus ${match[1]}` : 'BMTC Bus';
  }
  if (leg.mode === 'walk') return 'Walk';
  return 'Cab / Auto';
}

export function formatFriendlyLegTitle(leg: RouteLeg): string {
  if (leg.mode === 'metro') {
    if (/green/i.test(leg.route_name)) return 'Namma Metro · Green Line';
    if (/yellow/i.test(leg.route_name)) return 'Namma Metro · Yellow Line';
    if (/pink/i.test(leg.route_name)) return 'Namma Metro · Pink Line';
    if (/purple/i.test(leg.route_name)) return 'Namma Metro · Purple Line';
    return 'Namma Metro';
  }
  if (leg.mode === 'bus') {
    const match = leg.route_name.match(/Route ([\w-]+)/i);
    return match ? `BMTC Bus ${match[1]}` : leg.route_name;
  }
  if (leg.mode === 'walk') {
    if (/transfer/i.test(leg.route_name)) return 'Walk to interchange';
    if (/destination/i.test(leg.route_name)) return 'Walk to destination';
    return 'Walk to stop';
  }
  return 'Cab or auto ride';
}

export type JourneyBadgeKind = 'fastest' | 'cheapest' | 'least_walking' | 'fewest_changes';

export interface JourneyBadge {
  kind: JourneyBadgeKind;
  label: string;
}

export function computeJourneyBadges(journeys: Journey[]): Record<string, JourneyBadge[]> {
  const result: Record<string, JourneyBadge[]> = {};
  if (journeys.length < 2) return result;

  const minDuration = Math.min(...journeys.map((j) => j.total_duration_sec));
  const minFare = Math.min(...journeys.map((j) => j.estimated_fare_inr));
  const minWalk = Math.min(...journeys.map((j) => j.total_walking_distance_meters));
  const minTransfers = Math.min(...journeys.map((j) => j.total_transfers));

  const distinctDuration = new Set(journeys.map((j) => Math.round(j.total_duration_sec / 60))).size > 1;
  const distinctFare = new Set(journeys.map((j) => Math.round(j.estimated_fare_inr))).size > 1;
  const distinctWalk = new Set(journeys.map((j) => Math.round(j.total_walking_distance_meters / 50))).size > 1;
  const distinctTransfers = new Set(journeys.map((j) => j.total_transfers)).size > 1;

  for (const j of journeys) {
    const badges: JourneyBadge[] = [];
    if (distinctDuration && j.total_duration_sec === minDuration) {
      badges.push({ kind: 'fastest', label: 'Fastest' });
    }
    if (distinctFare && j.estimated_fare_inr === minFare) {
      badges.push({ kind: 'cheapest', label: 'Cheapest' });
    }
    if (distinctWalk && j.total_walking_distance_meters === minWalk && j.total_walking_distance_meters > 0) {
      badges.push({ kind: 'least_walking', label: 'Least walking' });
    }
    if (distinctTransfers && j.total_transfers === minTransfers) {
      badges.push({ kind: 'fewest_changes', label: 'Fewest changes' });
    }
    if (badges.length > 0) {
      result[j.journey_id] = badges.slice(0, 2);
    }
  }
  return result;
}

export function routeFeatures(journeys: Journey[], selected: Journey | null): Feature<LineString>[] {
  const features: Feature<LineString>[] = [];
  for (const journey of journeys) {
    for (const leg of journey.legs) {
      const parts =
        leg.geometry_status === 'available'
          ? [leg.polyline]
          : leg.geometry_status === 'partial'
            ? leg.geometry_parts ?? []
            : [];
      for (const coordinates of parts) {
        if (coordinates.length < 2) continue;
        features.push({
          type: 'Feature',
          geometry: { type: 'LineString', coordinates },
          properties: {
            journey: journey.journey_id,
            index: leg.leg_index,
            active: journey === selected,
            walk: leg.mode === 'walk',
            color: legColor(leg),
            approximate: false,
          },
        });
      }
    }
  }
  return features;
}

/**
 * Fallback straight-line stop-to-stop connectors strictly for selected legs
 * whose verified OSM/road geometry is unavailable. Rendered distinctly as
 * dashed approximate lines on the map so routes remain visually connected.
 */
export function approximateRouteFeatures(selected: Journey | null): Feature<LineString>[] {
  if (!selected) return [];
  const features: Feature<LineString>[] = [];
  for (const leg of selected.legs) {
    if (leg.geometry_status !== 'unavailable' || leg.distance_meters <= 0) continue;
    const start: [number, number] = [leg.from_lon, leg.from_lat];
    const end: [number, number] = [leg.to_lon, leg.to_lat];
    if (
      !Number.isFinite(start[0]) ||
      !Number.isFinite(start[1]) ||
      !Number.isFinite(end[0]) ||
      !Number.isFinite(end[1]) ||
      (start[0] === end[0] && start[1] === end[1])
    ) {
      continue;
    }
    features.push({
      type: 'Feature',
      geometry: { type: 'LineString', coordinates: [start, end] },
      properties: {
        journey: selected.journey_id,
        index: leg.leg_index,
        active: true,
        walk: leg.mode === 'walk',
        color: legColor(leg),
        approximate: true,
      },
    });
  }
  return features;
}
