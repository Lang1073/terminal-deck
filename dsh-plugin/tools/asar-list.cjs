const fs = require('fs');
const path = require('path');
const base = 'D:\\111deepseek\\resources\\app.asar\\dsh\\node_modules\\@deepseek-ai';
function walk(d, depth, prefix) {
  if (depth < 0) return;
  let items;
  try { items = fs.readdirSync(d, {withFileTypes:true}); } catch(e) { console.log(prefix + '[err] ' + e.message); return; }
  for (const it of items) {
    if (it.name === 'node_modules' || it.name === '.git') continue;
    const p = path.join(d, it.name);
    console.log(prefix + it.name + (it.isDirectory() ? '/' : ''));
    if (it.isDirectory() && depth > 0) walk(p, depth-1, prefix + '  ');
  }
}
for (const pkg of process.argv.slice(2)) {
  console.log('=== ' + pkg + ' ===');
  walk(path.join(base, pkg), 3, '');
}
