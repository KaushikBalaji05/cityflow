import React from 'react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import HomePage from './page';
import { planJourney } from '@/lib/api';
import { Journey, PlanResponse } from '@/types/journey';

vi.mock('next/dynamic', () => ({ default: () => () => null }));
vi.mock('@/lib/api', () => ({
  planJourney: vi.fn(),
  fetchHealth: vi.fn(async () => ({ status: 'offline' })),
  fetchStops: vi.fn(async () => []),
  fetchLiveCorridors: vi.fn(async () => []),
  triggerSimulationTick: vi.fn(),
  resetSimulationDelays: vi.fn(),
}));

const sampleJourneys: Journey[] = [
  {
    journey_id: 'j1',
    objective: 'fastest',
    summary: 'Metro',
    total_duration_sec: 1800,
    total_walking_duration_sec: 240,
    total_walking_distance_meters: 300,
    total_waiting_time_sec: 120,
    total_transfers: 0,
    estimated_fare_inr: 40,
    modes_used: ['walk', 'metro'],
    is_live_adjusted: false,
    assumptions: ['Average metro headway 5 min'],
    legs: [
      {
        leg_index: 0,
        mode: 'walk',
        route_name: 'Walk to Station',
        from_stop_name: 'Home',
        from_lat: 12.97,
        from_lon: 77.64,
        to_stop_name: 'Indiranagar Metro',
        to_lat: 12.978308,
        to_lon: 77.638659,
        departure_time_offset_sec: 0,
        arrival_time_offset_sec: 240,
        duration_sec: 240,
        distance_meters: 300,
        waiting_time_sec: 0,
        estimated_fare_inr: 0,
        intermediate_stops: [],
        geometry_status: 'unavailable',
        polyline: [],
        assumptions: [],
      },
      {
        leg_index: 1,
        mode: 'metro',
        route_name: 'Namma Metro Purple Line (Eastbound)',
        from_stop_name: 'Indiranagar Metro',
        from_lat: 12.978308,
        from_lon: 77.638659,
        to_stop_name: 'Whitefield (Kadugodi) Metro Station',
        to_lat: 12.99519,
        to_lon: 77.757822,
        departure_time_offset_sec: 240,
        arrival_time_offset_sec: 1800,
        duration_sec: 1560,
        distance_meters: 13000,
        waiting_time_sec: 120,
        estimated_fare_inr: 60,
        intermediate_stops: ['Swami Vivekananda', 'KR Puram'],
        geometry_status: 'available',
        polyline: [[77.638659, 12.978308], [77.757822, 12.99519]],
        assumptions: [],
      },
    ],
  },
  {
    journey_id: 'j2',
    objective: 'lowest_cost',
    summary: 'Bus',
    total_duration_sec: 2700,
    total_walking_duration_sec: 480,
    total_walking_distance_meters: 600,
    total_waiting_time_sec: 300,
    total_transfers: 1,
    estimated_fare_inr: 25,
    modes_used: ['walk', 'bus'],
    is_live_adjusted: false,
    assumptions: [],
    legs: [
      {
        leg_index: 0,
        mode: 'bus',
        route_name: 'BMTC Route 335-E',
        from_stop_name: 'Murugeshpalya',
        from_lat: 12.9585,
        from_lon: 77.6575,
        to_stop_name: 'Kadugodi Bus Station',
        to_lat: 12.995714,
        to_lon: 77.758301,
        departure_time_offset_sec: 0,
        arrival_time_offset_sec: 2700,
        duration_sec: 2700,
        distance_meters: 11000,
        waiting_time_sec: 300,
        estimated_fare_inr: 25,
        intermediate_stops: ['Marathahalli'],
        geometry_status: 'unavailable',
        polyline: [],
        assumptions: [],
      },
    ],
  },
];

beforeEach(() => {
  vi.mocked(planJourney).mockReset();
  vi.mocked(planJourney).mockResolvedValue({ journeys: [] } as unknown as PlanResponse);
  vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('unavailable')));
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it('plans with the selected preset after an origin edit instead of stale endpoints', async () => {
  await act(async () => { render(<HomePage />); });
  fireEvent.change(screen.getByRole('combobox', { name: /^Origin$/ }), { target: { value: 'Other place' } });
  await act(async () => {
    fireEvent.click(screen.getByText('Examples'));
    fireEvent.click(screen.getByRole('button', { name: 'Indiranagar ➔ Whitefield (Tech Hub)' }));
  });
  expect(vi.mocked(planJourney).mock.lastCall?.[0].origin).toEqual({
    lat: 12.978308, lon: 77.638659, name: 'Indiranagar Metro Station',
  });
  expect(screen.queryByText(/Please choose both/)).toBeNull();
});

it('ignores a pending route response after an endpoint is edited', async () => {
  let finish!: (response: PlanResponse) => void;
  vi.mocked(planJourney).mockImplementationOnce(() => new Promise((resolve) => { finish = resolve; }));
  await act(async () => { render(<HomePage />); });
  fireEvent.change(screen.getByRole('combobox', { name: /^Origin$/ }), { target: { value: 'Changed location' } });
  await act(async () => { finish({ journeys: [] } as unknown as PlanResponse); });
  expect(screen.queryByText(/No Metro or bus connection/)).toBeNull();
  expect(screen.getByRole('button', { name: /Find my route/ })).toBeTruthy();
});

it('renders intuitive journey badges, expands visual timeline, and filters transport modes', async () => {
  vi.mocked(planJourney).mockResolvedValueOnce({ journeys: sampleJourneys } as unknown as PlanResponse);
  await act(async () => { render(<HomePage />); });

  expect(screen.getByText('Fastest')).toBeTruthy();
  expect(screen.getByText('Cheapest')).toBeTruthy();
  expect(screen.getByText('Direct')).toBeTruthy();
  expect(screen.getByText('1 change')).toBeTruthy();
  expect(screen.getByText('Mapped + estimated path')).toBeTruthy();

  fireEvent.click(screen.getAllByRole('button', { name: /See your route/ })[0]);
  expect(screen.getByText('Start')).toBeTruthy();
  expect(screen.getByText('Arrive')).toBeTruthy();
  expect(screen.getByText(/2 stops along the way/)).toBeTruthy();

  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Bus' }));
  });
  expect(vi.mocked(planJourney).mock.lastCall?.[0].allowed_modes).not.toContain('bus');
});
