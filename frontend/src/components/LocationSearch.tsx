'use client';

import { Building2, Bus, Clock, Compass, Loader2, MapPin, TrainFront, X } from 'lucide-react';
import { Fragment, useEffect, useId, useRef, useState } from 'react';
import {
  autocomplete,
  classifyPlace,
  clearRecentLocations,
  GeocodedPlace,
  getCachedAutocomplete,
  getRecentLocations,
  PlaceKind,
  POPULAR_BENGALURU_LOCATIONS,
  QuickLocation,
  saveRecentLocation,
} from '@/lib/geocoding';
import { Location } from '@/types/journey';

const DEBOUNCE_MS = 200;

function PlaceIcon({ kind }: { kind: PlaceKind }) {
  switch (kind) {
    case 'metro':
      return <TrainFront size={16} aria-hidden="true" />;
    case 'bus':
      return <Bus size={16} aria-hidden="true" />;
    case 'neighbourhood':
      return <MapPin size={16} aria-hidden="true" />;
    default:
      return <Building2 size={16} aria-hidden="true" />;
  }
}

function HighlightText({ text, query }: { text: string; query: string }) {
  const tokens = query
    .trim()
    .split(/\s+/)
    .filter((t) => t.length >= 2)
    .map((t) => t.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'));
  if (!tokens.length || !text) return <>{text}</>;
  const regex = new RegExp(`(${tokens.join('|')})`, 'gi');
  const parts = text.split(regex);
  return (
    <>
      {parts.map((part, idx) =>
        idx % 2 === 1 ? (
          <mark key={idx} className="search-highlight">
            {part}
          </mark>
        ) : (
          <Fragment key={idx}>{part}</Fragment>
        )
      )}
    </>
  );
}

function formatSubAddress(name: string, address: string): string {
  if (!address) return '';
  const prefix = `${name}, `;
  return address.startsWith(prefix) ? address.slice(prefix.length) : address;
}

export default function LocationSearch({
  label,
  value,
  selected,
  onChange,
  onSelect,
}: {
  label: string;
  value: string;
  selected: Location | null;
  onChange: (text: string) => void;
  onSelect: (place: Location) => void;
}) {
  const id = useId();
  const [open, setOpen] = useState(false);
  const [results, setResults] = useState<GeocodedPlace[]>([]);
  const [recent, setRecent] = useState<QuickLocation[]>([]);
  const [active, setActive] = useState(-1);
  const [status, setStatus] = useState('');
  const [searching, setSearching] = useState(false);
  const [degraded, setDegraded] = useState(false);
  const requestSeqRef = useRef(0);

  useEffect(() => {
    if (open && !selected) {
      setRecent(getRecentLocations());
    }
  }, [open, selected]);

  useEffect(() => {
    setActive(-1);
    setDegraded(false);

    if (!open || selected) {
      setSearching(false);
      setStatus('');
      return;
    }

    const trimmed = value.trim();
    if (trimmed.length === 0) {
      setResults([]);
      setSearching(false);
      setStatus('');
      return;
    }

    if (trimmed.length < 3) {
      setResults([]);
      setSearching(false);
      setStatus('Enter at least three characters');
      return;
    }

    const seq = ++requestSeqRef.current;
    const cached = getCachedAutocomplete(value);
    if (cached) {
      setResults(cached.results);
      setDegraded(Boolean(cached.meta?.degraded));
      setSearching(false);
      setStatus(cached.results.length ? '' : 'No locations found in the Bengaluru search region');
      return;
    }

    const controller = new AbortController();
    setSearching(true);
    setStatus('Searching…');

    const timer = setTimeout(async () => {
      try {
        const data = await autocomplete(value, controller.signal);
        if (controller.signal.aborted || seq !== requestSeqRef.current) return;
        setResults(data.results);
        setDegraded(Boolean(data.meta?.degraded));
        setSearching(false);
        setStatus(data.results.length ? '' : 'No locations found in the Bengaluru search region');
      } catch {
        if (controller.signal.aborted || seq !== requestSeqRef.current) return;
        setSearching(false);
        setResults([]);
        setStatus('Location search unavailable. Please try again.');
      }
    }, DEBOUNCE_MS);

    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [value, open, selected]);

  const showQuickPick = open && !selected && value.trim().length === 0;
  const quickItems: QuickLocation[] = showQuickPick
    ? [...recent, ...POPULAR_BENGALURU_LOCATIONS.filter((p) => !recent.some((r) => r.name === p.name))]
    : [];

  const navCount = showQuickPick ? quickItems.length : results.length;

  const choose = (p: GeocodedPlace) => {
    const info = classifyPlace(p);
    const loc: Location = {
      lat: p.lat,
      lon: p.lon,
      name: p.name,
      attribution: p.attribution,
      provider: p.provider,
    };
    setRecent(saveRecentLocation(loc, info.kind, formatSubAddress(p.name, p.display_address)));
    onSelect(loc);
    setOpen(false);
  };

  const chooseQuick = (q: QuickLocation) => {
    const loc: Location = {
      lat: q.lat,
      lon: q.lon,
      name: q.name,
      attribution: q.attribution,
      provider: q.provider,
    };
    setRecent(saveRecentLocation(loc, q.kind, q.subtitle));
    onSelect(loc);
    setOpen(false);
  };

  return (
    <div
      className="location-search"
      onBlur={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget)) setOpen(false);
      }}
    >
      <div className="search-line">
        <input
          id={id}
          aria-label={label}
          role="combobox"
          aria-autocomplete="list"
          aria-expanded={open && !selected}
          aria-controls={`${id}-list`}
          aria-activedescendant={open && active >= 0 ? `${id}-${active}` : undefined}
          autoComplete="off"
          value={value}
          placeholder="Search any Bengaluru location…"
          className="location-input"
          onFocus={() => setOpen(true)}
          onChange={(e) => {
            onChange(e.target.value);
            setOpen(true);
          }}
          onKeyDown={(e) => {
            if (e.key === 'Escape') {
              setOpen(false);
              setActive(-1);
            }
            if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
              e.preventDefault();
              setOpen(true);
              setActive((i) =>
                navCount
                  ? i < 0
                    ? e.key === 'ArrowDown'
                      ? 0
                      : navCount - 1
                    : (i + (e.key === 'ArrowDown' ? 1 : -1) + navCount) % navCount
                  : -1
              );
            }
            if (e.key === 'Enter' && open && active >= 0) {
              if (showQuickPick && quickItems[active]) {
                e.preventDefault();
                chooseQuick(quickItems[active]);
              } else if (results[active]) {
                e.preventDefault();
                choose(results[active]);
              }
            }
          }}
        />
        {searching && <Loader2 size={14} className="search-spinner" aria-hidden="true" />}
        {value && (
          <button
            type="button"
            aria-label={`Clear ${label}`}
            onClick={() => {
              onChange('');
              setOpen(false);
              document.getElementById(id)?.focus();
            }}
          >
            <X size={13} />
          </button>
        )}
      </div>

      {selected?.attribution && (
        <div className="credits">
          <span>{selected.attribution}</span>{' '}
          {selected.provider === 'geoapify' && (
            <a href="https://www.geoapify.com/">Powered by Geoapify</a>
          )}{' '}
          <a href="https://www.openstreetmap.org/copyright">OpenStreetMap · ODbL</a>
        </div>
      )}

      {open && !selected && (
        <div className="suggestions" data-loading={searching ? 'true' : 'false'}>
          {status && (
            <div role="status" aria-live="polite" className="search-status">
              {status}
            </div>
          )}

          {showQuickPick ? (
            <ul id={`${id}-list`} role="listbox" aria-label={`${label} suggestions`}>
              {recent.length > 0 && (
                <li className="suggestion-section-header" role="presentation">
                  <span>
                    <Clock size={12} aria-hidden="true" /> Recent searches
                  </span>
                  <button
                    type="button"
                    className="clear-recent"
                    onMouseDown={(e) => e.preventDefault()}
                    onClick={() => {
                      clearRecentLocations();
                      setRecent([]);
                    }}
                  >
                    Clear
                  </button>
                </li>
              )}
              {recent.map((item, i) => (
                <li
                  id={`${id}-${i}`}
                  role="option"
                  aria-selected={i === active}
                  key={item.id}
                  onMouseDown={(e) => e.preventDefault()}
                  onClick={() => chooseQuick(item)}
                  className={i === active ? 'highlight' : ''}
                >
                  <span className={`suggestion-icon ${item.kind}`}>
                    <PlaceIcon kind={item.kind} />
                  </span>
                  <div className="suggestion-body">
                    <div className="suggestion-title-row">
                      <strong>{item.name}</strong>
                      <span className={`suggestion-badge ${item.kind}`}>Recent</span>
                    </div>
                    <p>{item.subtitle}</p>
                  </div>
                </li>
              ))}

              <li className="suggestion-section-header" role="presentation">
                <span>
                  <Compass size={12} aria-hidden="true" /> Popular in Bengaluru
                </span>
              </li>
              {quickItems.slice(recent.length).map((item, idx) => {
                const i = recent.length + idx;
                return (
                  <li
                    id={`${id}-${i}`}
                    role="option"
                    aria-selected={i === active}
                    key={item.id}
                    onMouseDown={(e) => e.preventDefault()}
                    onClick={() => chooseQuick(item)}
                    className={i === active ? 'highlight' : ''}
                  >
                    <span className={`suggestion-icon ${item.kind}`}>
                      <PlaceIcon kind={item.kind} />
                    </span>
                    <div className="suggestion-body">
                      <div className="suggestion-title-row">
                        <strong>{item.name}</strong>
                        <span className={`suggestion-badge ${item.kind}`}>
                          {item.kind === 'metro'
                            ? 'Metro'
                            : item.kind === 'bus'
                              ? 'Bus Stop'
                              : 'Area'}
                        </span>
                      </div>
                      <p>{item.subtitle}</p>
                    </div>
                  </li>
                );
              })}
            </ul>
          ) : (
            <ul id={`${id}-list`} role="listbox" aria-label={`${label} suggestions`} aria-busy={searching}>
              {results.map((p, i) => {
                const info = classifyPlace(p);
                const subAddress = formatSubAddress(p.name, p.display_address);
                return (
                  <li
                    id={`${id}-${i}`}
                    role="option"
                    aria-selected={i === active}
                    key={p.place_id}
                    onMouseDown={(e) => e.preventDefault()}
                    onClick={() => choose(p)}
                    className={i === active ? 'highlight' : ''}
                  >
                    <span className={`suggestion-icon ${info.kind}`}>
                      <PlaceIcon kind={info.kind} />
                    </span>
                    <div className="suggestion-body">
                      <div className="suggestion-title-row">
                        <strong>
                          <HighlightText text={p.name} query={value} />
                        </strong>
                        <span className={`suggestion-badge ${info.kind}`}>{info.label}</span>
                      </div>
                      {subAddress && (
                        <p>
                          <HighlightText text={subAddress} query={value} />
                        </p>
                      )}
                    </div>
                  </li>
                );
              })}
            </ul>
          )}

          {degraded && (
            <p className="search-status">
              One search provider is unavailable; results may be incomplete.
            </p>
          )}
          {results.length > 0 && (
            <div className="credits search-credits">
              {results.some((p) => p.provider === 'geoapify') && (
                <>
                  <a href="https://www.geoapify.com/">Powered by Geoapify</a> ·{' '}
                </>
              )}
              <a href="https://www.openstreetmap.org/copyright">
                © OpenStreetMap contributors · ODbL
              </a>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
