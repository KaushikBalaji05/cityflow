# CityFlow planner design system

The desktop planner is a two-column street atlas. Its fixed masthead identifies the city, the left column holds editable journey endpoints and ranked options, and the map keeps its position while the list scrolls. Below 720 px the map moves above a separately scrollable journey sheet. A map expansion control gives either layout more map space. Secondary network tools retain the simulator, corridors, API docs and repository link.

| Element | Treatment |
| --- | --- |
| Colour | Deep evergreen #123e36 masthead and text accent, teal #086653 for actions, charcoal #20312c for body text, muted #52645d for metadata |
| Surfaces | Paper #faf9f5, white inputs and rows, tinted #eaf4ed active option, fine #d5ddd5 dividers |
| Type | System sans with tabular numerals for trip metrics. 30 px planner heading, 22 px journey time, 16–18 px section titles, 14 px controls, 12 px secondary labels |
| Spacing | 4, 8, 12, 16, 20, 24 and 32 px. Layout breaks at 720 px and 1050 px |
| Shape | 1 px dividers, 4–8 px control corners. Map endpoint pins and stop circles reserve round shapes for geographic meaning |
| Actions | Filled teal for computing a journey. Outlined buttons for map actions, plain icon buttons with accessible names for swap, clear and close. Visible keyboard focus ring |
| Search | Connected origin and destination fields. Labels persist above the values. Clear, map-pick, suggestions and provider credits stay within the relevant field |
| Options | Flat ranked rows show duration, estimated fare, walk distance, transfers and leg order. Selection reveals the itinerary, waits, relative timing and missing alignment notes |
| Map | Selected BMTC blue #1859aa, Purple Line #80419b, Green Line #207443, cab/auto amber #a95c0b, dashed walking grey #536069. Alternatives are thinner and subdued. A and B mark endpoints, rings mark interchanges |
| Feedback | Inline progress for search and planning, explicit empty/error messages, incomplete alignment notes per leg. Status changes use live regions |

The existing Lucide dependency provides interface icons. The map legend pairs colour with text, line patterns and transport icons. Focus, selection and map status remain legible without colour.
