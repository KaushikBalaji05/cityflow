import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import RouteTimeline from './RouteTimeline';
import type { Journey, RouteLeg } from '@/types/journey';

function makeJourney(legOverrides: Partial<RouteLeg>): Journey {
  return {
    journey_id: 'j1',
    objective: 'fastest',
    summary: 'Bus via 500-D',
    total_duration_sec: 900,
    total_walking_duration_sec: 0,
    total_walking_distance_meters: 0,
    total_waiting_time_sec: 120,
    total_transfers: 0,
    estimated_fare_inr: 20,
    modes_used: ['bus'],
    is_live_adjusted: false,
    legs: [
      {
        leg_index: 0,
        mode: 'bus',
        route_id: 'test_route',
        route_name: 'BMTC Route 500-D',
        from_stop_id: 'a',
        from_stop_name: 'Stop A',
        to_stop_id: 'b',
        to_stop_name: 'Stop B',
        from_lat: 12.97,
        from_lon: 77.59,
        to_lat: 12.95,
        to_lon: 77.61,
        duration_sec: 900,
        departure_time_offset_sec: 0,
        arrival_time_offset_sec: 900,
        waiting_time_sec: 120,
        distance_meters: 5000,
        estimated_fare_inr: 20,
        intermediate_stops: [],
        polyline: [[77.59, 12.97], [77.61, 12.95]],
        geometry_status: 'available',
        assumptions: [],
        ...legOverrides,
      },
    ],
    assumptions: [],
  };
}

describe('RouteTimeline geometry attribution', () => {
  it('renders a clickable link for OSM relation geometry sources', () => {
    const url = 'https://www.openstreetmap.org/relation/123456';
    render(<RouteTimeline journey={makeJourney({ geometry_source: url })} />);
    const link = screen.getByRole('link', { name: /route path via openstreetmap/i });
    expect(link.getAttribute('href')).toBe(url);
  });

  it('renders non-clickable ODbL-1.0 attribution text for GTFS geometry sources', () => {
    const gtfsSource = 'Vonter/bmtc-gtfs (feed 20261228, ODbL-1.0)';
    render(<RouteTimeline journey={makeJourney({ geometry_source: gtfsSource })} />);
    expect(screen.getByText(`Route path via ${gtfsSource}`)).toBeTruthy();
    expect(screen.queryByRole('link', { name: /vonter/i })).toBeNull();
  });

  it('omits source attribution cleanly when geometry_source is missing', () => {
    render(
      <RouteTimeline
        journey={makeJourney({
          geometry_source: undefined,
          geometry_status: 'unavailable',
          polyline: [],
        })}
      />
    );
    expect(screen.queryByText(/route path via/i)).toBeNull();
    expect(screen.getByText(/shown as an approximate line on the map/i)).toBeTruthy();
  });
});
