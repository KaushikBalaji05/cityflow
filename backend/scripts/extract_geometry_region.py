"""Clip routable ways to Bengaluru and retain their referenced nodes. Requires osmium."""
import argparse
from pathlib import Path

import osmium


def extract(source: Path, output: Path):
    ways = osmium.index.IdSet()
    bounds = osmium.osm.Box(77.35, 12.70, 77.90, 13.27)
    with osmium.BackReferenceWriter(str(output), ref_src=str(source), remove_tags=False) as writer:
        for way in osmium.FileProcessor(str(source)).with_locations("sparse_mem_array").with_filter(
                osmium.filter.EntityFilter(osmium.osm.WAY)).with_filter(osmium.filter.KeyFilter("highway", "railway", "route")):
            if any(node.location.valid() and bounds.contains(node.location) for node in way.nodes):
                writer.add_way(way)
                ways.set(way.id)
        for relation in osmium.FileProcessor(str(source), osmium.osm.RELATION):
            members = [m.ref for m in relation.members if m.type == "w"]
            if relation.tags.get("type") == "restriction" and members and all(w in ways for w in members):
                writer.add_relation(relation)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    extract(args.source, args.output)
