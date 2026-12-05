# Frontend visual design reference

The permanent, authoritative approved reference for the entire graphical application is [`design-references/approved-ui.png`](design-references/approved-ui.png). Inspect the image before designing or changing the frontend and compare the actual application with it during visual acceptance. Preserve its visual identity in future frontend work. The reference is version-controlled design evidence only: do not use it as an application runtime asset, page background, or static substitute for functional UI.

## Observed composition and visual identity

The desktop reference has a deep obsidian canvas and a narrow, icon-led left rail with a luminous green active item. A compact top bar combines the product identity with local engine status and utility controls. Below it, a bold two-line creative introduction sits beside a fine cyan and pearl-green atmospheric wave. The principal production form occupies the left center, with quick/studio tabs, a large topic field and a compact row of configuration controls ending in a bright primary action. A narrower right column contains production activity and recent projects. Large cinematic channel media cards occupy the lower left; a compact horizontal production-stage strip anchors the bottom of the workspace.

Use layered dark surfaces, fine muted borders, restrained mint and cyan reflections, bright pearl-green accents for primary actions and active states, strong white typography, rounded panels and generous but efficient spacing. Recreate atmospheric decoration using lightweight CSS or SVG, not the reference image. Keep real controls accessible and functional; adapt the composition responsively without horizontal overflow. Use actual channel assets and project media, and preserve Timo's identity. Depicted project examples and percentage values in the reference are illustrative, not production data: only show progress and activity provided by the engine.

## Initial tokens

Background `#090B0C`; secondary background `#0D1112`; surface `#141819`; elevated surface `#1B2223`; primary pearl green `#92E5BE`; highlight `#D9FFED`; shadow `#4C9F86`; iridescent accent `#9DDCCF`; primary text `#F2F7F5`; secondary text `#96A5A1`; border `#283735`. Primary gradient: `linear-gradient(135deg, #4C9F86 0%, #92E5BE 40%, #D9FFED 70%, #9DDCCF 100%)`. Refine tokens against the reference while maintaining readable contrast and reduced-motion support.
