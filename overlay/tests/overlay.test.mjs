import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import vm from 'node:vm'

const root = new URL('..', import.meta.url)
const read = (name) => readFileSync(new URL(name, root), 'utf8')

test('package declares the overlay bundle and client roster', () => {
  const pkg = JSON.parse(read('package.json'))
  assert.equal(pkg.name, 'dsh-plugin-embedded-agent-desktop')
  assert.equal(pkg.dsh.bundle.patch, './cordis.patch.yml')
  assert.equal(pkg.dsh.client.platform, 'web')
  assert.ok(pkg.dsh.client.inject.includes('@deepseek-ai/dsh-client-ui-sidebar'))
  assert.ok(pkg.dsh.client.inject.includes('@deepseek-ai/dsh-client-ui-settings'))
  assert.deepEqual(pkg.exports['./client'], './client.js')
})

test('patch replaces the persona and disables the official brand row', () => {
  const patch = read('cordis.patch.yml')
  assert.match(patch, /-\s+id:\s+system-prompt/)
  assert.match(patch, /personaPrefix:/)
  assert.match(patch, /嵌入式开发专家/)
  assert.match(patch, /-\s+id:\s+ui-brand-official\s+disabled:\s+true/)
  assert.match(patch, /name:\s+dsh-plugin-embedded-agent-desktop/)
  assert.equal(patch.includes('{{model}}'), true)
})

test('client entry registers the three brand slots', () => {
  const client = read('client.js')
  let loaded
  const context = {
    window: {
      __ModuleLoader__: {
        load(entry) {
          loaded = entry
        },
      },
    },
  }
  vm.runInNewContext(client, context)
  assert.equal(loaded.id, 'dsh-plugin-embedded-agent-desktop')

  const React = {
    createElement(type, props, ...children) {
      return { type, props, children }
    },
  }
  const exports = loaded.factory((id) => {
    assert.equal(id, 'react')
    return React
  })
  assert.deepEqual(Array.from(exports.inject), ['slots'])

  const registered = []
  const slots = {
    inject(name, callback) {
      assert.ok([
        'sidebar.brand.mark',
        'sidebar.brand.name',
        'conversation.hero.brand.mark',
        'settings.section',
      ].includes(name))
      return callback()
    },
    register(selection, component) {
      registered.push([selection.name, component])
      return () => {}
    },
  }
  exports.apply({ slots })

  assert.deepEqual(registered.map(([name]) => name), [
    'sidebar.brand.mark',
    'sidebar.brand.name',
    'conversation.hero.brand.mark',
    'settings.section',
  ])
  for (const [, component] of registered) {
    const element = component({ size: 24 })
    assert.ok(element !== undefined)
  }
  const nameElement = registered[1][1]()
  assert.equal(nameElement.children[0], 'embedded-agent')
})


test('about section registers a settings page with the author card', () => {
  const client = read('client.js')
  let loaded
  const context = {
    window: { __ModuleLoader__: { load(entry) { loaded = entry } } },
  }
  vm.runInNewContext(client, context)
  const React = { createElement(type, props, ...children) { return { type, props, children } } }
  const exports = loaded.factory(() => React)

  const seats = []
  const slots = {
    inject(name, callback) {
      if (name === 'settings.section') {
        return callback()
      }
      return undefined
    },
    register(selection, component) {
      seats.push({ selection, component })
      return () => {}
    },
  }
  exports.apply({ slots })
  assert.equal(seats.length, 1)
  assert.equal(seats[0].selection.id, 'embedded-agent-about')
  assert.equal(seats[0].selection.order, 90)
  assert.equal(typeof seats[0].selection.label(), 'string')

  const tree = JSON.stringify(seats[0].component({}))
  assert.match(tree, /石头AI工程笔记/)
  assert.match(tree, /data:image\/png;base64,/)
  assert.match(tree, /embedded-agent Desktop/)
})
