'use strict';

// Render every platform size directly from the editable SVG.
const fs = require('node:fs');
const path = require('node:path');
const { Resvg } = require('@resvg/resvg-js');

const svg = fs.readFileSync(path.join(__dirname, 'mark.svg'));
const sizes = [16, 24, 32, 48, 64, 128, 256];
const images = sizes.map(width => new Resvg(svg, {
  fitTo: { mode: 'width', value: width },
  font: { loadSystemFonts: false }
}).render().asPng());

// Windows ICO directory followed by one PNG payload per resolution.
const header = Buffer.alloc(6 + sizes.length * 16);
header.writeUInt16LE(1, 2);
header.writeUInt16LE(sizes.length, 4);
let offset = header.length;
sizes.forEach((size, i) => {
  const pos = 6 + i * 16;
  header[pos] = header[pos + 1] = size === 256 ? 0 : size;
  header.writeUInt16LE(1, pos + 4);
  header.writeUInt16LE(32, pos + 6);
  header.writeUInt32LE(images[i].length, pos + 8);
  header.writeUInt32LE(offset, pos + 12);
  offset += images[i].length;

  if ([16, 48, 128].includes(size)) {
    fs.writeFileSync(path.join(__dirname, '../../browser-extension', 'icon' + size + '.png'), images[i]);
  }
  if (size === 32) fs.writeFileSync(path.join(__dirname, 'tray-icon.png'), images[i]);
});
fs.writeFileSync(path.join(__dirname, 'icon.ico'), Buffer.concat([header, ...images]));
