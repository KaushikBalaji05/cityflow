import { useState } from 'react';
import { ArrowRight, ArrowRightLeft, ChevronDown, ChevronRight, Footprints, MapPinOff } from 'lucide-react';
import type { Journey } from '@/types/journey';
import { duration, distance, legColor, modes } from '@/lib/journey-display';

export default function JourneyOptions({ journeys, selected, onSelect }: {
  journeys: Journey[]; selected: number; onSelect: (index: number) => void;
}) {
  const [open, setOpen] = useState<string | null>(null);
  return <section className="options" aria-label="Journey options">
    <div className="section-title"><h2>Journey options</h2><span>{journeys.length} available</span></div>
    {journeys.map((journey, i) => {
      const active = i === selected;
      const detail = open === journey.journey_id && active;
      return <article key={journey.journey_id} className={'option' + (active ? ' active' : '')}>
        <button className="option-main" aria-pressed={active} onClick={() => onSelect(i)} aria-label={`Show option ${i + 1} on map`}>
          <span className="option-heading"><span className="option-number">{String(i + 1).padStart(2, '0')}</span>
            <strong>{duration(journey.total_duration_sec)}</strong>
            <span className="fare">₹{Math.round(journey.estimated_fare_inr)} <small>est.</small></span></span>
          <span className="sequence">{journey.legs.filter(l => l.distance_meters > 0 || journey.legs.length === 1).map((leg, idx) => {
            const Icon = modes[leg.mode].icon;
            let label = modes[leg.mode].label;
            if (leg.mode === 'metro') label = /green/i.test(leg.route_name) ? 'Green' : 'Purple';
            if (leg.mode === 'bus') label = leg.route_name.match(/Route ([\w-]+)/i)?.[1] || 'BMTC';
            return <span className="sequence-step" key={leg.leg_index}>
              {idx > 0 && <ChevronRight className="divider-icon" size={12}/>}
              <Icon size={15} style={{ color: legColor(leg) }}/>{label}</span>;
          })}</span>
          <span className="option-metrics"><span><Footprints/>{distance(journey.total_walking_distance_meters)} walk</span>
            <span><ArrowRightLeft/>{journey.total_transfers} {journey.total_transfers === 1 ? 'transfer' : 'transfers'}</span></span>
        </button>
        {active && <button className="details-action" aria-expanded={detail} onClick={() => setOpen(detail ? null : journey.journey_id)}>
          {detail ? 'Hide steps' : 'Journey steps'}<ChevronDown size={14}/></button>}
        {detail && <div className="steps"><ol>{journey.legs.map(leg => {
          const Icon = modes[leg.mode].icon;
          return <li key={leg.leg_index}><Icon size={17} style={{ color: legColor(leg) }}/>
            <div><strong>{leg.route_name}</strong><p>{leg.from_stop_name} <ArrowRight size={12}/> {leg.to_stop_name}</p>
              <small>{duration(leg.duration_sec)} · {distance(leg.distance_meters)}
                {leg.waiting_time_sec > 0 && ' · ' + duration(leg.waiting_time_sec) + ' wait'}
                {leg.estimated_fare_inr > 0 && ' · ₹' + leg.estimated_fare_inr + ' est.'}</small>
              <p className="leg-timing">Trip +{duration(leg.departure_time_offset_sec)} to +{duration(leg.arrival_time_offset_sec)} including waits</p>
              {leg.geometry_source?.startsWith('https://www.openstreetmap.org/relation/') &&
                <a className="alignment-credit" href={leg.geometry_source} target="_blank" rel="noreferrer">Mapped transit alignment · OpenStreetMap</a>}
              {leg.intermediate_stops.length > 0 && <details><summary>{leg.intermediate_stops.length} intermediate stops</summary><p>{leg.intermediate_stops.join(' → ')}</p></details>}
              {leg.geometry_note && <p className="leg-note"><MapPinOff size={13}/>{leg.geometry_note}</p>}
            </div></li>;
        })}</ol><details><summary>Journey estimates</summary>{journey.assumptions.map(a => <p key={a}>{a}</p>)}</details></div>}
      </article>;
    })}
  </section>;
}
