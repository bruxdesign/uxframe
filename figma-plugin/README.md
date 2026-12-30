# UXFrame Export for Figma

Saves layers from Figma as a file that UXFrame opens in Blender. It only reads your design: it changes nothing and has no internet access.

## Install (once)
1. Unzip this folder and keep it somewhere permanent.
2. Open the Figma desktop app and any design file.
3. In the menu, choose Plugins, Development, Import plugin from manifest, and pick `manifest.json` in this folder.

## Use
1. Select the frames you want, or nothing to export the whole page.
2. Run Plugins, Development, UXFrame Export, and press Export for UXFrame.
3. In Blender, open UXFrame's sidebar and choose Import from Figma, then pick the saved `.json` file.

## Fonts
Figma doesn't give fonts to plugins. UXFrame looks for them on your computer. You can also put the font files (`.ttf` or `.otf`) in the same folder as the `.json` file.
