-- =====================================================================
-- CityFlow Database Migration 008: Remove Obsolete Legacy Transfer Edges
-- Removes ONLY the exact 10 superseded transfer_edges rows originally
-- seeded by migration 002_seed_bengaluru_data.sql (lines 84-93), which
-- used the legacy `transfer_<hub>_m2b|b2m` ID format with outdated
-- distances and is_same_station flags.
--
-- Canonical replacements (`trans_<from_stop>_<to_stop>`) are maintained
-- by migrations 005-007. Unrelated/custom transfer records are untouched.
-- No broad prefix/pattern deletion is used. Safe to re-run (idempotent).
-- No explicit BEGIN/COMMIT is embedded so this script matches 001-007.
-- =====================================================================

DELETE FROM transfer_edges
WHERE id IN (
    'transfer_majestic_m2b',
    'transfer_majestic_b2m',
    'transfer_indiranagar_m2b',
    'transfer_indiranagar_b2m',
    'transfer_kr_puram_m2b',
    'transfer_kr_puram_b2m',
    'transfer_banashankari_m2b',
    'transfer_banashankari_b2m',
    'transfer_whitefield_m2b',
    'transfer_whitefield_b2m'
);
