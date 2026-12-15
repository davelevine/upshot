// The docs stay readable (docs/development.md, Writing docs): no paragraph or list item over 80 words, and every link
// between them works, headings included.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { existsSync, readdirSync, readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = fileURLToPath(new URL('..', import.meta.url)), MAX_WORDS = 80;
const pages = ['README.md', ...readdirSync(join(ROOT, 'docs'), { recursive: true }).filter(f => f.endsWith('.md')).map(f => join('docs', f))];
const prose = f => readFileSync(join(ROOT, f), 'utf8').replace(/^ *```[\s\S]*?^ *```/gm, '').replace(/<[^>]+>/g, '');
// GitHub's heading anchors: lowercase, punctuation dropped, spaces to hyphens.
const anchors = f => [...prose(f).matchAll(/^#+ (.+)$/gm)].map(m => m[1].toLowerCase().replace(/[^\p{L}\p{N} _-]/gu, '').replaceAll(' ', '-'));

test('no paragraph or list item in the docs runs past 80 words', () => {
  const long = [];
  for (const f of pages) {
    // A block ends at a blank line, or where a list item or table row starts.
    for (const block of prose(f).split(/\n\s*\n|\n(?=\s*(?:[-*]|\d+\.|\|)\s?)/)) {
      const n = block.replace(/\]\([^)]*\)/g, ']').split(/\s+/).filter(Boolean).length;
      if (n > MAX_WORDS) long.push(`${f}: ${n} words: ${block.trim().slice(0, 60)}…`);
    }
  }
  assert.deepEqual(long, []);
});

test('every link in the docs leads to a file and heading that exist', () => {
  const broken = [];
  for (const f of pages) {
    for (const [, href] of prose(f).matchAll(/\]\(([^)\s]+)\)/g)) {
      if (/^[a-z]+:/.test(href)) continue;
      const [path, anchor] = href.split('#'), to = path ? join(dirname(f), path) : f;
      if (!existsSync(join(ROOT, to)) || (anchor && !anchors(to).includes(anchor))) broken.push(`${f}: ${href}`);
    }
  }
  assert.deepEqual(broken, []);
});
