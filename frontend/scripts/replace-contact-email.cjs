const fs = require('node:fs');
const path = require('node:path');

const contactEmail = process.env.CONTACT_EMAIL || 'contact@safecite.example';
const distDir = path.resolve(__dirname, '..', 'dist');

function walk(dir) {
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) walk(full);
    else if (entry.isFile() && entry.name.endsWith('.html')) {
      const source = fs.readFileSync(full, 'utf8');
      if (source.includes('__CONTACT_EMAIL__')) {
        fs.writeFileSync(full, source.replace(/__CONTACT_EMAIL__/g, contactEmail));
      }
    }
  }
}

walk(distDir);
