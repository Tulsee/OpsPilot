# 5. React dashboard with a small hand-written chart

**Decision.** Build the React interface directly, without a throwaway prototype, and draw charts as
SVG instead of using a chart library.

**Why.** One frontend to maintain. The chart must show missing data as a gap, mark the incident
window and link to evidence, which took little code and keeps the bundle small.

**Cost.** Zooming and other library features would have to be written.
