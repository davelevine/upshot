// Puts the hourly build's output on a checkout of the code: the generated files from refs/data/latest, one commit that
// each build replaces, then index.html's og:image pointed at og.png's hash. The ref isn't a branch, so Workers Builds
// doesn't build it.
// Usage: node data.mjs [--fresh-ok | --optional | --stamp-only]. Without a flag, any failure to get the ref exits 1, so
// nothing deploys without data. With --fresh-ok, a ref that doesn't exist (a new copy's first build) is a warning and the
// build starts from no data; any other failure (the network, a bad tarball) still exits 1. With --optional, any failure
// is a warning and the checkout keeps its files. --stamp-only only points og:image at og.png, for a deploy after a build.
// The ref comes from the checkout's origin with git, else as a tarball from GitHub, for a clone without .git. The
// tarball's repository is GITHUB_REPOSITORY, else origin's address, else DATA_REPO (owner/name), which a copy of the
// site sets where neither exists.
import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { cpSync, existsSync, mkdtempSync, readdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';

export const REF = 'refs/data/latest';
// What the build writes, and the Build workflow commits to REF; nothing else is taken from it.
export const PATHS = ['site/data.json', 'site/cves', 'site/weeks', 'site/icons', 'site/stack-names.json', 'site/rss.xml',
  'site/essentials.xml', 'site/exploited.xml', 'site/weekly.xml', 'site/og.png', 'state.json'];

const git = (root, ...args) => execFileSync('git', args, { cwd: root, stdio: ['ignore', 'pipe', 'pipe'], maxBuffer: 1 << 30 });

// The data commit as a gzipped tarball, through git.
export function fromGit(root) {
  git(root, 'fetch', '-q', '--depth', '1', 'origin', REF);
  return git(root, 'archive', '--format=tar.gz', '--prefix=data/', 'FETCH_HEAD');
}

// owner/name of the repository whose data to download.
export function repoName(root, env = process.env) {
  if (env.GITHUB_REPOSITORY) return env.GITHUB_REPOSITORY;
  try {
    const m = git(root, 'remote', 'get-url', 'origin').toString().trim().match(/github\.com[:/]([^/]+\/[^/]+?)(?:\.git)?\/?$/);
    if (m) return m[1];
  } catch {}  // no git, or no origin
  return env.DATA_REPO || null;
}

// The data commit as a gzipped tarball, from GitHub: the ref's commit from the API (unauthenticated, 60 an hour per
// address), then that commit's tarball.
export async function fromGitHub(repo, fetchFn = fetch) {
  const get = async url => {
    const res = await fetchFn(url, { signal: AbortSignal.timeout(60000), headers: { 'User-Agent': 'upshot-data' } });
    if (!res.ok) throw Object.assign(new Error(`${url}: HTTP ${res.status}`), { status: res.status });
    return res;
  };
  const ref = await get(`https://api.github.com/repos/${repo}/git/ref/${REF.replace(/^refs\//, '')}`).catch(e => {
    if (e.status === 404) e.missing = true;  // the repository has no such ref (or is private)
    throw e;
  });
  const { object } = await ref.json();
  if (!/^[0-9a-f]{40}$/.test(object?.sha || '')) throw new Error(`${REF} names no commit`);
  return Buffer.from(await (await get(`https://codeload.github.com/${repo}/tar.gz/${object.sha}`)).arrayBuffer());
}

// Replaces PATHS in root with the tarball's copies. A path the tarball lacks is removed, as the build would have.
export function extract(root, tarball) {
  const dir = mkdtempSync(join(tmpdir(), 'upshot-data-'));
  try {
    execFileSync('tar', ['-xzf', '-', '-C', dir], { input: tarball, stdio: ['pipe', 'ignore', 'pipe'] });
    const [top] = readdirSync(dir);  // one folder: data/ from git, <name>-<sha>/ from GitHub
    if (!existsSync(join(dir, top, 'site/data.json'))) throw new Error(`${REF} has no site/data.json`);
    for (const p of PATHS) {
      rmSync(join(root, p), { recursive: true, force: true });
      if (existsSync(join(dir, top, p))) cpSync(join(dir, top, p), join(root, p), { recursive: true });
    }
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}

// The data commit on root, through git or else from GitHub. Returns which, or throws with both reasons. The error's
// `missing` is true only when the ref doesn't exist: GitHub's API answers 404 for it or, with no repository to ask, git
// finds no such ref on origin.
export async function overlay(root, env = process.env, fetchFn = fetch) {
  let viaGit;
  try {
    extract(root, fromGit(root));
    return 'git';
  } catch (e) {
    viaGit = (e.stderr?.toString() || e.message).trim().split('\n').pop();
  }
  const repo = repoName(root, env);
  if (!repo) {
    const missing = /couldn't find remote ref/.test(viaGit);
    throw Object.assign(new Error(`git: ${viaGit}; and no repository to download from (set DATA_REPO to owner/name)`), { missing });
  }
  try {
    extract(root, await fromGitHub(repo, fetchFn));
    return 'tarball';
  } catch (e) {
    throw Object.assign(new Error(`git: ${viaGit}; download: ${e.message}`), { missing: !!e.missing });
  }
}

// og:image's address carries a hash of the image, because Slack and iMessage cache previews by URL for days. build.py
// writes og.png; this is the only code that points index.html at it.
export function ogVersion(png) {
  return createHash('sha256').update(png).digest('hex').slice(0, 10);
}

export function pointOg(html, version, siteUrl = 'https://upshot.me') {
  return html.replace(/(<meta property="og:image" content=")[^"]*(")/, (_, open, close) => `${open}${siteUrl.replace(/\/+$/, '')}/og.png?v=${version}${close}`);
}

export function stampOg(root, siteUrl = process.env.SITE_URL || 'https://upshot.me') {
  const png = join(root, 'site/og.png');
  if (!existsSync(png)) return;
  const page = join(root, 'site/index.html');
  const html = readFileSync(page, 'utf8');
  const updated = pointOg(html, ogVersion(readFileSync(png)), siteUrl);
  if (updated !== html) writeFileSync(page, updated);
}

async function main() {
  const root = fileURLToPath(new URL('.', import.meta.url));
  const flag = f => process.argv.includes(f);
  if (!flag('--stamp-only')) {
    try {
      console.log(`data.mjs: ${REF} restored (${await overlay(root)})`);
    } catch (e) {
      if (e.missing && flag('--fresh-ok')) {
        console.log(`::warning::data.mjs: ${REF} doesn't exist yet, so this build starts from no data (${e.message})`);
      } else if (flag('--optional')) {
        console.log(`::warning::data.mjs: no ${REF}, keeping the checkout's data (${e.message})`);
      } else {
        console.error(`data.mjs: couldn't get ${REF}: ${e.message}`);
        process.exit(1);
      }
    }
  }
  stampOg(root);
}

if (process.argv[1] === fileURLToPath(import.meta.url)) await main();
