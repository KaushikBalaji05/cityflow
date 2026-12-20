import React, { useState } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import LocationSearch from './LocationSearch';
import { clearAutocompleteCache, clearRecentLocations } from '@/lib/geocoding';
import { Location } from '@/types/journey';

const result = {
  place_id: 'test:1',
  name: 'Kodihalli',
  display_address: 'Kodihalli, Bengaluru',
  lat: 12.96,
  lon: 77.65,
  category: 'suburb',
  confidence: 0.9,
  provider: 'geoapify',
  attribution: 'Geoapify and OSM',
};

const metroResult = {
  place_id: 'test:metro',
  name: 'Indiranagar Metro Station',
  display_address: '100 Feet Road, Indiranagar, Bengaluru',
  lat: 12.9784,
  lon: 77.6408,
  category: 'public_transport.subway',
  confidence: 0.95,
  provider: 'geoapify',
  attribution: 'Geoapify and OSM',
};

const areaResult = {
  place_id: 'test:area',
  name: 'Indiranagar',
  display_address: 'Indiranagar, Bengaluru, Karnataka',
  lat: 12.9719,
  lon: 77.6412,
  category: 'suburb',
  confidence: 0.92,
  provider: 'geoapify',
  attribution: 'Geoapify and OSM',
};

function Harness() {
  const [query, setQuery] = useState('');
  const [selected, setSelected] = useState<Location | null>(null);
  return (
    <>
      <LocationSearch
        label="Origin"
        value={query}
        selected={selected}
        onChange={(q) => {
          setQuery(q);
          setSelected(null);
        }}
        onSelect={(p) => {
          setSelected(p);
          setQuery(p.name || '');
        }}
      />
      <output>{selected ? `${selected.lat},${selected.lon}` : 'unselected'}</output>
    </>
  );
}

describe('LocationSearch', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    clearAutocompleteCache();
    clearRecentLocations();
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue({
        ok: true,
        json: async () => ({ results: [result, result], meta: {} }),
      })
    );
  });

  afterEach(() => {
    cleanup();
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  const tick = async (ms: number) => {
    await act(async () => {
      await vi.advanceTimersByTimeAsync(ms);
    });
  };

  it('requires three characters and debounces requests for 200ms', async () => {
    render(<Harness />);
    const input = screen.getByRole('combobox');
    fireEvent.focus(input);
    fireEvent.change(input, { target: { value: 'Ko' } });
    await tick(500);
    expect(fetch).not.toHaveBeenCalled();

    fireEvent.change(input, { target: { value: 'Kodi' } });
    await tick(199);
    expect(fetch).not.toHaveBeenCalled();
    await tick(1);
    expect(fetch).toHaveBeenCalledTimes(1);
    expect(screen.getAllByRole('option')).toHaveLength(1);
  });

  it('aborts stale requests and ignores late responses', async () => {
    let resolveOld!: (value: Response | PromiseLike<Response>) => void;
    vi.mocked(fetch).mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          resolveOld = resolve;
        })
    );
    render(<Harness />);
    const input = screen.getByRole('combobox');
    fireEvent.focus(input);
    fireEvent.change(input, { target: { value: 'Old' } });
    await tick(200);
    const signal = vi.mocked(fetch).mock.calls[0][1]?.signal;
    fireEvent.change(input, { target: { value: 'Kodihalli' } });
    expect(signal?.aborted).toBe(true);
    await tick(200);
    await act(async () => {
      resolveOld({
        ok: true,
        json: async () => ({ results: [{ ...result, name: 'Stale' }], meta: {} }),
      } as Response);
    });
    expect(screen.queryByText('Stale')).toBeNull();
    expect(screen.getByRole('option')).toBeTruthy();
  });

  it('serves repeated queries from frontend in-memory cache without refetching', async () => {
    render(<Harness />);
    const input = screen.getByRole('combobox');
    fireEvent.focus(input);
    fireEvent.change(input, { target: { value: 'Kodi' } });
    await tick(200);
    expect(fetch).toHaveBeenCalledTimes(1);

    fireEvent.change(input, { target: { value: 'Ko' } });
    fireEvent.change(input, { target: { value: 'Kodi' } });
    expect(fetch).toHaveBeenCalledTimes(1);
    expect(screen.getAllByRole('option')).toHaveLength(1);
  });

  it('distinguishes metro stations from neighbourhoods and highlights matches', async () => {
    vi.mocked(fetch).mockResolvedValueOnce({
      ok: true,
      json: async () => ({ results: [metroResult, areaResult], meta: {} }),
    } as Response);
    render(<Harness />);
    const input = screen.getByRole('combobox');
    fireEvent.focus(input);
    fireEvent.change(input, { target: { value: 'Indira' } });
    await tick(200);

    expect(screen.getByText('Metro')).toBeTruthy();
    expect(screen.getByText('Area')).toBeTruthy();
    const marks = document.querySelectorAll('mark.search-highlight');
    expect(marks.length).toBeGreaterThan(0);

    fireEvent.click(screen.getAllByRole('option')[0]);
    expect(screen.getByText('12.9784,77.6408')).toBeTruthy();
  });

  it('shows popular Bengaluru destinations when empty and saves recent searches', async () => {
    render(<Harness />);
    const input = screen.getByRole('combobox');
    fireEvent.focus(input);
    expect(screen.getByText(/Popular in Bengaluru/i)).toBeTruthy();
    expect(screen.getByText('Kempegowda Bus Station (Majestic)')).toBeTruthy();

    fireEvent.change(input, { target: { value: 'Kodi' } });
    await tick(200);
    fireEvent.keyDown(input, { key: 'ArrowDown' });
    fireEvent.keyDown(input, { key: 'Enter' });
    expect(screen.getByText('12.96,77.65')).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: 'Clear Origin' }));
    fireEvent.focus(input);
    expect(screen.getByText(/Recent searches/i)).toBeTruthy();
  });

  it('supports keyboard navigation, clears coordinates on edit, and clears selection', async () => {
    render(<Harness />);
    const input = screen.getByRole('combobox');
    fireEvent.focus(input);
    fireEvent.change(input, { target: { value: 'Kodi' } });
    await tick(200);
    fireEvent.keyDown(input, { key: 'ArrowDown' });
    fireEvent.keyDown(input, { key: 'Enter' });
    expect(screen.getByText('12.96,77.65')).toBeTruthy();
    fireEvent.change(input, { target: { value: 'Other' } });
    expect(screen.getByText('unselected')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Clear Origin' }));
    expect((input as HTMLInputElement).value).toBe('');
  });

  it('shows no-results and error states', async () => {
    vi.mocked(fetch).mockResolvedValueOnce({
      ok: true,
      json: async () => ({ results: [], meta: {} }),
    } as Response);
    render(<Harness />);
    const input = screen.getByRole('combobox');
    fireEvent.focus(input);
    fireEvent.change(input, { target: { value: 'Missing' } });
    await tick(200);
    expect(screen.getByText(/No locations found/)).toBeTruthy();
    vi.mocked(fetch).mockRejectedValueOnce(new Error('offline'));
    fireEvent.change(input, { target: { value: 'Offline' } });
    await tick(200);
    expect(screen.getByText(/Location search unavailable/)).toBeTruthy();
  });
});
