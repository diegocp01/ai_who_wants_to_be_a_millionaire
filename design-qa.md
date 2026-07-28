# Design QA

## Evidence

- Source visual truth: `/var/folders/sf/w9v1q5ln22d3wmmmn40rp8940000gn/T/TemporaryItems/NSIRD_screencaptureui_tDkve3/Screenshot 2026-07-28 at 12.11.08 PM.png`
- Browser-rendered implementation: `/Users/diegocabezas2/Documents/code_projects/who_wants_to_be_a_millionaire/output/studio-selected-final-v3.png`
- Prize-state implementation: `/Users/diegocabezas2/Documents/code_projects/who_wants_to_be_a_millionaire/output/studio-selected-v4-prizes.png`
- Normalized side-by-side comparison: `/Users/diegocabezas2/Documents/code_projects/who_wants_to_be_a_millionaire/output/design-comparison-final.png`
- Viewport: 1440 × 1024 CSS pixels
- Source pixels: 2730 × 1778, center-cropped and downsampled to 1440 × 1024 for comparison
- Implementation pixels: 1440 × 1024 at device scale factor 1
- Compared state: round 01, $500 question, idle/ready, narrator enabled, no contestant answers submitted

## Full-view comparison evidence

The implementation preserves the selected three-quarter composition: Claude and Codex occupy the left side of the stage, the presenter sits on the right, the emblem is behind the presenter, and the curved question/answer interface anchors the lower third. The required post-selection changes are intentionally visible: the room is brighter, the floor material and rings are more readable, the presenter is a high-detail photographic cutout, the top readout includes the current cash value, and the UI uses rounded capsules instead of square HUD blocks.

No focused crop was required for the presenter because the full-size comparison clearly shows facial, hand, suit, chair, and silhouette quality. The prize-state screenshot was inspected separately at the same viewport because the source image depicts round 01 before any bags exist.

## Required fidelity surfaces

- Fonts and typography: passed. Editorial serif display type and compact monospaced utility type reproduce the source hierarchy. Model names, round value, question, answers, labels, and subtitles remain readable without clipping.
- Spacing and layout rhythm: passed. The left contestants/right presenter/lower-third game layout is stable at 1440 × 1024. The round stage stays inside the viewport, with no meaningful horizontal overflow.
- Colors and visual tokens: passed. Black, lifted midnight navy, champagne gold, Claude orange, and Codex blue/mint are consistent. The brighter treatment still retains adequate contrast.
- Image quality and asset fidelity: passed. The presenter and cash bags are real generated raster assets with clean alpha edges. The supplied logo asset and Three.js mascots remain sharp. No placeholder, emoji, or CSS-drawn replacement is used for visible characters or prize props.
- Copy and content: passed. The selected default models, low reasoning effort, question truncation, full-question affordance, four answers, narration state, live subtitles, scores, winnings, and question value are represented.

## Comparison history

### Iteration 1

- Earlier P1: the legacy geometric presenter did not match the selected high-detail host.
  - Fix: replaced the visible host with a purpose-generated photographic seated presenter cutout while retaining the real-time Three.js studio.
  - Post-fix evidence: `studio-selected-final-v3.png` shows detailed face, hands, tailored suit, leather chair, and natural presenting gesture.
- Earlier P2: contestant models projected too far toward center and did not sit beneath their headers.
  - Fix: moved both Three.js contestants left and retargeted their key lights.
  - Post-fix evidence: Claude and Codex now align with the left-side scoreboard and reasoning panels.
- Earlier P2: the emblem read blue/white rather than black/gold.
  - Fix: tinted the supplied logo texture with the champagne-gold studio token.
  - Post-fix evidence: the backdrop now matches the selected black/gold identity.
- Earlier P2: floor lighting was too dominant and nightclub-like.
  - Fix: reduced ring emissive intensity while raising ambient studio light and background values.
  - Post-fix evidence: floor geometry remains readable without overpowering the contestants.
- Earlier P2: prize bags were too small to communicate payout size.
  - Fix: enlarged the generated bag asset scale, increased logarithmic payout scaling, and repositioned stacks directly beside each contestant.
  - Post-fix evidence: `studio-selected-v4-prizes.png` clearly shows one bag per win, labeled $500, $2,500, and $1,000, with visibly different sizes and correct totals.

## Browser and interaction verification

- Setup modal loaded with Claude Haiku and GPT-5.3-Codex-Spark selected by default.
- Both subscription sessions reported connected.
- Enter Studio completed and rendered round 01.
- Narrator toggle changed between on and off and restored correctly.
- Full-question modal opened and closed correctly.
- Round, question amount, model labels, reasoning state, and subtitles rendered correctly.
- Prize preview rendered three bags and totals at round 04 without provider calls.
- Browser console warnings/errors checked: none.
- The live Lock In action was not fired during visual QA to respect the user's limit of at most one test inference per model. The streaming race, winner, model defaults, and persistence paths remain covered by the 19 passing Python tests.

## Follow-up polish

- P3: the live WebGL desk/floor geometry is intentionally more graphic than the fully photorealistic source so it can remain animated and responsive.
- P3: the final live result state should be visually rechecked after the user's permitted one-time provider test.

## Final result

final result: passed
