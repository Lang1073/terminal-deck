const fs = require('fs');
const path = require('path');
const base = 'D:\\111deepseek\\resources\\app.asar\\dsh\\node_modules\\@deepseek-ai';
const [pattern, maxSizeArg, ...pkgArgs] = process.argv.slice(2);
const re = new RegExp(pattern);
const maxSize = Number(maxSizeArg) || 400000;
const dirs = pkgArgs.length ? pkgArgs.map(p => path.join(base, p)) : [base];
let matches = 0;
function walk(d) {
  let items;
  try { items = fs.readdirSync(d, {withFileTypes:true}); } catch(e) { return; }
  for (const it of items) {
    const p = path.join(d, it.name);
    if (it.isDirectory()) {
      if (it.name === 'node_modules' || it.name === '.git' || it.name === 'lib') continue;
      walk(p);
    } else {
      if (!/\.(ts|tsx|js|json|md|yml|yaml)$/.test(it.name)) continue;
      let st; try { st = fs.statSync(p); } catch(e) { continue; }
      if (st.size > maxSize) continue;
      let text; try { text = fs.readFileSync(p, 'utf8'); } catch(e) { continue; }
      const lines = text.split('\n');
      for (let i = 0; i < lines.length; i++) {
        if (re.test(lines[i])) {
          console.log(p.replace(base + '\\', '') + ':' + (i+1) + ': ' + lines[i].trim().slice(0, 220));
          matches++;
          if (matches > 300) { console.log('... truncated'); process.exit(0); }
        }
      }
    }
  }
}
for (const d of dirs) walk(d);
