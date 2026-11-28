import { expect, it } from 'vitest';
import { routeFeatures } from './journey-display';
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
