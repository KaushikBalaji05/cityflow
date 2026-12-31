'use client';

import { useEffect, useRef, useState } from 'react';
import maplibregl, { GeoJSONSource } from 'maplibre-gl';
import { Expand, Layers, LocateFixed, Minimize, X } from 'lucide-react';
import { Journey, Location, StopItem } from '@/types/journey';
import {
  approximateRouteFeatures,
  GREEN_LINE_COLOR,
  metroLineColor,
  PINK_LINE_COLOR,
  PURPLE_LINE_COLOR,
  routeFeatures,
  YELLOW_LINE_COLOR,
} from '@/lib/journey-display';

type Endpoint = 'origin' | 'destination';

interface MapProps {
  origin: Location | null;
  destination: Location | null;
  stops: StopItem[];
  journeys: Journey[];
  selectedJourney: Journey | null;
  pickingMode: Endpoint | null;
  onSelectCoordinate: (loc: Location, endpoint: Endpoint) => void;
  onSelectJourney: (id: string) => void;
  onCancelPick: () => void;
  expanded: boolean;
  onExpand: () => void;
}

const empty = { type: 'FeatureCollection', features: [] } as const;

const legend: Array<{ label: string; color: string; dashed?: boolean }> = [
  { label: 'Metro · Purple Line', color: PURPLE_LINE_COLOR },
  { label: 'Metro · Green Line', color: GREEN_LINE_COLOR },
  { label: 'Metro · Yellow Line', color: YELLOW_LINE_COLOR },
  { label: 'Metro · Pink Line', color: PINK_LINE_COLOR },
  { label: 'BMTC bus', color: '#2563eb' },
  { label: 'Walking', color: '#64748b', dashed: true },
  { label: 'Cab / auto', color: '#d97706' },
  { label: 'Estimated path', color: '#64748b', dashed: true },
];

export default function Map(props: MapProps) {
  const container = useRef<HTMLDivElement>(null);
  const mapRef = useRef<maplibregl.Map | null>(null);
  const current = useRef(props);
  current.current = props;
  const [ready, setReady] = useState(false);
  const [mapError, setMapError] = useState('');
  const [showLegend, setShowLegend] = useState(false);
  const boundsRef = useRef<maplibregl.LngLatBounds | null>(null);
  const { origin, destination, stops, journeys, selectedJourney, pickingMode } = props;

  useEffect(() => {
    if (!container.current) return;
    let map: maplibregl.Map;
    try {
      map = new maplibregl.Map({
        container: container.current,
        style: 'https://tiles.openfreemap.org/styles/liberty',
        center: [77.63, 12.9716],
        zoom: 11.6,
        attributionControl: false,
      });
    } catch {
      setMapError('Interactive map is unavailable right now. Your route steps are listed in the planner.');
      return;
    }

    mapRef.current = map;
    map.addControl(new maplibregl.NavigationControl({ showCompass: false }), 'top-right');
    map.addControl(new maplibregl.AttributionControl({ compact: true }), 'bottom-right');

    let wasHidden = container.current.clientWidth === 0 || container.current.clientHeight === 0;
    const resize = new ResizeObserver((entries) => {
      map.resize();
      const rect = entries[0]?.contentRect;
      const isVisible = Boolean(rect && rect.width > 0 && rect.height > 0);
      if (wasHidden && isVisible && boundsRef.current) {
        map.fitBounds(boundsRef.current, { padding: 56, maxZoom: 15, duration: 0 });
      }
      wasHidden = !isVisible;
    });
    resize.observe(container.current);

    map.on('error', () => {
      if (!map.isStyleLoaded()) setMapError('Some map tiles could not be loaded.');
    });

    map.on('load', () => {
      map.addSource('journeys', { type: 'geojson', data: { ...empty, features: [] } });
      map.addSource('approx-journeys', { type: 'geojson', data: { ...empty, features: [] } });

      // Approximate straight-line stop-to-stop fallback for unmapped legs
      map.addLayer({
        id: 'selected-approx',
        type: 'line',
        source: 'approx-journeys',
        layout: { 'line-cap': 'round', 'line-join': 'round' },
        paint: {
          'line-color': ['get', 'color'],
          'line-width': ['case', ['get', 'walk'], 3, 4.5],
          'line-opacity': 0.72,
          'line-dasharray': [2, 2.2],
        },
      });

      // Verified geometries (alternatives beneath selected)
      for (const active of [false, true]) {
        for (const walk of [false, true]) {
          if (active && !walk) {
            // Subtle white halo under active transit/drive lines for map contrast
            map.addLayer({
              id: 'selected-ride-casing',
              type: 'line',
              source: 'journeys',
              filter: ['all', ['==', ['get', 'active'], true], ['==', ['get', 'walk'], false]],
              layout: { 'line-cap': 'round', 'line-join': 'round' },
              paint: {
                'line-color': '#ffffff',
                'line-width': 9,
                'line-opacity': 0.85,
              },
            });
          }
          map.addLayer({
            id: (active ? 'selected-' : 'alternative-') + (walk ? 'walk' : 'ride'),
            type: 'line',
            source: 'journeys',
            filter: ['all', ['==', ['get', 'active'], active], ['==', ['get', 'walk'], walk]],
            layout: { 'line-cap': 'round', 'line-join': 'round' },
            paint: {
              'line-color': active ? ['get', 'color'] : '#94a3b8',
              'line-width': active ? (walk ? 3.5 : 5.5) : 3,
              'line-opacity': active ? 0.98 : 0.45,
              ...(walk ? { 'line-dasharray': [1, 1.8] } : {}),
            },
          });
        }
      }

      map.addSource('stops', { type: 'geojson', data: { ...empty, features: [] } });
      map.addLayer({
        id: 'stops',
        type: 'circle',
        source: 'stops',
        minzoom: 11.5,
        paint: {
          'circle-radius': ['case', ['get', 'hub'], 5, 3],
          'circle-color': ['get', 'color'],
          'circle-stroke-width': 1.8,
          'circle-stroke-color': '#ffffff',
        },
      });

      setReady(true);
      setMapError('');
    });

    map.on('click', (event) => {
      const p = current.current;
      if (p.pickingMode) {
        const { lat, lng } = event.lngLat;
        p.onSelectCoordinate(
          { lat, lon: lng, name: `Pinned spot (${lat.toFixed(4)}, ${lng.toFixed(4)})` },
          p.pickingMode
        );
        return;
      }
      if (!map.getLayer('stops')) return;
      const hit = map.queryRenderedFeatures(event.point, {
        layers: ['stops', 'selected-ride', 'selected-walk', 'alternative-ride', 'alternative-walk'],
      })[0];
      if (hit?.layer.id === 'stops') {
        const stop = p.stops.find((s) => s.id === hit.properties.id);
        if (!stop) return;
        const box = document.createElement('div');
        box.className = 'stop-popup';
        const title = document.createElement('strong');
        title.textContent = stop.name;
        box.append(title);
        const line = document.createElement('p');
        line.textContent = stop.line || (stop.mode === 'metro' ? 'Namma Metro' : 'BMTC Bus Stop');
        box.append(line);
        const actions = document.createElement('div');
        actions.className = 'stop-popup-actions';
        const popup = new maplibregl.Popup({ offset: 10 }).setLngLat([stop.lon, stop.lat]);
        for (const end of ['origin', 'destination'] as const) {
          const button = document.createElement('button');
          button.type = 'button';
          button.textContent = end === 'origin' ? 'Start here' : 'Go here';
          button.onclick = () => {
            current.current.onSelectCoordinate(stop, end);
            popup.remove();
          };
          actions.append(button);
        }
        box.append(actions);
        popup.setDOMContent(box).addTo(map);
      } else if (hit?.properties.journey) {
        p.onSelectJourney(hit.properties.journey);
      }
    });

    map.on('mouseenter', 'stops', () => {
      if (!current.current.pickingMode) map.getCanvas().style.cursor = 'pointer';
    });
    map.on('mouseleave', 'stops', () => {
      if (!current.current.pickingMode) map.getCanvas().style.cursor = '';
    });

    return () => {
      resize.disconnect();
      map.remove();
      mapRef.current = null;
      setReady(false);
    };
  }, []);

  useEffect(() => {
    const map = mapRef.current;
    if (!map || !ready) return;
    (map.getSource('stops') as GeoJSONSource).setData({
      type: 'FeatureCollection',
      features: stops.map((stop) => ({
        type: 'Feature',
        geometry: { type: 'Point', coordinates: [stop.lon, stop.lat] },
        properties: {
          id: stop.id,
          hub: stop.transfer_hub,
          color: stop.mode === 'bus' ? '#2563eb' : metroLineColor(stop.line),
        },
      })),
    });
  }, [ready, stops]);

  useEffect(() => {
    const map = mapRef.current;
    if (!map || !ready) return;

    const features = routeFeatures(journeys, selectedJourney);
    const approxFeatures = approximateRouteFeatures(selectedJourney);

    (map.getSource('journeys') as GeoJSONSource).setData({
      type: 'FeatureCollection',
      features,
    });
    (map.getSource('approx-journeys') as GeoJSONSource).setData({
      type: 'FeatureCollection',
      features: approxFeatures,
    });

    const bounds = new maplibregl.LngLatBounds();
    for (const loc of [origin, destination]) {
      if (loc) bounds.extend([loc.lon, loc.lat]);
    }
    for (const f of [...features, ...approxFeatures]) {
      if (f.properties?.active) {
        for (const [x, y] of f.geometry.coordinates) bounds.extend([x, y]);
      }
    }
    boundsRef.current = bounds.isEmpty() ? null : bounds;
    if (!bounds.isEmpty()) {
      map.fitBounds(bounds, { padding: 64, maxZoom: 15, duration: 420 });
    }

    const markers: maplibregl.Marker[] = [];
    function pin(loc: Location, label: string, title: string, cls: string) {
      const el = document.createElement('div');
      el.className = 'map-pin ' + cls;
      el.textContent = label;
      el.title = title;
      el.setAttribute('aria-label', title);
      markers.push(new maplibregl.Marker({ element: el }).setLngLat([loc.lon, loc.lat]).addTo(map!));
    }

    const transit = selectedJourney?.legs.filter((l) => l.mode === 'bus' || l.mode === 'metro') ?? [];
    for (const [idx, leg] of transit.entries()) {
      if (idx > 0) {
        pin({ lat: leg.from_lat, lon: leg.from_lon }, '⇄', `Change at ${leg.from_stop_name}`, 'transfer');
      }
    }
    if (origin) pin(origin, 'A', `Starting point · ${origin.name || 'Selected'}`, 'origin-pin');
    if (destination) pin(destination, 'B', `Destination · ${destination.name || 'Selected'}`, 'dest-pin');

    return () => markers.forEach((marker) => marker.remove());
  }, [ready, journeys, selectedJourney, origin, destination]);

  return (
    <section className={'atlas' + (pickingMode ? ' picking' : '')} aria-label="Journey map">
      <div ref={container} className="map-canvas" />

      <div className="map-actions">
        <button
          type="button"
          className="map-button"
          title={props.expanded ? 'Show route planner' : 'Expand map'}
          onClick={props.onExpand}
          aria-label={props.expanded ? 'Show journey planner' : 'Expand map'}
        >
          {props.expanded ? <Minimize size={16} /> : <Expand size={16} />}
        </button>
        <button
          type="button"
          className="map-button"
          title="Recenter route"
          aria-label="Fit journey to map"
          onClick={() => {
            if (boundsRef.current) mapRef.current?.fitBounds(boundsRef.current, { padding: 64, maxZoom: 15 });
          }}
        >
          <LocateFixed size={16} />
        </button>
      </div>

      {pickingMode && (
        <div className="pick-note" role="status">
          <span>Tap the map to set your {pickingMode === 'origin' ? 'starting point' : 'destination'}</span>
          <button type="button" aria-label="Cancel map selection" onClick={props.onCancelPick}>
            <X size={15} />
          </button>
        </div>
      )}

      {mapError && (
        <div className="map-error" role="status">
          {mapError}
        </div>
      )}

      <div className="map-key">
        {showLegend && (
          <div className="legend-items">
            {legend.map((item) => (
              <div key={item.label}>
                <i
                  style={{
                    borderColor: item.color,
                    borderStyle: item.dashed ? 'dashed' : 'solid',
                  }}
                />
                <span>{item.label}</span>
              </div>
            ))}
          </div>
        )}
        <button
          type="button"
          onClick={() => setShowLegend((s) => !s)}
          aria-expanded={showLegend}
        >
          <Layers size={15} aria-hidden="true" />
          <span>Map key</span>
        </button>
      </div>
    </section>
  );
}
