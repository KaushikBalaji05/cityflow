'use client';

import { useEffect, useRef, useState } from 'react';
import maplibregl, { GeoJSONSource } from 'maplibre-gl';
import { Expand, Layers, LocateFixed, Minimize, X } from 'lucide-react';
import { Journey, Location, StopItem } from '@/types/journey';
import { routeFeatures } from '@/lib/journey-display';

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
const legend = [['BMTC bus', '#1859aa'], ['Purple Line', '#80419b'], ['Green Line', '#207443'],
  ['Walking', '#536069'], ['Cab / auto', '#a95c0b'], ['Alternative', '#89978d']];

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
      map = new maplibregl.Map({ container: container.current, style: 'https://tiles.openfreemap.org/styles/liberty',
        center: [77.63, 12.974], zoom: 11.5, attributionControl: false });
    } catch {
      setMapError('Interactive map unavailable. Your journey steps are below.');
      return;
    }
    mapRef.current = map;
    map.addControl(new maplibregl.NavigationControl({ showCompass: false }), 'top-right');
    map.addControl(new maplibregl.AttributionControl({ compact: true }), 'bottom-right');
    const resize = new ResizeObserver(() => map.resize());
    resize.observe(container.current);
    map.on('error', () => { if (!map.isStyleLoaded()) setMapError('Some map tiles could not be loaded.'); });
    map.on('load', () => {
      map.addSource('journeys', { type: 'geojson', data: { ...empty, features: [] } });
      for (const active of [false, true]) {
        for (const walk of [false, true]) {
          map.addLayer({
            id: (active ? 'selected-' : 'alternative-') + (walk ? 'walk' : 'ride'),
            type: 'line', source: 'journeys',
            filter: ['all', ['==', ['get', 'active'], active], ['==', ['get', 'walk'], walk]],
            layout: { 'line-cap': 'round', 'line-join': 'round' },
            paint: { 'line-color': active ? ['get', 'color'] : '#798a86',
              'line-width': active ? (walk ? 4 : 6) : 3.5, 'line-opacity': active ? 1 : 0.6,
              ...(walk ? { 'line-dasharray': [1, 1.65] } : {}) },
          });
        }
      }
      map.addSource('stops', { type: 'geojson', data: { ...empty, features: [] } });
      map.addLayer({ id: 'stops', type: 'circle', source: 'stops', minzoom: 11,
        paint: { 'circle-radius': ['case', ['get', 'hub'], 5, 3],
          'circle-color': ['get', 'color'], 'circle-stroke-width': 1.8, 'circle-stroke-color': '#fff' } });
      setReady(true);
      setMapError('');
    });
    map.on('click', event => {
      const p = current.current;
      if (p.pickingMode) {
        const { lat, lng } = event.lngLat;
        p.onSelectCoordinate({ lat, lon: lng, name: `Map pin (${lat.toFixed(4)}, ${lng.toFixed(4)})` }, p.pickingMode);
        return;
      }
      if (!map.getLayer('stops')) return;
      const hit = map.queryRenderedFeatures(event.point, { layers: ['stops', 'selected-ride', 'selected-walk', 'alternative-ride', 'alternative-walk'] })[0];
      if (hit?.layer.id === 'stops') {
        const stop = p.stops.find(s => s.id === hit.properties.id);
        if (!stop) return;
        const box = document.createElement('div');
        const title = document.createElement('strong');
        title.textContent = stop.name;
        box.append(title);
        const line = document.createElement('p');
        line.textContent = stop.line || stop.mode;
        box.append(line);
        const popup = new maplibregl.Popup({ offset: 8 }).setLngLat([stop.lon, stop.lat]);
        for (const end of ['origin', 'destination'] as const) {
          const button = document.createElement('button');
          button.textContent = end === 'origin' ? 'Start here' : 'Go here';
          button.onclick = () => { current.current.onSelectCoordinate(stop, end); popup.remove(); };
          box.append(button);
        }
        popup.setDOMContent(box).addTo(map);
      } else if (hit?.properties.journey) p.onSelectJourney(hit.properties.journey);
    });
    return () => { resize.disconnect(); map.remove(); mapRef.current = null; setReady(false); };
  }, []);

  useEffect(() => {
    const map = mapRef.current;
    if (!map || !ready) return;
    (map.getSource('stops') as GeoJSONSource).setData({ type: 'FeatureCollection', features: stops.map(stop => ({
      type: 'Feature', geometry: { type: 'Point', coordinates: [stop.lon, stop.lat] },
      properties: { id: stop.id, hub: stop.transfer_hub, color: stop.mode === 'bus' ? '#1859aa' :
        /Green/i.test(stop.line || '') ? '#207443' : '#80419b' },
    })) });
  }, [ready, stops]);

  useEffect(() => {
    const map = mapRef.current;
    if (!map || !ready) return;
    const features = routeFeatures(journeys, selectedJourney);
    (map.getSource('journeys') as GeoJSONSource).setData({ type: 'FeatureCollection', features });
    const bounds = new maplibregl.LngLatBounds();
    for (const loc of [origin, destination]) if (loc) bounds.extend([loc.lon, loc.lat]);
    for (const f of features) if (f.properties?.active) {
      for (const [x, y] of f.geometry.coordinates) bounds.extend([x, y]);
    }
    boundsRef.current = bounds.isEmpty() ? null : bounds;
    if (!bounds.isEmpty()) map.fitBounds(bounds, { padding: 55, maxZoom: 15, duration: 400 });
    const markers: maplibregl.Marker[] = [];
    function pin(loc: Location, label: string, title: string, cls: string) {
      const el = document.createElement('div');
      el.className = 'map-pin ' + cls;
      el.textContent = label;
      el.title = title;
      el.setAttribute('aria-label', title);
      markers.push(new maplibregl.Marker({ element: el }).setLngLat([loc.lon, loc.lat]).addTo(map!));
    }
    const transit = selectedJourney?.legs.filter(l => l.mode === 'bus' || l.mode === 'metro') ?? [];
    for (const [idx, leg] of transit.entries()) if (idx > 0) {
      pin({ lat: leg.from_lat, lon: leg.from_lon }, '⇄', 'Transfer at ' + leg.from_stop_name, 'transfer');
    }
    if (origin) pin(origin, 'A', 'Origin · ' + origin.name, 'origin-pin');
    if (destination) pin(destination, 'B', 'Destination · ' + destination.name, 'dest-pin');
    return () => markers.forEach(marker => marker.remove());
  }, [ready, journeys, selectedJourney, origin, destination]);

  return <section className={'atlas' + (pickingMode ? ' picking' : '')} aria-label="Journey map">
    <div ref={container} className="map-canvas" />
    <div className="map-actions">
      <button className="map-button" onClick={props.onExpand} aria-label={props.expanded ? 'Show journey planner' : 'Expand map'}>
        {props.expanded ? <Minimize /> : <Expand />}</button>
      <button className="map-button" aria-label="Fit journey to map" onClick={() => {
        if (boundsRef.current) mapRef.current?.fitBounds(boundsRef.current, { padding: 55, maxZoom: 15 });
      }}><LocateFixed /></button>
    </div>
    {pickingMode && <div className="pick-note">Choose {pickingMode} on the map<button aria-label="Cancel map selection" onClick={props.onCancelPick}><X size={16}/></button></div>}
    {mapError && <div className="map-error" role="status">{mapError}</div>}
    <div className="map-key">
      {showLegend && <div className="legend-items">{legend.map(([label,color]) =>
        <div key={label}><i style={{ borderColor: color, borderStyle: label === 'Walking' ? 'dashed' : 'solid' }}/>{label}</div>)}</div>}
      <button onClick={() => setShowLegend(!showLegend)} aria-expanded={showLegend}><Layers size={16}/>Map key</button>
    </div>
  </section>;
}
