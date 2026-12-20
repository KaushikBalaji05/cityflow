'use client';

import { useMemo, useState } from 'react';
import type { Journey } from '@/types/journey';
import { computeJourneyBadges } from '@/lib/journey-display';
import JourneyCard from './JourneyCard';

export default function JourneyOptions({
  journeys,
  selected,
  onSelect,
}: {
  journeys: Journey[];
  selected: number;
  onSelect: (index: number) => void;
}) {
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const badgeMap = useMemo(() => computeJourneyBadges(journeys), [journeys]);

  return (
    <section className="options" aria-label="Journey options">
      <div className="section-title">
        <h2>Routes for you</h2>
        <span>
          {journeys.length} {journeys.length === 1 ? 'option' : 'options'}
        </span>
      </div>
      <div className="options-list">
        {journeys.map((journey, i) => (
          <JourneyCard
            key={journey.journey_id}
            journey={journey}
            index={i}
            selected={i === selected}
            expanded={expandedId === journey.journey_id}
            badges={badgeMap[journey.journey_id] || []}
            onSelect={() => onSelect(i)}
            onToggleExpand={() =>
              setExpandedId((prev) => (prev === journey.journey_id ? null : journey.journey_id))
            }
          />
        ))}
      </div>
    </section>
  );
}
