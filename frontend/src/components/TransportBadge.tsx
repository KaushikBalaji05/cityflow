'use client';

import type { RouteLeg, TransportMode } from '@/types/journey';
import { formatShortLegLabel, legColor, modes } from '@/lib/journey-display';

export function TransportBadge({
  mode,
  label,
  color,
  compact = false,
}: {
  mode: TransportMode;
  label?: string;
  color?: string;
  compact?: boolean;
}) {
  const cfg = modes[mode];
  const Icon = cfg.icon;
  const stroke = color || cfg.color;

  return (
    <span
      className={`transport-badge${compact ? ' compact' : ''}`}
      style={{
        color: stroke,
        backgroundColor: mode === 'metro' && stroke === '#15803d' ? '#eaf6ee' : cfg.bg,
        borderColor: `${stroke}26`,
      }}
    >
      <Icon size={compact ? 13 : 14} strokeWidth={2.2} aria-hidden="true" />
      <span>{label || cfg.shortLabel}</span>
    </span>
  );
}

export function LegBadge({ leg }: { leg: RouteLeg }) {
  return (
    <TransportBadge
      mode={leg.mode}
      label={formatShortLegLabel(leg)}
      color={legColor(leg)}
      compact
    />
  );
}
