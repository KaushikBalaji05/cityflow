import { BusFront, CarFront, Footprints, TrainFront } from 'lucide-react';
import type { Feature, LineString } from 'geojson';
import type { Journey, RouteLeg } from '@/types/journey';

export const modes = {
  walk: { label: 'Walk', icon: Footprints, color: '#536069' },
  bus: { label: 'BMTC', icon: BusFront, color: '#1859aa' },
  metro: { label: 'Metro', icon: TrainFront, color: '#80419b' },
  drive: { label: 'Cab / auto', icon: CarFront, color: '#a95c0b' },
};

export function legColor(leg: RouteLeg) {
  return leg.mode === 'metro' && /green/i.test(leg.route_name) ? '#207443' : modes[leg.mode].color;
}

export function distance(meters: number) {
  return meters < 1000 ? Math.round(meters) + ' m' : (meters / 1000).toFixed(1) + ' km';
}

export function duration(seconds: number) {
  const minutes = Math.round(seconds / 60);
  return minutes >= 60 ? Math.floor(minutes / 60) + ' h ' + minutes % 60 + ' min' : minutes + ' min';
}

export function routeFeatures(journeys: Journey[], selected: Journey | null): Feature<LineString>[] {
  const features: Feature<LineString>[] = [];
  for (const journey of journeys) {
    for (const leg of journey.legs) {
      const parts = leg.geometry_status === 'available' ? [leg.polyline]
        : leg.geometry_status === 'partial' ? leg.geometry_parts ?? [] : [];
      for (const coordinates of parts) {
        if (coordinates.length < 2) continue;
        features.push({
          type: 'Feature', geometry: { type: 'LineString', coordinates },
          properties: { journey: journey.journey_id, index: leg.leg_index, active: journey === selected,
            walk: leg.mode === 'walk', color: legColor(leg) },
        });
      }
    }
  }
  return features;
}
