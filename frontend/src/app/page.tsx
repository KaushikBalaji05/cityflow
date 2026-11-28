'use client';

import React, { useState, useEffect, useRef } from 'react';
import { ArrowDownUp, ArrowRight, BookOpen, Check, ChevronDown, CircleDot, Crosshair, Github, MapPin, Navigation2, Radio, Route, Settings2, X } from 'lucide-react';
import JourneyOptions from '@/components/JourneyOptions';
import { modes } from '@/lib/journey-display';
import dynamic from 'next/dynamic';
import LocationSearch from '@/components/LocationSearch';
import { CorridorMetric, Journey, Location, RoutingObjective, StopItem, TransportMode } from '@/types/journey';
import { planJourney, fetchHealth, fetchStops, fetchLiveCorridors, triggerSimulationTick, resetSimulationDelays } from '@/lib/api';

// Dynamically import Map component to avoid SSR window issues
const Map = dynamic(() => import('@/components/Map'), {
  ssr: false,
  loading: () => <div className="map-loading">Loading the Bengaluru map…</div>,
});

const PRESETS = [
  {
    name: 'Murugeshpalya ➔ Whitefield (Direct Bus 335-E)',
    origin: { lat: 12.9581, lon: 77.6572, name: 'Murugeshpalya, Bengaluru' },
    dest: { lat: 12.9698, lon: 77.7499, name: 'Whitefield (Kadugodi) Metro' },
  },
  {
    name: 'Indiranagar ➔ Whitefield (Tech Hub)',
    origin: { lat: 12.9784, lon: 77.6408, name: 'Indiranagar Metro Station' },
    dest: { lat: 12.9698, lon: 77.7499, name: 'Whitefield (Kadugodi) Metro' },
  },
  {
    name: 'Majestic KBS ➔ Central Silk Board',
    origin: { lat: 12.9772, lon: 77.5713, name: 'Kempegowda Bus Station (Majestic)' },
    dest: { lat: 12.9172, lon: 77.6227, name: 'Central Silk Board Interchange' },
  },
  {
    name: 'Hebbal Flyover ➔ Bellandur EcoSpace',
    origin: { lat: 13.0358, lon: 77.5970, name: 'Hebbal Flyover Bus Station' },
    dest: { lat: 12.9260, lon: 77.6845, name: 'Bellandur Ecospace' },
  },
  {
    name: 'Banashankari ➔ MG Road (Metro Transfer)',
    origin: { lat: 12.9155, lon: 77.5736, name: 'Banashankari Metro Station' },
    dest: { lat: 12.9755, lon: 77.6066, name: 'MG Road Metro Station' },
  },
];

const objectives: Record<RoutingObjective, string> = {
  fastest: 'Fastest journey', lowest_cost: 'Lowest estimated fare', least_walking: 'Least walking',
  fewest_transfers: 'Fewest transfers', balanced: 'Balance time, fare and walking',
};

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

  // Load health & stops on mount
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
      // Recalculate journeys with live delay state
      if (version === requestVersion.current) void handleSearch();
    } catch (err: any) {
      setError('The traffic simulation could not be updated.');
    } finally {
      setIsSimulating(false);
    }
  };

  // Initial search
  useEffect(() => {
    if (origin && destination) void handleSearch();
  }, [objective, allowedModes]);

  const handleSearch = async (selection?: { origin: Location; destination: Location }) => {
    const from = selection?.origin ?? origin;
    const to = selection?.destination ?? destination;
    const version = ++requestVersion.current;
    if (!from || !to) {
      setError('Please select both Origin and Destination');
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
      if (allowedModes.some(m => m === 'bus' || m === 'metro') &&
          res.journeys.every(j => j.total_duration_sec > 0) &&
          !res.journeys.some(j => j.modes_used.includes('bus') || j.modes_used.includes('metro'))) {
        setError('No transit journey found within current coverage and walking radius. Any walking or driving options shown are estimates.');
      }
      setSelectedJourneyIndex(0);
    } catch (err: any) {
      if (version === requestVersion.current) setError(err.message || 'Routing computation failed');
    } finally {
      if (version === requestVersion.current) setLoading(false);
    }
  };

  const toggleMode = (mode: TransportMode) => {
    setAllowedModes((prev) => {
      const next = prev.includes(mode) ? prev.filter((m) => m !== mode) : [...prev, mode];
      return next.length > 0 ? next : [mode]; // Keep at least one mode
    });
  };

  const handleCoordinateSelected = (loc: Location, type: 'origin' | 'destination') => {
    invalidateJourneys();
    setExpanded(false);
    if (type === 'origin') {
      setOrigin(loc);
      setOriginQuery(loc.name || `(${loc.lat}, ${loc.lon})`);
      setPickingMode(null);
    } else {
      setDestination(loc);
      setDestQuery(loc.name || `(${loc.lat}, ${loc.lon})`);
      setPickingMode(null);
    }
  };

  const applyPreset = (preset: typeof PRESETS[0]) => {
    setOrigin(preset.origin);
    setOriginQuery(preset.origin.name);
    setDestination(preset.dest);
    setDestQuery(preset.dest.name);
    // Pass the new endpoints directly; React state still contains the previous pair.
    void handleSearch({ origin: preset.origin, destination: preset.dest });
  };

  const activeJourney = journeys[selectedJourneyIndex] || null;

  function swap() {
    invalidateJourneys();
    setPickingMode(null);
    setOrigin(destination); setDestination(origin);
    setOriginQuery(destQuery); setDestQuery(originQuery);
    if (origin && destination) void handleSearch({ origin: destination, destination: origin });
  }

  function pick(type: 'origin' | 'destination') {
    setPickingMode(type === pickingMode ? null : type);
    if (type !== pickingMode && window.matchMedia('(max-width: 719px)').matches) setExpanded(true);
  }

  const gaps = activeJourney?.legs.filter(leg => leg.geometry_status !== 'available' && leg.geometry_status !== 'not_needed').length ?? 0;
  const mapped = activeJourney?.legs.some(leg => leg.geometry_status === 'available' || leg.geometry_status === 'partial');
  return <div className={'app-shell' + (expanded ? ' expanded' : '')}>
    <header className="masthead">
      <div className="brand"><span className="brand-symbol"><Route size={25} strokeWidth={2.6}/></span><span>CityFlow</span></div>
      <span className="city-name"><MapPin size={15}/>Bengaluru</span>
      <nav aria-label="Application"><button className="planner-link" onClick={() => setExpanded(false)}><Navigation2 size={15}/>Journey planner</button>
        <button className="network-link" onClick={() => toolsDialog.current?.showModal()}><Radio size={16}/><span>Network tools</span></button></nav>
    </header>
    <main className="workspace">
      <aside className="planner" aria-label="Journey planner">
        <section className="trip-form">
          <div className="planner-heading"><h1>Plan your journey</h1><details className="examples"><summary>Examples <ChevronDown size={14}/></summary>
            <div>{PRESETS.map(p => <button key={p.name} onClick={e => { applyPreset(p); e.currentTarget.closest('details')?.removeAttribute('open'); }}>{p.name}</button>)}</div>
          </details></div>
          <div className="endpoint-group">
            {(['origin', 'destination'] as const).map((key, i) => {
              const first = i === 0;
              const label = first ? 'Origin' : 'Destination';
              const location = first ? origin : destination;
              return <div className="endpoint" key={key}>
                <span className={'endpoint-mark ' + key}>{first ? 'A' : 'B'}</span>
                <div className="endpoint-field"><span className="field-label">{first ? 'From' : 'To'}</span>
                  <LocationSearch label={label} value={first ? originQuery : destQuery} selected={location}
                    onChange={value => { invalidateJourneys(); if (first) { setOrigin(null); setOriginQuery(value); } else { setDestination(null); setDestQuery(value); } }}
                    onSelect={loc => handleCoordinateSelected(loc, key)} /></div>
                <button className="pick-action" aria-label={'Pick ' + key + ' on map'} aria-pressed={pickingMode === key} onClick={() => pick(key)}><Crosshair size={17}/></button>
              </div>;
            })}
            <button aria-label="Swap origin and destination" title="Swap locations" onClick={swap} className="swap"><ArrowDownUp size={15}/></button>
          </div>
          <div className="mode-row" aria-label="Allowed transport modes">
            {(['metro','bus','walk','drive'] as const).map(mode => { const m = modes[mode]; const Icon = m.icon;
              return <button key={mode} onClick={() => toggleMode(mode)} aria-pressed={allowedModes.includes(mode)}><Icon size={16}/>{m.label}</button>; })}
          </div>
          <div className="planning-actions"><label className="priority"><Settings2 size={15}/><select aria-label="Journey priority" value={objective} onChange={e => setObjective(e.target.value as RoutingObjective)}>
            {Object.entries(objectives).map(([id, label]) => <option key={id} value={id}>{label}</option>)}</select><ChevronDown size={13}/></label>
            <button className="primary" disabled={loading} onClick={() => void handleSearch()}>{loading ? 'Finding journeys…' : 'Find journeys'}<ArrowRight size={16}/></button></div>
        </section>
        {error && <p className="notice" role="alert">{error}</p>}
        {journeys.length ? <JourneyOptions journeys={journeys} selected={selectedJourneyIndex} onSelect={setSelectedJourneyIndex}/> :
          <p className="empty-state" role="status">{loading ? 'Comparing journey options…' : 'Select your endpoints to find a journey.'}</p>}
      </aside>
      <div className="map-panel">
        <Map origin={origin} destination={destination} stops={stops} journeys={journeys} selectedJourney={activeJourney}
          pickingMode={pickingMode} onSelectCoordinate={handleCoordinateSelected}
          onSelectJourney={id => { const idx = journeys.findIndex(j => j.journey_id === id); if (idx >= 0) setSelectedJourneyIndex(idx); }}
          onCancelPick={() => { setPickingMode(null); setExpanded(false); }} expanded={expanded} onExpand={() => setExpanded(!expanded)}/>
        {activeJourney && !pickingMode && <div className="map-caption"><span className="map-option"><Route size={15}/>Option {selectedJourneyIndex + 1}</span>
          <span>{gaps ? mapped ? 'Partial route on map' : 'Alignment unavailable' : 'Selected journey'}</span></div>}
      </div>
    </main>
    <dialog className="tools-dialog" ref={toolsDialog} aria-labelledby="tools-title">
      <div className="dialog-title"><h2 id="tools-title">Network tools</h2><button aria-label="Close network tools" onClick={() => toolsDialog.current?.close()}><X/></button></div>
      <p className="health"><CircleDot size={15}/>{apiHealth?.status === 'healthy' ? apiHealth.transit_graph.total_stops + ' transit stops connected' : 'Backend unavailable'}
        {' · '}{apiHealth?.streaming?.connected_to_kafka ? 'Kafka' : 'In-memory stream'}</p>
      <h3>Traffic simulation</h3><div className="scenario-grid">{Object.entries({peak_evening: 'Evening rush', silk_board_gridlock: 'Silk Board gridlock', monsoon_rain: 'Monsoon rain', reset: 'Reset delays'}).map(([id,label]) =>
        <button disabled={isSimulating} aria-pressed={activeScenario === id} key={id} onClick={() => void handleRunSimulation(id)}>{label}{activeScenario === id && <Check size={14}/>}</button>)}</div>
      {corridors.length > 0 && <><h3>Corridor conditions</h3>{corridors.map(c => <p className="corridor" key={c.corridor_name}><span>{c.corridor_name}</span><span>{c.avg_speed_kmh} km/h · {c.health_index}%</span></p>)}</>}
      <footer><a href="/api/v1/docs" target="_blank" rel="noreferrer"><BookOpen size={15}/>API docs</a><a href="https://github.com/KaushikBalaji05/cityflow" target="_blank" rel="noreferrer"><Github size={15}/>GitHub</a></footer>
    </dialog>
  </div>;
}
