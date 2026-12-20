'use client';

import { ArrowDownUp, Crosshair, MapPin } from 'lucide-react';
import LocationSearch from '@/components/LocationSearch';
import type { Location } from '@/types/journey';

export default function LocationInputGroup({
  origin,
  destination,
  originQuery,
  destQuery,
  pickingMode,
  onOriginChange,
  onDestinationChange,
  onSelectOrigin,
  onSelectDestination,
  onSwap,
  onPick,
}: {
  origin: Location | null;
  destination: Location | null;
  originQuery: string;
  destQuery: string;
  pickingMode: 'origin' | 'destination' | null;
  onOriginChange: (value: string) => void;
  onDestinationChange: (value: string) => void;
  onSelectOrigin: (loc: Location) => void;
  onSelectDestination: (loc: Location) => void;
  onSwap: () => void;
  onPick: (mode: 'origin' | 'destination') => void;
}) {
  return (
    <div className="endpoint-group">
      <div className="endpoint-connector" aria-hidden="true" />

      <div className="endpoint">
        <span className="endpoint-marker origin" aria-hidden="true">
          <span className="origin-dot" />
        </span>
        <div className="endpoint-field">
          <span className="field-label">Starting point</span>
          <LocationSearch
            label="Origin"
            value={originQuery}
            selected={origin}
            onChange={onOriginChange}
            onSelect={onSelectOrigin}
          />
        </div>
        <button
          type="button"
          className="pick-action"
          title="Pick starting point on map"
          aria-label="Pick origin on map"
          aria-pressed={pickingMode === 'origin'}
          onClick={() => onPick('origin')}
        >
          <Crosshair size={16} aria-hidden="true" />
        </button>
      </div>

      <div className="endpoint">
        <span className="endpoint-marker destination" aria-hidden="true">
          <MapPin size={15} strokeWidth={2.4} />
        </span>
        <div className="endpoint-field">
          <span className="field-label">Destination</span>
          <LocationSearch
            label="Destination"
            value={destQuery}
            selected={destination}
            onChange={onDestinationChange}
            onSelect={onSelectDestination}
          />
        </div>
        <button
          type="button"
          className="pick-action"
          title="Pick destination on map"
          aria-label="Pick destination on map"
          aria-pressed={pickingMode === 'destination'}
          onClick={() => onPick('destination')}
        >
          <Crosshair size={16} aria-hidden="true" />
        </button>
      </div>

      <button
        type="button"
        aria-label="Swap origin and destination"
        title="Swap starting point and destination"
        onClick={onSwap}
        className="swap-btn"
      >
        <ArrowDownUp size={14} strokeWidth={2.2} aria-hidden="true" />
      </button>
    </div>
  );
}
