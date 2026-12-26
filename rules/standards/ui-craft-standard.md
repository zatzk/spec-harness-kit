# UI Craft & Visual Replication Standard

This normative standard defines objective **Pass / Fail** gates for visual UI design, design-system engineering (`DESIGN.md`), and faithful replication of existing designs or comps in SPEC-HARNESS-KIT.

---

## Gate 1: Incumbent & Comp Fidelity Contract (Zero Silent Redesign)
When replicating an existing page, screenshot, Figma/Stitch frame, or comp, treat it as a **measured spatial & token contract**, never a mood board.
- **Required Sequence:**
  1. **Incumbent Audit First:** Scan existing CSS custom properties (`--*`), Tailwind config, theme files, design tokens, and UI component wrappers before writing styles.
  2. **Region & Measurement Spec:** Decompose the target into named regions (`chrome`, `text`, `control`, `plate/media`) with layout geometry, typography (family, size, weight, tracking, line-height), color tokens, spacing rhythm, radii, borders, and elevation.
  3. **Media Discipline:** Keep painted/photographic/diagram media as dedicated media assets rather than crude inline SVG approximations.
  4. **Render-First Verification:** Inspect rendered output at desktop and mobile viewports via browser/screenshot/computed styles when runtime exists; mark `[UNVERIFIED-STATIC]` explicitly if no runtime is available.
- **Fail:** Silently swapping incumbent fonts/palette/layout for generic defaults, duplicating existing tokens, or claiming visual parity without checking rendered output.

## Gate 2: Surface Mode Calibration & Bottom-Up Perceptual Gates (L0–L4)
Declare the **Surface Mode** before making visual decisions:
- **`Operate`** (apps, dashboards, tables, settings): Restraint, high information density, familiar affordances, zero decorative noise.
- **`Read`** (docs, articles, long-form): 65–75ch body measure, clear typographic rhythm, uninterrupted reading path.
- **`Persuade`** (landing, marketing, onboarding): Clear visual anchor, distinct point of view, strong above-the-fold proposition.

Fix perceptual gates **bottom-up** (upstream failures block everything downstream):
1. **L0 — Cognitive Load:** ≤ 3–5 chunks per decision point; ≤ 5–7 top-level nav items; progressive disclosure for > 4–7 form fields; ≤ 2 font families (+ optional mono).
2. **L1 — First Impression (50ms):** Unmistakable visual anchor and primary CTA visible above the fold.
3. **L2 — Processing Fluency:** Coherent 4px/8px spacing rhythm; consistent radii, borders, elevation, and icon stroke weight.
4. **L3 — Copy-Visual Alignment:** Visual presentation reinforces the product's claim (no experiential self-contradiction).
5. **L4 — Decision Architecture:** High CTA signal-to-noise (`d-prime`), specific action labels, and clear wayfinding.

## Gate 3: AA-Constrained Token Ladder by Construction
- Every `(foreground-token × declared-background)` pair MUST meet **WCAG 2.1 AA** by construction: ≥ 4.5:1 for normal text & placeholders, ≥ 3:1 for large text & UI controls (aim for AAA 7:1 on medical, financial, government, or educational surfaces).
- **12px Minimum Text Floor** for readable UI copy; never rely on opacity-faded mid-grey tokens (e.g., `#6b7380` on white) or low-contrast brand colors on tinted backgrounds (ship dedicated AA text variants, reserving display brand color for non-text surfaces).
- On colored surfaces, tint secondary text from that surface's hue/foreground — never flat grey.
- **Two-Tier CSS Custom Property Overrides:** Reusable components expose component-scoped variables falling back to global theme tokens (`var(--<component>-<prop>, var(--<theme-token>))`) instead of hardcoding arbitrary dimension/color fallbacks.
- **Static Layout Styles & Container Sizing:** Keep static layout styles in stylesheets (never mutate `element.style.display` / `gap` imperatively in render/lifecycle hooks except for runtime-computed coordinates), and avoid un-overridable `width: 100%` on basic reusable components so callers can compose them in flex/grid layouts.

## Gate 4: Hard Craft Floor & AI-Slop Bans
Automatic **Fail** unless explicitly demanded by a pinned brief or incumbent design:
- Nested cards (card inside card) or uniform 3-column icon-tile + heading + paragraph card grids as default page scaffold.
- Gratuitous eyebrow/kicker labels above every heading; decorative `01 / 02 / 03` numbering without real sequence value.
- Generic purple-to-blue gradients, gradient text, decorative glassmorphism/blur, one-sided colored accent bars on rounded boxes, or zero-blur hard offset shadows (`4px 4px 0`) outside an actual neobrutalist system.
- Emoji/Unicode glyphs substituting for an icon library; monospace used as "tech" costume outside code/data/metrics; unstyled browser defaults on custom surfaces (missing `tabular-nums` on aligned numbers, clashing default focus rings/selection).
- Hardcoded hex colors bypassing project tokens/CSS variables or raw third-party primitives bypassing project wrappers (e.g., PrimeNG wrappers in Angular projects).
- Emoji/sparkle icons for AI features, decorative glows, blurred blobs, `transition-all`, hover scale/growth, or looping pulse/shimmer on non-live elements.
- Headings at 800–900 weight, greeting headlines, exclamation marks, hype words (*supercharge*, *seamless*, *unlock*, *magic*), unsourced social proof ("Trusted by 10,000+ teams"), and invented metrics.

## Gate 5: 9-State Resilience, Semantic A11y & Ethical UI Gate
- **9-State Visual Coverage:** Every interactive screen/component accounts visually for `default`, `hover`, `focus-visible`, `active`, `disabled`, `loading/skeleton`, `empty`, `error/recovery`, and `stress/overflow` (long text truncation/wrapping, narrow mobile viewport, dark/light theme, `prefers-reduced-motion`).
- **Semantic A11y Traps:**
  - Attach `role="region"` whenever `aria-label` or `aria-labelledby` is applied to a generic `<div>` container.
  - Bind `aria-describedby` strictly to rendered DOM element IDs (never raw text strings; place error wrapper IDs outside loops so IDs are never duplicated).
  - Use nullish coalescing (`??`) instead of `||` for `alt` and ARIA text attributes so explicit decorative `alt=""` is preserved; omit absent ARIA attributes (`null`/unbound) rather than emitting empty attributes.
  - Guard modal/dialog/dropdown focus restoration on initial mount (`isMounted`/`hasInteracted`) so initially closed overlays never steal focus on page load.
- **Ethical UI Gate (Alignment, Sincerity, Golden Rule):** Refuse deceptive visual asymmetry (e.g., bright primary "Accept All" vs. low-contrast hidden "Reject/Cancel", fake urgency/scarcity badges).

## Gate 6: New-Default Slop & Treatment Discipline
Follow the `/anti-slop` procedure (`skills/anti-slop/SKILL.md`) for reviews and treatments:
- **New-Default Slop Bans:** The "tasteful" generated default is an automatic **Fail** unless part of the incumbent brand or recorded as a waiver: everything in white cards with 1px gray borders and soft shadows; one blue/black accent carrying nothing; an icon in a tinted square on every row; one-sided edge stripes; decorative `01 / 02 / 03` numbering; meaningless status dots; tracked-caps section headers ("Overview", "Quick actions"); accent-colored words in headings; middle-dot meta and arrows glued to every link; a 3-stat row on every screen; Inter-only default font; off-grid spacing or token sprawl; centered text where a list reads faster.
- **Detector Evidence:** Run `npx -y unslop-anything@4 detect --json` and `npx -y @enmera/ai-design-check@0.16 --json` before and after any treatment. Verify every hit in context and report `before → after` counts.
- **Triage & Approved Direction:** Classify the case (`heavy`, `light`, `healthy`) and write the 5-line direction + `Job/Claim/Proof/Keep` brief before editing heavy cases; banned character words (*clean*, *modern*, *sleek*, *minimal*, *premium*) are not allowed.
- **Wiring Preservation:** Run `npx -y unslop-anything@4 record` before edits and `record --check` after; zero silent loss of links, fields, handlers, test IDs, or routes.
- **Self-Check & Waivers:** Cover-the-logo and neighbor tests must pass. Record any kept tell in `DESIGN.md` under `## Waivers` with its reason. A check not run is not a pass.
- **Fail:** Swapping one template for another, skipping detector verification, or claiming a check passed without running it.
