'use client';

import { ChevronDown, Info } from 'lucide-react';
import type { Journey } from '@/types/journey';
import { distance, duration, formatFriendlyLegTitle, legColor, modes } from '@/lib/journey-display';

export default function RouteTimeline({ journey }: { journey: Journey }) {
  const visibleLegs = journey.legs.filter((l) => l.distance_meters > 0 || journey.legs.length === 1);
  const startName = visibleLegs[0]?.from_stop_name || 'Starting point';
  const endName = visibleLegs[visibleLegs.length - 1]?.to_stop_name || 'Destination';

  return (
    <div className="timeline">
      <div className="timeline-endpoint start">
        <span className="timeline-node origin" aria-hidden="true" />
        <div className="timeline-endpoint-text">
          <span className="timeline-kicker">Start</span>
          <strong>{startName}</strong>
        </div>
      </div>

      <ol className="timeline-legs">
        {visibleLegs.map((leg, idx) => {
          const Icon = modes[leg.mode].icon;
          const color = legColor(leg);
          const isWalk = leg.mode === 'walk';
          const isLast = idx === visibleLegs.length - 1;
          const showIntermediate = leg.intermediate_stops && leg.intermediate_stops.length > 0;
          const unmapped = leg.geometry_status === 'unavailable';
          const partial = leg.geometry_status === 'partial';

          return (
            <li key={leg.leg_index} className="timeline-leg">
              <div className="timeline-rail" aria-hidden="true">
                <span
                  className={`timeline-line${isWalk ? ' dashed' : ''}`}
                  style={{ borderColor: color }}
                />
                <span className="timeline-mode-dot" style={{ backgroundColor: color }}>
                  <Icon size={12} strokeWidth={2.4} />
                </span>
              </div>

              <div className="timeline-content">
                <div className="timeline-leg-head">
                  <strong>{formatFriendlyLegTitle(leg)}</strong>
                  <span className="timeline-leg-duration">{duration(leg.duration_sec)}</span>
                </div>

                <p className="timeline-leg-meta">
                  {distance(leg.distance_meters)}
                  {leg.waiting_time_sec > 0 && ` · ~${duration(leg.waiting_time_sec)} wait`}
                  {leg.estimated_fare_inr > 0 && ` · ₹${Math.round(leg.estimated_fare_inr)} approx.`}
                </p>

                <p className="timeline-leg-stops">
                  {leg.mode === 'walk'
                    ? `To ${leg.to_stop_name}`
                    : `${leg.from_stop_name} to ${leg.to_stop_name}`}
                </p>

                {showIntermediate && (
                  <details className="timeline-intermediate">
                    <summary>
                      {leg.intermediate_stops.length}{' '}
                      {leg.intermediate_stops.length === 1 ? 'stop' : 'stops'} along the way
                      <ChevronDown size={13} aria-hidden="true" />
                    </summary>
                    <p>{leg.intermediate_stops.join(' · ')}</p>
                  </details>
                )}

                {leg.geometry_source &&
                  (leg.geometry_source.startsWith('https://www.openstreetmap.org/relation/') ? (
                    <a
                      className="timeline-source-link"
                      href={leg.geometry_source}
                      target="_blank"
                      rel="noreferrer"
                    >
                      Route path via OpenStreetMap
                    </a>
                  ) : (
                    <span className="timeline-source-note">
                      Route path via {leg.geometry_source}
                    </span>
                  ))}

                {(unmapped || partial) && (
                  <p className="timeline-approx-note">
                    <Info size={12} aria-hidden="true" />
                    {partial
                      ? 'Part of this path is estimated on the map.'
                      : 'Shown as an approximate line on the map.'}
                  </p>
                )}

                {!isLast && leg.to_stop_name && (
                  <div className="timeline-transfer-stop">
                    <span className="timeline-node stop" aria-hidden="true" />
                    <span>{leg.to_stop_name}</span>
                  </div>
                )}
              </div>
            </li>
          );
        })}
      </ol>

      <div className="timeline-endpoint end">
        <span className="timeline-node dest" aria-hidden="true" />
        <div className="timeline-endpoint-text">
          <span className="timeline-kicker">Arrive</span>
          <strong>{endName}</strong>
        </div>
      </div>

      {journey.assumptions.length > 0 && (
        <details className="timeline-assumptions">
          <summary>
            About these estimates
            <ChevronDown size={13} aria-hidden="true" />
          </summary>
          <ul>
            {journey.assumptions.map((a) => (
              <li key={a}>{a}</li>
            ))}
          </ul>
        </details>
      )}
    </div>
  );
}
