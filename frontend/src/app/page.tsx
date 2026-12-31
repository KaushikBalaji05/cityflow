'use client';

import React, { useEffect, useRef, useState } from 'react';
import {
  Activity,
  ArrowRight,
  BookOpen,
  Check,
  ChevronDown,
  CircleDot,
  Github,
  Loader2,
  Map as MapIcon,
  MapPin,
  Navigation,
  Route,
  SlidersHorizontal,
  X,
} from 'lucide-react';
import dynamic from 'next/dynamic';
import JourneyOptions from '@/components/JourneyOptions';
import LocationInputGroup from '@/components/LocationInputGroup';
import { modes } from '@/lib/journey-display';
import {
  CorridorMetric,
  Journey,
  Location,
  RoutingObjective,
  StopItem,
  TransportMode,
} from '@/types/journey';
import {
  fetchHealth,
  fetchLiveCorridors,
  fetchStops,
  planJourney,
  resetSimulationDelays,
  triggerSimulationTick,
} from '@/lib/api';

const Map = dynamic(() => import('@/components/Map'), {
  ssr: false,
  loading: () => <div className="map-loading">Loading the Bengaluru map…</div>,
});

const PRESETS = [
  {
    name: 'Murugeshpalya ➔ Whitefield (Direct Bus 335-E)',
    shortLabel: 'Murugeshpalya to Whitefield',
    origin: { lat: 12.9581, lon: 77.6572, name: 'Murugeshpalya, Bengaluru' },
    dest: { lat: 12.99519, lon: 77.757822, name: 'Whitefield (Kadugodi) Metro Station' },
  },
  {
    name: 'Indiranagar ➔ Whitefield (Tech Hub)',
    shortLabel: 'Indiranagar to Whitefield',
    origin: { lat: 12.978308, lon: 77.638659, name: 'Indiranagar Metro Station' },
    dest: { lat: 12.99519, lon: 77.757822, name: 'Whitefield (Kadugodi) Metro Station' },
  },
  {
    name: 'Majestic KBS ➔ Central Silk Board',
    shortLabel: 'Majestic to Silk Board',
    origin: { lat: 12.9772, lon: 77.5713, name: 'Kempegowda Bus Station (Majestic)' },
    dest: { lat: 12.9172, lon: 77.6227, name: 'Central Silk Board Interchange' },
  },
  {
    name: 'Hebbal Flyover ➔ Bellandur EcoSpace',
    shortLabel: 'Hebbal to Bellandur',
    origin: { lat: 13.038897, lon: 77.589616, name: 'Hebbal Flyover Bus Station' },
    dest: { lat: 12.928084, lon: 77.681145, name: 'Bellandur Ecospace' },
  },
  {
    name: 'Banashankari ➔ MG Road (Metro Transfer)',
    shortLabel: 'Banashankari to MG Road',
    origin: { lat: 12.9155, lon: 77.5736, name: 'Banashankari Metro Station' },
    dest: { lat: 12.9755, lon: 77.6066, name: 'MG Road Metro Station' },
  },
];

const objectives: Record<RoutingObjective, string> = {
  fastest: 'Fastest route',
  lowest_cost: 'Lowest cost',
  least_walking: 'Least walking',
  fewest_transfers: 'Fewest changes',
  balanced: 'Balanced',
};

const MODE_ORDER: TransportMode[] = ['metro', 'bus', 'walk', 'drive'];

export default function HomePage() {
  const [origin, setOrigin] = useState<Location | null>(PRESETS[0].origin);
  const [destination, setDestination] = useState<Location | null>(PRESETS[0].dest);
  const [originQuery, setOriginQuery] = useState(PRESETS[0].origin.name || '');
  const [destQuery, setDestQuery] = useState(PRESETS[0].dest.name || '');

  const [allowedModes, setAllowedModes] = useState<TransportMode[]>(['metro', 'bus', 'walk', 'drive']);
  const [objective, setObjective] = useState<RoutingObjective>('fastest');
  const [journeys, setJourneys] = useState<Journey[]>([]);
  const [selectedJourneyIndex, setSelectedJourneyIndex] = useState<number>(0);
  const [loading, setLoading] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);
  const [expanded, setExpanded] = useState(false);
  const [mobileView, setMobileView] = useState<'planner' | 'map'>('planner');
  const toolsDialog = useRef<HTMLDialogElement>(null);
  const requestVersion = useRef(0);

  const invalidateJourneys = () => {
    requestVersion.current += 1;
    setJourneys([]);
    setError(null);
    setLoading(false);
  };

  const [stops, setStops] = useState<StopItem[]>([]);
  const [apiHealth, setApiHealth] = useState<any>(null);
  const [pickingMode, setPickingMode] = useState<'origin' | 'destination' | null>(null);
  const [corridors, setCorridors] = useState<CorridorMetric[]>([]);
  const [isSimulating, setIsSimulating] = useState<boolean>(false);
  const [activeScenario, setActiveScenario] = useState<string>('normal');

  const loadCorridors = () => {
    fetchLiveCorridors()
      .then(setCorridors)
      .catch((err) => console.error('Failed to load corridors:', err));
  };

  useEffect(() => {
    fetchHealth()
      .then(setApiHealth)
      .catch(() => setApiHealth({ status: 'offline' }));

    fetchStops()
      .then(setStops)
      .catch((err) => console.error('Failed to load stops:', err));

    loadCorridors();
  }, []);

  const handleRunSimulation = async (scenario: string) => {
    const version = requestVersion.current;
    setIsSimulating(true);
    setActiveScenario(scenario);
    try {
      if (scenario === 'reset') {
        await resetSimulationDelays();
      } else {
        await triggerSimulationTick(scenario);
      }
      loadCorridors();
      if (version === requestVersion.current) void handleSearch();
    } catch {
      setError('Could not update live traffic conditions. Please try again.');
    } finally {
      setIsSimulating(false);
    }
  };

  useEffect(() => {
    if (origin && destination) void handleSearch();
  }, [objective, allowedModes]);

  const handleSearch = async (selection?: { origin: Location; destination: Location }) => {
    const from = selection?.origin ?? origin;
    const to = selection?.destination ?? destination;
    const version = ++requestVersion.current;
    if (!from || !to) {
      setError('Please choose both a starting point and a destination.');
      return;
    }
    setJourneys([]);
    setLoading(true);
    setError(null);
    try {
      const res = await planJourney({
        origin: from,
        destination: to,
        allowed_modes: allowedModes,
        objective,
      });
      if (version !== requestVersion.current) return;
      setJourneys(res.journeys);
      if (
        allowedModes.some((m) => m === 'bus' || m === 'metro') &&
        res.journeys.every((j) => j.total_duration_sec > 0) &&
        !res.journeys.some((j) => j.modes_used.includes('bus') || j.modes_used.includes('metro'))
      ) {
        setError(
          'No Metro or bus connection was found within walking distance of these spots. Walking or cab estimates are shown instead.'
        );
      }
      setSelectedJourneyIndex(0);
    } catch {
      if (version === requestVersion.current) {
        setError('We could not find routes right now. Please check your connection and try again.');
      }
    } finally {
      if (version === requestVersion.current) setLoading(false);
    }
  };

  const toggleMode = (mode: TransportMode) => {
    setAllowedModes((prev) => {
      const next = prev.includes(mode) ? prev.filter((m) => m !== mode) : [...prev, mode];
      return next.length > 0 ? next : [mode];
    });
  };

  const handleCoordinateSelected = (loc: Location, type: 'origin' | 'destination') => {
    invalidateJourneys();
    setExpanded(false);
    setMobileView('planner');
    if (type === 'origin') {
      setOrigin(loc);
      setOriginQuery(loc.name || `(${loc.lat.toFixed(4)}, ${loc.lon.toFixed(4)})`);
      setPickingMode(null);
    } else {
      setDestination(loc);
      setDestQuery(loc.name || `(${loc.lat.toFixed(4)}, ${loc.lon.toFixed(4)})`);
      setPickingMode(null);
    }
  };

  const applyPreset = (preset: (typeof PRESETS)[0]) => {
    setOrigin(preset.origin);
    setOriginQuery(preset.origin.name);
    setDestination(preset.dest);
    setDestQuery(preset.dest.name);
    void handleSearch({ origin: preset.origin, destination: preset.dest });
  };

  const activeJourney = journeys[selectedJourneyIndex] || null;

  function swap() {
    invalidateJourneys();
    setPickingMode(null);
    setOrigin(destination);
    setDestination(origin);
    setOriginQuery(destQuery);
    setDestQuery(originQuery);
    if (origin && destination) void handleSearch({ origin: destination, destination: origin });
  }

  function pick(type: 'origin' | 'destination') {
    const next = type === pickingMode ? null : type;
    setPickingMode(next);
    if (next && typeof window !== 'undefined' && window.matchMedia('(max-width: 719px)').matches) {
      setMobileView('map');
    }
  }

  const unmappedLegs =
    activeJourney?.legs.filter(
      (leg) => leg.geometry_status !== 'available' && leg.geometry_status !== 'not_needed'
    ).length ?? 0;
  const hasVerifiedLeg = activeJourney?.legs.some(
    (leg) => leg.geometry_status === 'available' || leg.geometry_status === 'partial'
  );

  const mapCaptionText = unmappedLegs
    ? hasVerifiedLeg
      ? 'Mapped + estimated path'
      : 'Estimated path between stops'
    : 'Exact mapped route';

  return (
    <div className={`app-shell${expanded ? ' expanded' : ''} mobile-${mobileView}`}>
      <header className="masthead">
        <div className="brand">
          <span className="brand-symbol" aria-hidden="true">
            <Route size={20} strokeWidth={2.5} />
          </span>
          <span className="brand-name">CityFlow</span>
          <span className="city-pill">
            <MapPin size={12} aria-hidden="true" />
            Bengaluru
          </span>
        </div>

        <nav aria-label="Application">
          <button
            type="button"
            className="nav-btn active"
            onClick={() => {
              setExpanded(false);
              setMobileView('planner');
            }}
          >
            <Navigation size={14} aria-hidden="true" />
            <span>Planner</span>
          </button>
          <button
            type="button"
            className="nav-btn"
            onClick={() => toolsDialog.current?.showModal()}
          >
            <Activity size={14} aria-hidden="true" />
            <span>Live status</span>
          </button>
        </nav>
      </header>

      <div className="mobile-tabs" role="tablist" aria-label="View switch">
        <button
          type="button"
          role="tab"
          aria-selected={mobileView === 'planner'}
          onClick={() => setMobileView('planner')}
        >
          <Navigation size={14} aria-hidden="true" />
          <span>Routes</span>
          {journeys.length > 0 && <span className="tab-count">{journeys.length}</span>}
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={mobileView === 'map'}
          onClick={() => setMobileView('map')}
        >
          <MapIcon size={14} aria-hidden="true" />
          <span>Map</span>
        </button>
      </div>

      <main className="workspace">
        <aside className="planner" aria-label="Journey planner">
          <section className="trip-form">
            <div className="planner-heading">
              <div>
                <h1>Where are you headed?</h1>
                <p className="planner-subtitle">
                  Compare Metro, bus, walking, and cab routes across Bengaluru.
                </p>
              </div>
              <details className="examples">
                <summary>
                  Examples <ChevronDown size={13} aria-hidden="true" />
                </summary>
                <div className="examples-menu">
                  {PRESETS.map((p) => (
                    <button
                      type="button"
                      key={p.name}
                      onClick={(e) => {
                        applyPreset(p);
                        e.currentTarget.closest('details')?.removeAttribute('open');
                      }}
                    >
                      {p.name}
                    </button>
                  ))}
                </div>
              </details>
            </div>

            <LocationInputGroup
              origin={origin}
              destination={destination}
              originQuery={originQuery}
              destQuery={destQuery}
              pickingMode={pickingMode}
              onOriginChange={(value) => {
                invalidateJourneys();
                setOrigin(null);
                setOriginQuery(value);
              }}
              onDestinationChange={(value) => {
                invalidateJourneys();
                setDestination(null);
                setDestQuery(value);
              }}
              onSelectOrigin={(loc) => handleCoordinateSelected(loc, 'origin')}
              onSelectDestination={(loc) => handleCoordinateSelected(loc, 'destination')}
              onSwap={swap}
              onPick={pick}
            />

            <div className="mode-section">
              <span className="control-label">How do you want to travel?</span>
              <div className="mode-row" role="group" aria-label="Allowed transport modes">
                {MODE_ORDER.map((mode) => {
                  const m = modes[mode];
                  const Icon = m.icon;
                  const active = allowedModes.includes(mode);
                  return (
                    <button
                      type="button"
                      key={mode}
                      title={m.hint}
                      className={`mode-chip${active ? ' active' : ''}`}
                      onClick={() => toggleMode(mode)}
                      aria-pressed={active}
                      style={
                        active
                          ? { borderColor: `${m.color}55`, backgroundColor: m.bg, color: m.color }
                          : undefined
                      }
                    >
                      <Icon size={15} strokeWidth={2.2} aria-hidden="true" />
                      <span>{m.shortLabel}</span>
                    </button>
                  );
                })}
              </div>
            </div>

            <div className="planning-actions">
              <label className="priority" title="Choose what matters most for your trip">
                <SlidersHorizontal size={14} aria-hidden="true" />
                <select
                  aria-label="Journey priority"
                  value={objective}
                  onChange={(e) => setObjective(e.target.value as RoutingObjective)}
                >
                  {Object.entries(objectives).map(([id, label]) => (
                    <option key={id} value={id}>
                      {label}
                    </option>
                  ))}
                </select>
                <ChevronDown size={13} aria-hidden="true" />
              </label>

              <button
                type="button"
                className="primary-cta"
                disabled={loading}
                onClick={() => void handleSearch()}
              >
                {loading ? (
                  <>
                    <Loader2 size={15} className="search-spinner" aria-hidden="true" />
                    <span>Finding routes…</span>
                  </>
                ) : (
                  <>
                    <span>Find my route</span>
                    <ArrowRight size={15} aria-hidden="true" />
                  </>
                )}
              </button>
            </div>
          </section>

          {error && (
            <div className="notice" role="alert">
              {error}
            </div>
          )}

          {loading ? (
            <div className="loading-skeletons" role="status" aria-label="Finding routes">
              <p className="skeleton-caption">Comparing the best ways to get there…</p>
              {[0, 1, 2].map((n) => (
                <div className="skeleton-card" key={n} aria-hidden="true">
                  <div className="skeleton-bar wide" />
                  <div className="skeleton-bar mid" />
                  <div className="skeleton-bar short" />
                </div>
              ))}
            </div>
          ) : journeys.length > 0 ? (
            <JourneyOptions
              journeys={journeys}
              selected={selectedJourneyIndex}
              onSelect={(idx) => {
                setSelectedJourneyIndex(idx);
              }}
            />
          ) : (
            <div className="empty-state" role="status">
              <p className="empty-title">Ready when you are</p>
              <p className="empty-copy">
                Enter your starting point and destination above, or try one of these popular trips:
              </p>
              <div className="empty-chips">
                {PRESETS.slice(0, 3).map((p) => (
                  <button type="button" key={p.name} onClick={() => applyPreset(p)}>
                    {p.shortLabel}
                  </button>
                ))}
              </div>
            </div>
          )}
        </aside>

        <div className="map-panel">
          <Map
            origin={origin}
            destination={destination}
            stops={stops}
            journeys={journeys}
            selectedJourney={activeJourney}
            pickingMode={pickingMode}
            onSelectCoordinate={handleCoordinateSelected}
            onSelectJourney={(id) => {
              const idx = journeys.findIndex((j) => j.journey_id === id);
              if (idx >= 0) setSelectedJourneyIndex(idx);
            }}
            onCancelPick={() => {
              setPickingMode(null);
              setExpanded(false);
            }}
            expanded={expanded}
            onExpand={() => setExpanded(!expanded)}
          />
          {activeJourney && !pickingMode && (
            <div className="map-caption">
              <span className="map-option">
                <Route size={14} aria-hidden="true" />
                Option {selectedJourneyIndex + 1}
              </span>
              <span className={`map-status${unmappedLegs ? ' estimated' : ''}`}>
                {mapCaptionText}
              </span>
            </div>
          )}
        </div>
      </main>

      <dialog className="tools-dialog" ref={toolsDialog} aria-labelledby="tools-title">
        <div className="dialog-title">
          <h2 id="tools-title">Live network status</h2>
          <button
            type="button"
            className="dialog-close"
            aria-label="Close live status"
            onClick={() => toolsDialog.current?.close()}
          >
            <X size={18} />
          </button>
        </div>

        <p className="health">
          <CircleDot
            size={14}
            style={{ color: apiHealth?.status === 'healthy' ? '#15803d' : '#b45309' }}
            aria-hidden="true"
          />
          {apiHealth?.status === 'healthy'
            ? `${apiHealth.transit_graph.total_stops} transit stops active`
            : 'Transit service unavailable'}
          {' · '}
          {apiHealth?.streaming?.connected_to_kafka ? 'Live Kafka feed' : 'Standard traffic mode'}
        </p>

        <h3>Simulate Bengaluru traffic</h3>
        <p className="dialog-hint">Test how routes adapt under different road conditions.</p>
        <div className="scenario-grid">
          {Object.entries({
            peak_evening: 'Evening rush',
            silk_board_gridlock: 'Silk Board jam',
            monsoon_rain: 'Monsoon rain',
            reset: 'Normal traffic',
          }).map(([id, label]) => (
            <button
              type="button"
              disabled={isSimulating}
              aria-pressed={activeScenario === id}
              key={id}
              onClick={() => void handleRunSimulation(id)}
            >
              <span>{label}</span>
              {activeScenario === id && <Check size={14} aria-hidden="true" />}
            </button>
          ))}
        </div>

        {corridors.length > 0 && (
          <>
            <h3>Road corridors</h3>
            {corridors.map((c) => (
              <p className="corridor" key={c.corridor_name}>
                <span>{c.corridor_name}</span>
                <span className="corridor-stat">
                  {c.avg_speed_kmh} km/h · {c.health_index}%
                </span>
              </p>
            ))}
          </>
        )}

        <footer>
          <a href="/api/v1/docs" target="_blank" rel="noreferrer">
            <BookOpen size={14} aria-hidden="true" />
            API docs
          </a>
          <a href="https://github.com/KaushikBalaji05/cityflow" target="_blank" rel="noreferrer">
            <Github size={14} aria-hidden="true" />
            GitHub
          </a>
        </footer>
      </dialog>
    </div>
  );
}
