import { test } from 'node:test';
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { existsSync, mkdirSync, mkdtempSync, readFileSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { PATHS, overlay, repoName } from '../data.mjs';

const tmp = () => mkdtempSync(join(tmpdir(), 'data-test-'));
const sh = (cwd, cmd, ...args) => execFileSync(cmd, args, { cwd, stdio: ['ignore', 'pipe', 'pipe'] }).toString().trim();
const noNet = async () => { throw new Error('no network in tests'); };

// A data commit's files, under root.
function writeData(root, tag) {
  for (const p of ['site/cves', 'site/weeks', 'site/icons']) mkdirSync(join(root, p), { recursive: true });
  writeFileSync(join(root, 'site/data.json'), `{"tag":"${tag}"}`);
  writeFileSync(join(root, 'site/cves/CVE-2026-1.json'), tag);
  writeFileSync(join(root, 'site/og.png'), `png ${tag}`);
  writeFileSync(join(root, 'state.json'), tag);
}

// A checkout of the code (index.html and app.js) with stale data, including a CVE the data commit no longer has.
function checkout() {
  const root = tmp();
  writeData(root, 'old');
  writeFileSync(join(root, 'site/cves/CVE-2026-9.json'), 'gone');
  writeFileSync(join(root, 'site/index.html'), '<p>code</p>');
  writeFileSync(join(root, 'site/app.js'), 'code');
  return root;
}

test('the paths are what the build writes, and the Build workflow commits to refs/data/latest', () => {
  assert.deepEqual([...PATHS].sort(), ['site/cves', 'site/data.json', 'site/essentials.xml', 'site/exploited.xml', 'site/icons',
    'site/og.png', 'site/rss.xml', 'site/stack-names.json', 'site/weekly.xml', 'site/weeks', 'state.json']);
  const workflow = readFileSync(new URL('../.github/workflows/build.yml', import.meta.url), 'utf8');
  const add = workflow.match(/git add -f (site\/data\.json[^\n]*state\.json)\n\s*tree=/)?.[1];
  assert.ok(add, 'build.yml stages the data commit with one git add');
  assert.deepEqual(add.split(' ').sort(), [...PATHS].sort());
  const ignored = readFileSync(new URL('../.gitignore', import.meta.url), 'utf8').split('\n').map(l => l.replace(/^\/|\/$/g, ''));
  assert.deepEqual(PATHS.filter(p => !ignored.includes(p)), [], 'main ignores every path the ref holds');
});

test('the Build workflow deploys with the wrangler package.json pins', () => {
  const workflow = readFileSync(new URL('../.github/workflows/build.yml', import.meta.url), 'utf8');
  const pkg = JSON.parse(readFileSync(new URL('../package.json', import.meta.url), 'utf8'));
  const pins = [...workflow.matchAll(/npx --yes wrangler@(\S+) versions (upload|deploy)/g)];
  assert.deepEqual(pins.map(m => m[2]), ['upload', 'deploy']);
  assert.deepEqual(pins.map(m => m[1]), [pkg.devDependencies.wrangler, pkg.devDependencies.wrangler]);
});

test('refs/data/latest comes through git when the checkout has it, replacing the data and nothing else', async () => {
  const src = tmp();
  writeData(src, 'new');
  writeFileSync(join(src, 'unrelated.txt'), 'not data');
  sh(src, 'git', 'init', '-q');
  sh(src, 'git', 'add', '.');
  sh(src, 'git', '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qm', 'data');
  const remote = tmp();
  sh(remote, 'git', 'init', '-q', '--bare');
  sh(src, 'git', 'push', '-q', remote, 'HEAD:refs/data/latest');
  const root = checkout();
  sh(root, 'git', 'init', '-q');
  sh(root, 'git', 'remote', 'add', 'origin', remote);
  assert.equal(await overlay(root, {}, noNet), 'git');
  assert.equal(readFileSync(join(root, 'site/data.json'), 'utf8'), '{"tag":"new"}');
  assert.equal(readFileSync(join(root, 'site/cves/CVE-2026-1.json'), 'utf8'), 'new');
  assert.ok(!existsSync(join(root, 'site/cves/CVE-2026-9.json')), 'a CVE the commit dropped is gone');
  assert.ok(!existsSync(join(root, 'unrelated.txt')), 'only the data paths are taken');
  assert.equal(readFileSync(join(root, 'site/app.js'), 'utf8'), 'code');
  assert.equal(readFileSync(join(root, 'site/index.html'), 'utf8'), '<p>code</p>', 'tracked files are left alone');
});

test('without git, the ref\'s commit is asked of GitHub\'s API and its tarball downloaded, for GITHUB_REPOSITORY', async () => {
  const sha = 'a'.repeat(40);
  const src = tmp();
  writeData(join(src, `upshot-${sha}`), 'new');
  const tarball = execFileSync('tar', ['-czf', '-', '-C', src, `upshot-${sha}`]);
  const root = checkout();  // not a git repository
  const asked = [];
  const fetchFn = async url => {
    asked.push(url);
    return url.startsWith('https://api.github.com/') ? Response.json({ ref: 'refs/data/latest', object: { sha, type: 'commit' } }) : new Response(tarball);
  };
  assert.equal(await overlay(root, { GITHUB_REPOSITORY: 'someone/upshot' }, fetchFn), 'tarball');
  assert.deepEqual(asked, ['https://api.github.com/repos/someone/upshot/git/ref/data/latest', `https://codeload.github.com/someone/upshot/tar.gz/${sha}`]);
  assert.equal(readFileSync(join(root, 'state.json'), 'utf8'), 'new');
  assert.ok(!existsSync(join(root, 'site/cves/CVE-2026-9.json')));
});

test('with neither, it fails with both reasons and leaves the checkout alone', async () => {
  const root = checkout();
  await assert.rejects(overlay(root, {}, noNet), /git: .*; and no repository to download from \(set DATA_REPO/);
  const missing = async () => new Response('Not Found', { status: 404 });
  await assert.rejects(overlay(root, { DATA_REPO: 'someone/fork' }, missing), /download: https:\/\/api\.github\.com\/repos\/someone\/fork\/git\/ref\/data\/latest: HTTP 404/);
  assert.equal(readFileSync(join(root, 'site/data.json'), 'utf8'), '{"tag":"old"}');
});

test('only a ref that doesn\'t exist counts as missing, not a network failure or a bad download', async () => {
  const root = checkout();
  const fails = async fetchFn => overlay(root, { DATA_REPO: 'someone/fork' }, fetchFn).then(() => assert.fail('resolved'), e => e);
  assert.equal((await fails(async () => new Response('Not Found', { status: 404 }))).missing, true);
  assert.equal((await fails(noNet)).missing, false);
  assert.equal((await fails(async () => new Response('', { status: 502 }))).missing, false);
  const sha = 'b'.repeat(40);
  const gone = async url => (url.startsWith('https://api.github.com/') ? Response.json({ object: { sha } }) : new Response('', { status: 404 }));
  assert.equal((await fails(gone)).missing, false, 'a 404 for the tarball of a ref that exists is a failure');
  assert.equal((await fails(async url => (url.startsWith('https://api.github.com/') ? Response.json({ object: { sha } }) : new Response('not a tarball')))).missing, false);
  // With no repository to ask, git's own answer decides.
  const remote = tmp();
  sh(remote, 'git', 'init', '-q', '--bare');
  sh(root, 'git', 'init', '-q');
  sh(root, 'git', 'remote', 'add', 'origin', remote);
  assert.equal((await overlay(root, {}, noNet).catch(e => e)).missing, true);
  sh(root, 'git', 'remote', 'set-url', 'origin', join(remote, 'nowhere'));
  assert.equal((await overlay(root, {}, noNet).catch(e => e)).missing, false);
});

test('the command: --fresh-ok carries on only when the ref doesn\'t exist; without a flag, it fails', () => {
  const root = tmp();
  writeFileSync(join(root, 'data.mjs'), readFileSync(new URL('../data.mjs', import.meta.url)));
  const remote = tmp();
  sh(remote, 'git', 'init', '-q', '--bare');
  sh(root, 'git', 'init', '-q');
  sh(root, 'git', 'remote', 'add', 'origin', remote);
  const env = { PATH: process.env.PATH, HOME: process.env.HOME };  // no GITHUB_REPOSITORY or DATA_REPO: git decides
  const run = (...args) => {
    try {
      return execFileSync('node', ['data.mjs', ...args], { cwd: root, env, stdio: ['ignore', 'pipe', 'pipe'] }) && 0;
    } catch (e) {
      return e.status;
    }
  };
  assert.equal(run('--fresh-ok'), 0, 'a new copy\'s first build');
  assert.equal(run(), 1);
  sh(root, 'git', 'remote', 'set-url', 'origin', join(remote, 'nowhere'));
  assert.equal(run('--fresh-ok'), 1, 'any other failure fails the build');
  assert.equal(run('--optional'), 0);
});

test('the repository is GITHUB_REPOSITORY, else origin on GitHub, else DATA_REPO', () => {
  const root = tmp();
  assert.equal(repoName(root, { DATA_REPO: 'c/d' }), 'c/d');
  sh(root, 'git', 'init', '-q');
  sh(root, 'git', 'remote', 'add', 'origin', 'git@github.com:someone/upshot.git');
  assert.equal(repoName(root, { DATA_REPO: 'c/d' }), 'someone/upshot');
  sh(root, 'git', 'remote', 'set-url', 'origin', 'https://github.com/other/fork');
  assert.equal(repoName(root, {}), 'other/fork');
  assert.equal(repoName(root, { GITHUB_REPOSITORY: 'a/b' }), 'a/b');
});
