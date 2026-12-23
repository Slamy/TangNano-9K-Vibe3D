# PS1Slug showcase assets

Converted from the user’s PS1Slug project. Original artwork remains the property of its author.
Body: 44/32/24/20/16/12 triangle LODs, original skin weights and corner UVs; static diffuse lighting baked into the 64×64 texture. Eye: original palette index zero made transparent, scaled to 64×64. Stalk and pupil: original PLY meshes; runtime reduces radial segments for medium LODs. For LODs 20 and below, stalks use two-triangle ribbons and each pupil uses a six-sided, four-triangle raised ridge. All stalks and pupils use solid materials; stalk lighting is calculated on the host and pupils are opaque black. Palette: legacy grayscale/pupil-mask data is retained in the converted asset; the runtime uses this texture slot only for its generated grass region. No game code, audio or disc image included.

Rebuild: `make slug-assets PS1SLUG_SOURCE=/path/to/PS1Slug`

Source SHA-256:

- `meshes/ps1slug_onlyModel.dae`: `98d3aaef9110814ec9b83b87f0ef2ae11895ad4f6e19ef8898bd4eb04f23d188`
- `meshes/slugUpTentacle.ply`: `f83702629f5f8d26e70c9b34b65e03e50c0f9ec9db2ca795f2fff24654b6ca83`
- `meshes/slugPupil.ply`: `845a8252716285a81dbbfe37d47501ecf50989d5a5dbeeada402d29a9b76f8cc`
- `textures/texture_leopardslug_8bpp.png`: `bcee864e714093260b1b52de1e2063bb03fd37686df8d0d5b5fe757232ab782a`
- `textures/billboard_eye_4bpp.png`: `27273bab2ec6b28238db723b78d5d7087868ded2bdb105e01ca96646214a34be`
