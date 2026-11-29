# Card backgrounds

Background images for the server cards. Each motif is one image here plus one entry in
`manifest.json`; no code change is needed.

- `key`: lowercase letters, digits and dashes. Eggs and servers store this key.
- `label`: name shown in the panel.
- `file`: the image in this folder (WebP, JPEG or PNG). Use 960 x 480 pixels and keep it
  small (WebP quality around 80 is plenty, the card puts a dark overlay on top).
- `eggs` (optional): exact egg names that get this motif by default. It only fills in
  eggs that have no motif chosen yet, an admin's choice is never overwritten.
- `default`: the neutral motif used when nothing else applies. It must exist.

The bundled motifs are drawn by `scripts/generate-card-backgrounds.py`.
After adding a motif, restart the panel backend so it reads the manifest again.
