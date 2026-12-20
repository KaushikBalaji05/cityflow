import { expect, it } from 'vitest';
import { approximateRouteFeatures, computeJourneyBadges, formatChanges, routeFeatures } from './journey-display';
import type { Journey, RouteLeg } from '@/types/journey';

it('renders verified runs in travel order and ignores old endpoint chords', () => {
  const first = [[77.6, 12.96], [77.61, 12.96]];
  const last = [[77.65, 12.98], [77.66, 12.98]];
  const leg = { mode: 'bus', leg_index: 0, route_name: 'BMTC', polyline: [first[0], last[1]] } as RouteLeg;
  const journey = { journey_id: 'selected', legs: [leg] } as Journey;
  expect(routeFeatures([journey], journey)).toEqual([]);
  leg.geometry_status = 'partial';
  leg.geometry_parts = [first, last] as [number, number][][];
  const features = routeFeatures([journey], journey);
  expect(features.map(f => f.geometry.coordinates)).toEqual([first, last]);
  expect(features.every(f => f.properties?.active && f.properties?.journey === 'selected')).toBe(true);
});

it('builds approximate connectors only for unavailable legs and computes consumer badges', () => {
  const unmapped = {
    mode: 'bus', leg_index: 0, route_name: 'BMTC 335-E', distance_meters: 5000,
    from_lon: 77.65, from_lat: 12.95, to_lon: 77.75, to_lat: 12.97,
    geometry_status: 'unavailable', polyline: [],
  } as unknown as RouteLeg;
  const j1 = {
    journey_id: 'a', total_duration_sec: 1200, estimated_fare_inr: 40,
    total_walking_distance_meters: 200, total_transfers: 0, legs: [unmapped],
  } as unknown as Journey;
  const j2 = {
    journey_id: 'b', total_duration_sec: 2100, estimated_fare_inr: 20,
    total_walking_distance_meters: 500, total_transfers: 1, legs: [],
  } as unknown as Journey;

  const approx = approximateRouteFeatures(j1);
  expect(approx).toHaveLength(1);
  expect(approx[0].properties?.approximate).toBe(true);
  expect(formatChanges(0)).toBe('Direct');
  expect(formatChanges(1)).toBe('1 change');

  const badges = computeJourneyBadges([j1, j2]);
  expect(badges.a.map(b => b.kind)).toContain('fastest');
  expect(badges.b.map(b => b.kind)).toContain('cheapest');
});
