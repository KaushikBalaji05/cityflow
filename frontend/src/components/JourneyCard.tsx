'use client';

import { ArrowRightLeft, ChevronDown, ChevronRight, Footprints } from 'lucide-react';
import type { Journey } from '@/types/journey';
import {
  distance,
  duration,
  formatChanges,
  JourneyBadge,
} from '@/lib/journey-display';
import { LegBadge } from './TransportBadge';
import RouteTimeline from './RouteTimeline';

export default function JourneyCard({
  journey,
  index,
  selected,
  expanded,
  badges = [],
  onSelect,
  onToggleExpand,
}: {
  journey: Journey;
  index: number;
  selected: boolean;
  expanded: boolean;
  badges?: JourneyBadge[];
  onSelect: () => void;
  onToggleExpand: () => void;
}) {
  const sequenceLegs = journey.legs.filter((l) => l.distance_meters > 0 || journey.legs.length === 1);
  const fare = Math.round(journey.estimated_fare_inr);

  return (
    <article className={`journey-card${selected ? ' active' : ''}`}>
      <button
        type="button"
        className="journey-card-main"
        aria-pressed={selected}
        onClick={onSelect}
        aria-label={`Show option ${index + 1} on map`}
      >
        {badges.length > 0 && (
          <div className="journey-badges">
            {badges.map((b) => (
              <span key={b.kind} className={`journey-badge ${b.kind}`}>
                {b.label}
              </span>
            ))}
          </div>
        )}

        <div className="journey-card-top">
          <div className="journey-duration-wrap">
            <strong className="journey-duration">{duration(journey.total_duration_sec)}</strong>
            <span className="journey-sep" aria-hidden="true">|</span>
            <span className="journey-cost">
              {fare > 0 ? `₹${fare}` : 'Free'} <small>approx. cost</small>
            </span>
          </div>
          <span className={`journey-radio${selected ? ' checked' : ''}`} aria-hidden="true" />
        </div>

        <div className="journey-sequence" aria-label="Transport modes">
          {sequenceLegs.map((leg, idx) => (
            <span className="journey-seq-item" key={leg.leg_index}>
              {idx > 0 && <ChevronRight size={12} className="journey-seq-arrow" aria-hidden="true" />}
              <LegBadge leg={leg} />
            </span>
          ))}
        </div>

        <div className="journey-metrics">
          <span>
            <ArrowRightLeft size={13} aria-hidden="true" />
            {formatChanges(journey.total_transfers)}
          </span>
          <span className="metric-dot" aria-hidden="true">·</span>
          <span>
            <Footprints size={13} aria-hidden="true" />
            {distance(journey.total_walking_distance_meters)} walking
          </span>
        </div>
      </button>

      <div className="journey-card-footer">
        <button
          type="button"
          className="journey-expand-btn"
          aria-expanded={expanded}
          onClick={() => {
            if (!selected) onSelect();
            onToggleExpand();
          }}
        >
          <span>{expanded ? 'Hide route' : 'See your route'}</span>
          <ChevronDown
            size={15}
            className={`expand-chevron${expanded ? ' rotated' : ''}`}
            aria-hidden="true"
          />
        </button>
      </div>

      {expanded && <RouteTimeline journey={journey} />}
    </article>
  );
}
