/**
 * Sync embedded-agent skills into the plugin package.
 *
 * Copies SKILL.md plus runtime resources from the business repository into
 * plugin/skills/. Local-only files (config.json, tests, README) are left
 * behind so packaged output stays portable.
 */

import { cpSync, existsSync, mkdirSync, readdirSync, readFileSync, rmSync, statSync, writeFileSync } from 'node:fs'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const pluginRoot = resolve(dirname(fileURLToPath(import.meta.url)), '..')
const sourceRoot = resolve(process.argv[2] ?? join(pluginRoot, '..', '..', 'embedded-agent'))
const targetRoot = join(pluginRoot, 'skills')

const EXCLUDED_NAMES = new Set([
  'config.json',
  'README.md',
  'README.en.md',
  'tests',
  '__pycache__',
  '.pytest_cache',
  'node_modules',
  '.git',
])
const EXCLUDED_PATTERNS = [/\.pyc$/]
const REQUIRED_FILES = new Set(['SKILL.md'])

function shouldExclude(name) {
  if (EXCLUDED_NAMES.has(name)) return true
  return EXCLUDED_PATTERNS.some(pattern => pattern.test(name))
}

function copyDir(source, target, stats) {
  mkdirSync(target, { recursive: true })
  for (const entry of readdirSync(source, { withFileTypes: true })) {
    if (shouldExclude(entry.name)) {
      stats.skipped += 1
      continue
    }
    const from = join(source, entry.name)
    const to = join(target, entry.name)
    if (entry.isDirectory()) {
      copyDir(from, to, stats)
    } else if (entry.isFile()) {
      cpSync(from, to)
      stats.files += 1
    }
  }
}

function main() {
  if (!existsSync(sourceRoot)) {
    console.error(`source not found: ${sourceRoot}`)
    process.exit(1)
  }
  const skillDirs = readdirSync(sourceRoot, { withFileTypes: true })
    .filter(entry => entry.isDirectory() && existsSync(join(sourceRoot, entry.name, 'SKILL.md')))
    .map(entry => entry.name)
    .sort()

  if (skillDirs.length === 0) {
    console.error(`no skills found in ${sourceRoot}`)
    process.exit(1)
  }

  rmSync(targetRoot, { recursive: true, force: true })
  mkdirSync(targetRoot, { recursive: true })

  const stats = { files: 0, skipped: 0 }
  const manifest = []
  for (const skillName of skillDirs) {
    const source = join(sourceRoot, skillName)
    const target = join(targetRoot, skillName)
    copyDir(source, target, stats)
    const copied = statSync(join(target, 'SKILL.md')).size
    if (copied === 0) {
      console.error(`empty SKILL.md: ${skillName}`)
      process.exit(1)
    }
    const content = readFileSync(join(target, 'SKILL.md'), 'utf8').replace(/^\uFEFF/, '')
    const nameLine = /^name:\s*(.+)$/m.exec(content.split(/^---\s*$/m)[1] ?? '')
    const declared = nameLine ? nameLine[1].trim().replace(/^['"]|['"]$/g, '') : ''
    if (declared !== skillName) {
      console.error(`frontmatter name mismatch: ${skillName} -> ${declared || '(missing)'}`)
      process.exit(1)
    }
    if (existsSync(join(target, 'config.json'))) {
      console.error(`config.json must not be packaged: ${skillName}`)
      process.exit(1)
    }
    manifest.push(skillName)
  }

  writeFileSync(join(targetRoot, 'manifest.json'), `${JSON.stringify({ source: 'embedded-agent', skills: manifest }, null, 2)}\n`, 'utf8')
  console.log(`synced ${manifest.length} skills (${stats.files} files, ${stats.skipped} excluded)`)
  console.log(`source: ${sourceRoot}`)
  console.log(`target: ${targetRoot}`)
}

main()
