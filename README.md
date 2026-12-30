# UXFrame

**Design interfaces inside Blender.** Draw screens on a flat canvas with frames, auto layout and components, publish them as a real website, then tilt the same design into 3D and render it.

![Three app screens on the UXFrame canvas inside Blender, with the layer list and design settings on the right](docs/images/canvas.png)

UXFrame is a free, open-source add-on for Blender 4.5 and newer. Every layer is an ordinary Blender object, so lights, cameras, materials, keyframes and geometry nodes all still work on your designs.

> **Early release.** Expect rough edges, and keep backups of work that matters. [What to know first](#what-to-know-first) lists the current limits.

## Install

1. Download `uxframe.zip` from the [latest release](../../releases/latest). Leave it zipped.
2. In Blender, open **Edit > Preferences > Get Extensions**.
3. Click the arrow at the top right and choose **Install from Disk…**
4. Pick `uxframe.zip`.

On a Mac, Safari may unzip the download by itself. If you end up with a folder, right-click it, choose **Compress**, and install that zip.

## Start designing

1. In the 3D view, press **N** to open the sidebar and click the **UXFrame** tab.
2. Choose how to begin:
   - **Start designing** opens an empty canvas.
   - **Choose a ready-made screen** starts from a template.
   - **Open the sample app** shows a finished design to explore.

UXFrame works in its own workspace and scene, so your existing scenes are left alone.

## What it does

### Lay out screens

Frames, auto layout with padding and wrapping, fixed, hug and fill sizes, layout guides, scrolling frames, and reusable color styles. Layers snap to each other, to equal gaps, and to guides as you move them.

![A card being dragged, with pink lines showing that it lines up with its neighbors at equal gaps](docs/images/snapping.png)

### Reuse components

Turn layers into a component, place copies, and change text, icons or variants on each copy. Libraries share components and colors between files.

![A button component with settings for style, size, icon and label](docs/images/components.png)

### Start from a template

There are 16 ready-made screens for phone, tablet, desktop, social posts and watch.

![An overview of the ready-made screens, in one plant shop theme](docs/images/templates.jpg)

### Publish a website

Preview in your browser while you design, then export plain HTML, CSS and JavaScript. Auto layout becomes flexbox, and color styles become CSS variables. You can add phone, tablet and laptop versions of a page, hover and pressed states, links and scroll behavior. Built-in checks point out problems such as hard-to-read text.

![A landing page on the canvas next to the CSS that UXFrame wrote for it](docs/images/web.png)

### Animate

Add ready-made movements or set your own keyframes for position, size, color, text and more. Shapes can morph into each other. Export a video, or let the movement play on the exported website.

![Three cards rising into place one after another, with their keyframes in the timeline below](docs/images/motion.png)

### Use shaders as fills

Eight ready-made shaders work on any layer, text included. You can also build your own in Blender's shader editor.

![Tiles and a headline filled with chrome, foil, water, halftone and other shaders](docs/images/shaders.jpg)

### Go 3D

Give layers depth, rounded edges and lighting, and set up a camera and lights in one click. Render with EEVEE or Cycles.

| A staged app screen | Shapes with depth |
|---|---|
| ![A phone screen design standing in 3D with soft shadows](docs/images/3d.jpg) | ![A heart, a star and a curved line with real thickness](docs/images/3d-shapes.jpg) |

### Repeat, scatter and bend

Repeat layers in rows, grids and circles or along a path, scatter them, or make them wobble. These effects run on geometry nodes, and you can add your own node groups.

![Six examples: repeat, grid, circle, along a path, scatter and wobble](docs/images/procedural.jpg)

### Draw vectors

A pen tool, point editing, shape combining, gradients you adjust on the canvas, variable line widths, and SVG import, paste and export.

## Bring designs in from Figma

The `figma-plugin` folder holds a small plugin that saves your Figma layers to a file. It only reads the design and doesn't use the internet.

1. In the Figma desktop app, open **Plugins > Development > Import plugin from manifest** and pick `figma-plugin/manifest.json`.
2. Select some frames and run **UXFrame Export**.
3. In Blender, choose **Import from Figma** and open the saved file.

Frames, auto layout, components, color styles, text and pictures arrive as editable layers. A report lists anything that had to be replaced by something similar.

## Ask AI (optional)

![The Ask AI panel with a prompt to make a dark version of the selected screen](docs/images/ask-ai.png)

Describe a screen or a change, and the AI builds it from normal, editable layers that you can undo in one step. You connect your own service:

- **With an API key:** Claude, OpenAI, Gemini, OpenRouter, or another compatible address. API use is billed by the service, usually separately from a chat subscription.
- **On your own computer:** Ollama, which is free and needs no key.

Nothing is sent until you press the button. A request includes your prompt, recent prompts, the layers it's about, your color styles, and the names of your components and artboards, plus any picture you attach. If nothing is selected, one existing screen is sent as a style example. Your key is stored unencrypted in a settings file on your computer and never in a `.blend` file.

Online services need **Allow Online Access** turned on in **Edit > Preferences > System**.

## Shortcuts

These work on the canvas with the UXFrame tool active. On a Mac, duplicate and paste also work with Cmd.

| Action | Keys |
|---|---|
| Select, frame, rectangle, ellipse | `V` `F` `R` `O` |
| Text, pen, line, scale | `T` `P` `L` `K` |
| Pan | Middle-drag, or two fingers on a trackpad |
| Tilt into 3D | `Alt` + middle-drag |
| Switch between flat and 3D | `Tab` |
| Zoom to everything, zoom to selection | `Shift 1` `Shift 2` |
| Duplicate, paste | `Ctrl D` `Ctrl V` |
| Frame selection, ungroup | `Ctrl G` `Ctrl Shift G` |
| Add auto layout | `Shift A` |
| Create component, open component picker | `Ctrl Alt K` `Shift I` |
| Align left, center, right | `Alt A` `Alt H` `Alt D` |
| Align top, middle, bottom | `Alt W` `Alt V` `Alt S` |
| Space out across, space out down, tidy up | `Alt Shift H` `Alt Shift V` `Alt Shift T` |
| Unite, subtract, intersect, exclude | `Alt Shift U` `Alt Shift S` `Alt Shift I` `Alt Shift E` |
| Bring to front, send to back | `]` `[` |
| Show rulers, show layout guides | `Shift R` `Shift G` |
| Add a keyframe | `I` |
| Nudge by 1, nudge by 10 | Arrow keys, `Shift` + arrow keys |

## What to know first

- Tested on Linux: by hand in Blender 5.2, and with automated checks on 4.5 and 5.3. Reports from Windows and Mac are very welcome.
- Exported websites have been compared with the canvas in Chrome, but not yet in Safari or Firefox.
- The Figma plugin and Ask AI are new and have had little real-world use.
- Color styles cover solid colors only. There are no text styles or light and dark modes yet.
- Several people can't edit one file at the same time.

## Report a problem

[Open an issue](../../issues) with your Blender version, your operating system, what you did and what happened. A screenshot or a small `.blend` file helps a lot.

## Build from source

```sh
git clone <this repository's address>
cd <the cloned folder>
blender --command extension build --source-dir uxframe --output-dir .
```

This makes `uxframe-<version>.zip`, which installs the same way as the release.

| Folder | What's in it |
|---|---|
| `uxframe/` | The Blender add-on |
| `figma-plugin/` | The export plugin for Figma |
| `docs/images/` | Pictures for this page |

## License

UXFrame is licensed under the [GNU GPL, version 3 or later](LICENSE). The bundled Inter font uses the [SIL Open Font License 1.1](uxframe/fonts/OFL.txt).

UXFrame is an independent project. It isn't affiliated with or endorsed by the Blender Foundation or Figma.
