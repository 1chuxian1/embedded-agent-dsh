/**
 * Bundled skill provider for embedded-agent.
 *
 * Scans the packaged skills/ directory at discovery time and serves each
 * SKILL.md through the shared skill registry.
 */

import { existsSync, readdirSync, readFileSync, statSync } from 'node:fs'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

export const name = 'embedded-agent'
export const inject = ['skills']

const PROVIDER_NAME = 'embedded-agent'
const SKILLS_DIR = resolve(dirname(fileURLToPath(import.meta.url)), 'skills')
const RANK = 600
const SKILL_NAME = /^[a-z0-9]+(?:-[a-z0-9]+)*$/
const TRUE_VALUES = new Set(['true', 'yes', 'on', '1'])
const FALSE_VALUES = new Set(['false', 'no', 'off', '0'])

function unquote(value) {
  const text = value.trim()
  if (text.length >= 2) {
    const first = text[0]
    const last = text[text.length - 1]
    if (first === '"' && last === '"') {
      try {
        return JSON.parse(text)
      } catch {
        return text.slice(1, -1)
      }
    }
    if (first === "'" && last === "'") {
      return text.slice(1, -1).replace(/''/g, "'")
    }
  }
  return text
}

function parseBoolean(raw, fallback) {
  if (raw === undefined) return fallback
  const text = String(raw).trim().toLowerCase()
  if (TRUE_VALUES.has(text)) return true
  if (FALSE_VALUES.has(text)) return false
  return null
}

function foldBlock(lines) {
  const paragraphs = []
  let current = []
  for (const line of lines) {
    if (line.trim() === '') {
      if (current.length > 0) {
        paragraphs.push(current.join(' '))
        current = []
      }
    } else {
      current.push(line.trim())
    }
  }
  if (current.length > 0) paragraphs.push(current.join(' '))
  return paragraphs.join('\n')
}

function literalBlock(lines) {
  return lines.map(line => line.replace(/\s+$/, '')).join('\n')
}

function readBlock(lines, start, parentIndent) {
  const collected = []
  let index = start
  while (index < lines.length) {
    const line = lines[index]
    if (line.trim() === '') {
      collected.push('')
      index += 1
      continue
    }
    const indent = line.length - line.trimStart().length
    if (indent <= parentIndent) break
    collected.push(line)
    index += 1
  }
  const indents = collected.filter(line => line.trim() !== '').map(line => line.length - line.trimStart().length)
  const baseIndent = indents.length > 0 ? Math.min(...indents) : 0
  return {
    lines: collected.map(line => line.slice(Math.min(baseIndent, line.length))),
    next: index,
  }
}

/**
 * Parse the YAML frontmatter subset used by SKILL.md files.
 * Returns the selected fields and the markdown body.
 */
export function parseSkillFile(text) {
  const normalized = text.replace(/^\uFEFF/, '').replace(/\r\n/g, '\n')
  const lines = normalized.split('\n')
  if (lines[0].trim() !== '---') return null
  let closing = -1
  for (let i = 1; i < lines.length; i += 1) {
    if (lines[i].trim() === '---') {
      closing = i
      break
    }
  }
  if (closing < 0) return null

  const data = {}
  const fieldLines = lines.slice(1, closing)
  let index = 0
  while (index < fieldLines.length) {
    const line = fieldLines[index]
    if (line.trim() === '' || line.trimStart().startsWith('#')) {
      index += 1
      continue
    }
    const match = /^([A-Za-z0-9_-]+):(.*)$/.exec(line)
    if (!match) {
      index += 1
      continue
    }
    const key = match[1]
    const raw = match[2].trim()
    const parentIndent = line.length - line.trimStart().length
    if (raw === '' || raw === '>' || raw === '>-' || raw === '>+' || raw === '|' || raw === '|-' || raw === '|+') {
      const block = readBlock(fieldLines, index + 1, parentIndent)
      index = block.next
      if (raw === '' && block.lines.length === 0) {
        data[key] = ''
      } else if (raw.startsWith('>')) {
        data[key] = foldBlock(block.lines)
      } else if (raw.startsWith('|')) {
        data[key] = literalBlock(block.lines)
      } else {
        data[key] = foldBlock(block.lines)
      }
      continue
    }
    data[key] = unquote(raw)
    index += 1
  }

  const body = lines.slice(closing + 1).join('\n').trim()
  return { data, body }
}

function buildCandidate(skillDir, parsed) {
  const data = parsed.data
  const name = data.name
  const description = data.description
  if (typeof name !== 'string' || !SKILL_NAME.test(name)) return null
  if (typeof description !== 'string' || description.trim() === '') return null

  const modelInvocable = parseBoolean(data['disable-model-invocation'], false)
  const userInvocable = parseBoolean(data['user-invocable'], true)
  if (modelInvocable === null || userInvocable === null) return null

  const skillFile = join(skillDir, 'SKILL.md')
  const candidate = {
    name,
    description: description.trim(),
    invocation: {
      modelInvocable: !modelInvocable,
      userInvocable,
    },
    source: 'bundled',
    provider: PROVIDER_NAME,
    resourceBase: { kind: 'directory', path: skillDir },
    rank: RANK,
    locator: skillFile,
    path: skillFile,
  }
  if (typeof data.whenToUse === 'string' && data.whenToUse.trim() !== '') {
    candidate.whenToUse = data.whenToUse.trim()
  }
  return candidate
}

function isDirectory(path) {
  try {
    return statSync(path).isDirectory()
  } catch {
    return false
  }
}

/**
 * Create the embedded-agent skill provider. An optional logger receives
 * warnings for invalid entries; invalid entries are skipped so one bad file
 * never hides the rest of the catalog.
 */
export function createProvider(logger) {
  return {
    name: PROVIDER_NAME,
    list() {
      if (!existsSync(SKILLS_DIR)) return []
      const candidates = []
      for (const entry of readdirSync(SKILLS_DIR, { withFileTypes: true })) {
        if (!entry.isDirectory()) continue
        const skillDir = join(SKILLS_DIR, entry.name)
        const skillFile = join(skillDir, 'SKILL.md')
        if (!isDirectory(skillDir) || !existsSync(skillFile)) continue
        let parsed
        try {
          parsed = parseSkillFile(readFileSync(skillFile, 'utf8'))
        } catch (error) {
          logger?.warn?.(`embedded-agent: failed to read skills/${entry.name}/SKILL.md: ${error.message}`)
          continue
        }
        const candidate = parsed === null ? null : buildCandidate(skillDir, parsed)
        if (candidate === null) {
          logger?.warn?.(`embedded-agent: skipped skills/${entry.name}/SKILL.md (invalid frontmatter)`)
          continue
        }
        if (candidate.name !== entry.name) {
          logger?.warn?.(`embedded-agent: skipped skills/${entry.name}/SKILL.md (name "${candidate.name}" does not match directory)`)
          continue
        }
        candidates.push(candidate)
      }
      return candidates.sort((left, right) => left.name.localeCompare(right.name))
    },
    async get(candidate) {
      const skillFile = candidate?.locator
      if (typeof skillFile !== 'string' || !existsSync(skillFile)) return undefined
      const parsed = parseSkillFile(readFileSync(skillFile, 'utf8'))
      if (parsed === null) return undefined
      const data = parsed.data
      return {
        name: candidate.name,
        description: candidate.description,
        ...candidate.whenToUse !== undefined ? { whenToUse: candidate.whenToUse } : {},
        invocation: candidate.invocation,
        source: candidate.source,
        provider: PROVIDER_NAME,
        resourceBase: candidate.resourceBase,
        path: skillFile,
        content: parsed.body,
      }
    },
  }
}

export function apply(ctx) {
  const provider = createProvider(ctx?.logger)
  ctx.skills.registerProvider(() => provider)
}
