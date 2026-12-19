import assert from 'node:assert/strict'
import { existsSync, readFileSync } from 'node:fs'
import { dirname, join, resolve } from 'node:path'
import test from 'node:test'
import { fileURLToPath } from 'node:url'

import { apply, createProvider, parseSkillFile } from '../index.js'

const pluginRoot = resolve(dirname(fileURLToPath(import.meta.url)), '..')
const skillsRoot = join(pluginRoot, 'skills')

test('parseSkillFile folds a >- description and keeps the body', () => {
  const parsed = parseSkillFile([
    '---',
    'name: sample-skill',
    'description: >-',
    '  first line',
    '  second line',
    'argument-hint: "[a|b] --flag"',
    '---',
    '',
    '# Sample',
  ].join('\n'))
  assert.ok(parsed)
  assert.equal(parsed.data.name, 'sample-skill')
  assert.equal(parsed.data.description, 'first line second line')
  assert.equal(parsed.body, '# Sample')
})

test('parseSkillFile rejects a file without frontmatter', () => {
  assert.equal(parseSkillFile('# no frontmatter'), null)
})

test('provider lists every packaged skill with a valid candidate shape', async () => {
  const provider = createProvider()
  const candidates = provider.list()
  assert.ok(candidates.length > 0)
  assert.equal(candidates.length, 23)
  for (const candidate of candidates) {
    assert.match(candidate.name, /^[a-z0-9]+(?:-[a-z0-9]+)*$/)
    assert.ok(candidate.description.length > 0)
    assert.equal(candidate.provider, 'embedded-agent')
    assert.equal(candidate.source, 'bundled')
    assert.equal(candidate.rank, 600)
    assert.deepEqual(candidate.invocation, { modelInvocable: true, userInvocable: true })
    assert.equal(candidate.resourceBase.kind, 'directory')
    assert.ok(existsSync(join(candidate.resourceBase.path, 'SKILL.md')))
    assert.equal(candidate.path, join(skillsRoot, candidate.name, 'SKILL.md'))
  }
  const names = candidates.map(candidate => candidate.name)
  assert.deepEqual(names, [...names].sort((a, b) => a.localeCompare(b)))
})

test('provider loads a full skill body without frontmatter', async () => {
  const provider = createProvider()
  const candidate = provider.list().find(item => item.name === 'w1-workflow')
  assert.ok(candidate)
  const definition = await provider.get(candidate)
  assert.ok(definition)
  assert.equal(definition.name, 'w1-workflow')
  assert.equal(definition.provider, 'embedded-agent')
  assert.equal(definition.resourceBase.path, join(skillsRoot, 'w1-workflow'))
  assert.ok(definition.content.startsWith('# w1-workflow'))
  assert.ok(!definition.content.startsWith('---'))
  assert.ok(definition.content.includes('scripts/workflow_run.py'))
})

test('packaged skills keep scripts and references but no local config or tests', () => {
  const provider = createProvider()
  for (const candidate of provider.list()) {
    const dir = candidate.resourceBase.path
    assert.ok(!existsSync(join(dir, 'config.json')), `${candidate.name} leaks config.json`)
    assert.ok(!existsSync(join(dir, 'tests')), `${candidate.name} includes tests`)
    assert.ok(!existsSync(join(dir, 'README.md')), `${candidate.name} includes README.md`)
  }
  assert.ok(existsSync(join(skillsRoot, 'c1-gcc', 'scripts', 'gcc_build.py')))
  assert.ok(existsSync(join(skillsRoot, 'a1-schematic', 'scripts', 'schematic_build.py')))
  assert.ok(existsSync(join(skillsRoot, 'c1-gcc', 'config.example.json')))
})

test('apply registers one provider on ctx.skills', () => {
  const registered = []
  const ctx = {
    logger: { warn() {} },
    skills: {
      registerProvider(factory) {
        registered.push(factory({ signal: new AbortController().signal, invalidate() {} }))
        return () => {}
      },
    },
  }
  apply(ctx)
  assert.equal(registered.length, 1)
  assert.equal(registered[0].name, 'embedded-agent')
  assert.equal(registered[0].list().length, 23)
})

test('package manifest declares the bundle patch and packaged files', () => {
  const manifest = JSON.parse(readFileSync(join(pluginRoot, 'package.json'), 'utf8'))
  assert.equal(manifest.name, 'dsh-plugin-embedded-agent')
  assert.equal(manifest.dsh.bundle.patch, './cordis.patch.yml')
  assert.ok(manifest.files.includes('skills'))
  assert.ok(manifest.files.includes('index.js'))
})
