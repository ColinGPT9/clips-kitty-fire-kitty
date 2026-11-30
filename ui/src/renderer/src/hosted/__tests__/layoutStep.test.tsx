/** The gameplay layout picker on the web page (hosted/LayoutStep.tsx and the
 *  picker's `frames` and `noEngine` props), rendered with React in a very
 *  small stand-in DOM, because the hosted tests run under plain Node.
 *
 *  scripts/test-hosted.mjs runs *.test.ts files only, so hosted.test.ts
 *  imports this file and runs these tests with its own. React and the picker
 *  are imported only after the stand-in DOM is in place, and it is taken away
 *  again after the last test here, so the other hosted tests see plain Node. */
import assert from 'node:assert/strict'
import { test } from './harness'

// ---- a stand-in DOM, just enough for react-dom -----------------------------------

const HTML_NS = 'http://www.w3.org/1999/xhtml'

class FakeNode {
  childNodes: FakeNode[] = []
  parentNode: FakeElement | null = null
  ownerDocument: FakeDocument
  nodeType: number
  nodeName: string
  constructor(doc: FakeDocument, nodeType: number, nodeName: string) {
    this.ownerDocument = doc
    this.nodeType = nodeType
    this.nodeName = nodeName
  }
  get firstChild(): FakeNode | null {
    return this.childNodes[0] ?? null
  }
  get lastChild(): FakeNode | null {
    return this.childNodes[this.childNodes.length - 1] ?? null
  }
  get nextSibling(): FakeNode | null {
    const list = this.parentNode?.childNodes ?? []
    return list[list.indexOf(this) + 1] ?? null
  }
  appendChild(c: FakeNode): FakeNode {
    c.parentNode?.removeChild(c)
    this.childNodes.push(c)
    c.parentNode = this as unknown as FakeElement
    return c
  }
  insertBefore(c: FakeNode, before: FakeNode | null): FakeNode {
    if (!before) return this.appendChild(c)
    c.parentNode?.removeChild(c)
    this.childNodes.splice(this.childNodes.indexOf(before), 0, c)
    c.parentNode = this as unknown as FakeElement
    return c
  }
  removeChild(c: FakeNode): FakeNode {
    const i = this.childNodes.indexOf(c)
    if (i >= 0) this.childNodes.splice(i, 1)
    c.parentNode = null
    return c
  }
  contains(n: FakeNode | null): boolean {
    for (let x: FakeNode | null = n; x; x = x.parentNode) if (x === this) return true
    return false
  }
  get textContent(): string {
    return this.childNodes.map((c) => c.textContent).join('')
  }
  set textContent(v: string) {
    this.childNodes = []
    if (v) this.appendChild(new FakeText(this.ownerDocument, v))
  }
  addEventListener(): void {}
  removeEventListener(): void {}
}

class FakeText extends FakeNode {
  nodeValue: string
  constructor(doc: FakeDocument, text: string) {
    super(doc, 3, '#text')
    this.nodeValue = text
  }
  get data(): string {
    return this.nodeValue
  }
  get textContent(): string {
    return this.nodeValue
  }
  set textContent(v: string) {
    this.nodeValue = v
  }
}

class FakeElement extends FakeNode {
  tagName: string
  namespaceURI: string
  attributes: Record<string, string> = {}
  style: Record<string, unknown> & { setProperty: (k: string, v: string) => void }
  constructor(doc: FakeDocument, tag: string, ns = HTML_NS) {
    super(doc, 1, tag.toUpperCase())
    this.tagName = tag.toUpperCase()
    this.namespaceURI = ns
    const style: Record<string, unknown> = {}
    this.style = Object.assign(style, { setProperty: (k: string, v: string) => void (style[k] = v) })
  }
  setAttribute(k: string, v: string): void {
    this.attributes[k] = String(v)
  }
  getAttribute(k: string): string | null {
    return k in this.attributes ? this.attributes[k] : null
  }
  hasAttribute(k: string): boolean {
    return k in this.attributes
  }
  removeAttribute(k: string): void {
    delete this.attributes[k]
  }
  get options(): FakeElement[] {
    return all(this, (e) => e.tagName === 'OPTION')
  }
  get value(): string {
    return (this as unknown as { _value?: string })._value ?? this.getAttribute('value') ?? this.textContent
  }
  set value(v: string) {
    ;(this as unknown as { _value?: string })._value = String(v)
  }
}

class FakeDocument extends FakeNode {
  documentElement: FakeElement
  body: FakeElement
  activeElement: FakeElement | null = null
  created: FakeElement[] = []
  constructor() {
    super(null as unknown as FakeDocument, 9, '#document')
    this.ownerDocument = this
    this.documentElement = new FakeElement(this, 'html')
    this.body = new FakeElement(this, 'body')
    this.appendChild(this.documentElement)
    this.documentElement.appendChild(this.body)
  }
  createElement(tag: string): FakeElement {
    const e = new FakeElement(this, tag)
    this.created.push(e)
    return e
  }
  createElementNS(ns: string, tag: string): FakeElement {
    return new FakeElement(this, tag, ns)
  }
  createTextNode(text: string): FakeText {
    return new FakeText(this, text)
  }
}

function all(root: FakeNode, keep: (e: FakeElement) => boolean): FakeElement[] {
  const out: FakeElement[] = []
  const walk = (n: FakeNode): void => {
    for (const c of n.childNodes) {
      if (c instanceof FakeElement) {
        if (keep(c)) out.push(c)
        walk(c)
      }
    }
  }
  walk(root)
  return out
}

/** The React props of a rendered element, to call its handlers directly. */
function props(e: FakeElement): Record<string, (...a: unknown[]) => unknown> {
  const key = Object.keys(e).find((k) => k.startsWith('__reactProps$'))
  assert.ok(key, `no React props on <${e.tagName.toLowerCase()}>`)
  return (e as unknown as Record<string, Record<string, (...a: unknown[]) => unknown>>)[key]
}

const G = globalThis as unknown as Record<string, unknown>
const KEYS = ['window', 'document', 'localStorage', 'HTMLIFrameElement', 'IS_REACT_ACT_ENVIRONMENT', 'React', 'MessageChannel'] as const
const before: Record<string, PropertyDescriptor | undefined> = {}

function installDom(): FakeDocument {
  const doc = new FakeDocument()
  const store = new Map<string, string>()
  for (const k of KEYS) before[k] = Object.getOwnPropertyDescriptor(G, k)
  const win = {
    document: doc,
    innerHeight: 900,
    innerWidth: 1400,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
    dispatchEvent: () => true,
    HTMLIFrameElement: class {},
    event: undefined
  }
  const set = (k: string, v: unknown): void => {
    Object.defineProperty(G, k, { value: v, configurable: true, writable: true })
  }
  set('window', win)
  set('document', doc)
  set('HTMLIFrameElement', win.HTMLIFrameElement)
  set('IS_REACT_ACT_ENVIRONMENT', true)
  // React's act() queues work on a new MessageChannel each time when it can't
  // reach Node's timers from a bundle, and every channel keeps Node running.
  // This one runs the callback on setImmediate and holds nothing open.
  set(
    'MessageChannel',
    class {
      port1: { onmessage: ((e: { data: unknown }) => void) | null; close: () => void } = { onmessage: null, close: () => undefined }
      port2 = {
        postMessage: (data: unknown): void => void setImmediate(() => this.port1.onmessage?.({ data })),
        close: () => undefined
      }
    }
  )
  set('localStorage', {
    getItem: (k: string) => store.get(k) ?? null,
    setItem: (k: string, v: string) => void store.set(k, String(v)),
    removeItem: (k: string) => void store.delete(k)
  })
  return doc
}

function removeDom(): void {
  for (const k of KEYS) {
    const d = before[k]
    if (d) Object.defineProperty(G, k, d)
    else delete G[k]
  }
}

// ---- the modules under test, loaded once the DOM is in place ----------------------

type Mods = {
  React: typeof import('react')
  client: typeof import('react-dom/client')
  Editor: typeof import('../../components/GamingLayoutEditor').default
  Step: typeof import('../LayoutStep')
  api: typeof import('../../lib/api').api
}
let doc: FakeDocument
let mods: Mods | null = null

async function load(): Promise<Mods> {
  if (mods) return mods
  doc = installDom()
  const [React, client, editor, Step, apiMod] = await Promise.all([
    import('react'),
    import('react-dom/client'),
    import('../../components/GamingLayoutEditor'),
    import('../LayoutStep'),
    import('../../lib/api')
  ])
  // The test runner's esbuild turns JSX into React.createElement calls.
  Object.defineProperty(G, 'React', { value: React, configurable: true, writable: true })
  mods = { React, client, Editor: editor.default, Step, api: apiMod.api }
  return mods
}

/** Loads LayoutStep's plain helpers for hosted.test.ts (they need the
 *  picker's modules, which read localStorage when they load). */
export async function layoutStepModule(): Promise<typeof import('../LayoutStep')> {
  return (await load()).Step
}

const LAYOUT_CALLS = ['layoutFrameUrl', 'layoutPeople', 'layoutSuggest', 'layoutPanels', 'layoutSnap'] as const
type Calls = Record<(typeof LAYOUT_CALLS)[number], number>

/** Replaces the five layout calls with counting stand-ins. */
function spyLayoutApi(api: Mods['api']): { calls: Calls; restore: () => void } {
  const calls = Object.fromEntries(LAYOUT_CALLS.map((k) => [k, 0])) as Calls
  const a = api as unknown as Record<string, unknown>
  const saved = Object.fromEntries(LAYOUT_CALLS.map((k) => [k, a[k]]))
  const fake: Record<string, (...args: unknown[]) => unknown> = {
    layoutFrameUrl: (_s, at) => `https://engine.test/sources/frame?at=${at}`,
    layoutPeople: () => Promise.resolve({ people: [] }),
    layoutSuggest: () => Promise.resolve({ cam: null, panels: [] }),
    layoutPanels: () => Promise.resolve({ panels: [] }),
    layoutSnap: (_s, box) => Promise.resolve({ box, bordered: [false, false, false, false] })
  }
  for (const k of LAYOUT_CALLS)
    a[k] = (...args: unknown[]) => {
      calls[k] += 1
      return fake[k](...args)
    }
  return { calls, restore: () => LAYOUT_CALLS.forEach((k) => (a[k] = saved[k])) }
}

const FRAMES: Record<number, string> = Object.fromEntries(
  [0.1, 0.3, 0.5, 0.7, 0.9].map((f) => [f, `data:image/jpeg;base64,FRAME${f * 10}`])
)

async function render(el: import('react').ReactElement): Promise<{ root: FakeElement; unmount: () => Promise<void> }> {
  const m = await load()
  const root = doc.createElement('div')
  doc.body.appendChild(root)
  const r = m.client.createRoot(root as unknown as Element)
  await m.React.act(async () => r.render(el))
  return {
    root,
    unmount: async () => {
      await m.React.act(async () => r.unmount())
      doc.body.removeChild(root)
    }
  }
}

async function act(fn: () => unknown): Promise<void> {
  const m = await load()
  await m.React.act(async () => {
    await fn()
  })
}

const byText = (root: FakeElement, tag: string, text: string): FakeElement[] =>
  all(root, (e) => e.tagName === tag.toUpperCase() && e.textContent.trim() === text)
const button = (root: FakeElement, text: string): FakeElement => {
  const b = byText(root, 'button', text)[0]
  assert.ok(b, `a "${text}" button`)
  return b
}
/** The preview's platform: the picker's select value and the chosen option's text. */
function preview(root: FakeElement): { value: string; text: string } {
  const sel = all(root, (e) => e.tagName === 'SELECT' && e.getAttribute('aria-label') === 'Platform whose UI to show')[0]
  assert.ok(sel, 'the preview select')
  const value = (props(sel) as unknown as { value: string }).value
  const option = all(sel, (e) => e.tagName === 'OPTION' && e.value === value)[0]
  assert.ok(option, `an option for "${value}"`)
  return { value, text: option.textContent.trim() }
}
/** The picker's main frame, made to "load" as a 1920x1080 still. */
async function loadFrame(root: FakeElement): Promise<FakeElement> {
  const img = all(root, (e) => e.tagName === 'IMG' && e.getAttribute('alt') === 'A frame of the video')[0]
  assert.ok(img, 'the frame is shown')
  await act(() => props(img).onLoad({ target: { naturalWidth: 1920, naturalHeight: 1080 } }))
  return img
}

// ---- the tests --------------------------------------------------------------------

test('layout step: with noEngine and frames, the picker makes none of the five layout api calls', async () => {
  const m = await load()
  const spy = spyLayoutApi(m.api)
  try {
    const { root, unmount } = await render(
      m.React.createElement(m.Step.default, { frames: FRAMES, onDone: () => undefined, onClose: () => undefined })
    )
    await loadFrame(root)
    await act(() => props(button(root, 'Split')).onClick())
    await act(() => props(button(root, 'Use this layout')).onClick())
    await unmount()
    assert.deepEqual(spy.calls, { layoutFrameUrl: 0, layoutPeople: 0, layoutSuggest: 0, layoutPanels: 0, layoutSnap: 0 })
  } finally {
    spy.restore()
  }
})

test('layout step: the frames given are the ones shown, with no Moment slider, Find it or Snap', async () => {
  const m = await load()
  const spy = spyLayoutApi(m.api)
  try {
    const { root, unmount } = await render(
      m.React.createElement(m.Step.default, { frames: FRAMES, onDone: () => undefined, onClose: () => undefined })
    )
    const main = await loadFrame(root)
    assert.equal(main.getAttribute('src'), FRAMES[0.3], 'opens on the second still, as the desktop picker does')
    const strip = all(root, (e) => e.getAttribute('aria-label') === 'Frames')[0]
    const thumbs = all(strip, (e) => e.tagName === 'IMG').map((e) => e.getAttribute('src'))
    assert.deepEqual(thumbs, [0.1, 0.3, 0.5, 0.7, 0.9].map((f) => FRAMES[f]))
    await act(() => props(all(strip, (e) => e.tagName === 'BUTTON')[4]).onClick())
    assert.equal(main.getAttribute('src'), FRAMES[0.9], 'a click on a still shows that still')
    await loadFrame(root)
    assert.equal(all(root, (e) => e.getAttribute('type') === 'range').length, 0, 'no Moment slider')
    assert.equal(byText(root, 'button', 'Find it').length, 0)
    assert.equal(byText(root, 'button', 'Snap to the webcam’s border').length, 0)
    assert.ok(!/Checking the face|Face clear|Found automatically/.test(root.textContent))
    assert.equal(all(root, (e) => e.getAttribute('type') === 'checkbox').length, 0, 'no Remember box')
    const boxes = all(root, (e) => e.hasAttribute('data-box')).map((e) => e.getAttribute('data-box'))
    assert.deepEqual(boxes.sort(), ['cam', 'game'])
    await unmount()
  } finally {
    spy.restore()
  }
})

test('layout step: Use this layout gives by "user" and a cam box; Cancel gives nothing', async () => {
  const m = await load()
  const done: unknown[] = []
  let closed = 0
  const { root, unmount } = await render(
    m.React.createElement(m.Step.default, {
      frames: FRAMES,
      onDone: (s: unknown) => done.push(s),
      onClose: () => (closed += 1)
    })
  )
  await loadFrame(root)
  assert.deepEqual(preview(root), { value: 'shorts', text: 'YouTube Shorts preview' }, 'the web picker starts on YouTube Shorts')
  await act(() => props(button(root, 'Cancel')).onClick())
  assert.deepEqual([done.length, closed], [0, 1], 'closing is not choosing')
  await act(() => props(button(root, 'Use this layout')).onClick())
  assert.equal(done.length, 1)
  const s = done[0] as Record<string, unknown>
  assert.equal(s.by, 'user')
  assert.equal(s.preset, 'split')
  assert.equal(s.order, 'cam_top')
  assert.equal(s.safe, 'shorts', "the run keeps clear of YouTube Shorts' buttons and caption")
  assert.ok(Array.isArray(s.cam) && (s.cam as number[]).length === 4, 'a cam box')
  await unmount()
})

test('layout step: a webcam card after Webcam None goes back to the drawn box, never Find it', async () => {
  const m = await load()
  const done: Record<string, unknown>[] = []
  const { root, unmount } = await render(
    m.React.createElement(m.Step.default, {
      frames: FRAMES,
      onDone: (s: unknown) => void done.push(s as Record<string, unknown>),
      onClose: () => undefined
    })
  )
  await loadFrame(root)
  await act(() => props(button(root, 'None')).onClick())
  await act(() => props(button(root, 'Use this layout')).onClick())
  assert.equal(done[0].cam, null, 'None is no webcam')
  const circle = all(root, (e) => e.getAttribute('role') === 'radio' && e.getAttribute('title') === 'Circle facecam')[0]
  assert.ok(circle, 'the Circle facecam card')
  await act(() => props(circle).onClick())
  const draw = button(root, 'Draw it')
  assert.equal(draw.getAttribute('aria-pressed'), 'true', 'Draw it is on')
  await act(() => props(button(root, 'Use this layout')).onClick())
  assert.equal(done[1].preset, 'circle_cam')
  assert.equal(done[1].by, 'user')
  assert.ok(Array.isArray(done[1].cam), 'the webcam is kept, not dropped')
  await unmount()
})

test('layout step: without the new props the picker calls the engine as before', async () => {
  const m = await load()
  const spy = spyLayoutApi(m.api)
  try {
    const { root, unmount } = await render(
      m.React.createElement(m.Editor, {
        source: { path: 'C:/v.mp4' },
        context: 'video',
        settings: { preset: 'split' },
        remember: false,
        onClose: () => undefined,
        onDone: () => undefined
      })
    )
    const main = await loadFrame(root)
    assert.equal(main.getAttribute('src'), 'https://engine.test/sources/frame?at=0.3')
    assert.equal(preview(root).value, 'tiktok', "the desktop picker keeps its own default preview")
    assert.equal(spy.calls.layoutPeople, 1)
    assert.equal(spy.calls.layoutSuggest, 1)
    assert.ok(spy.calls.layoutFrameUrl >= 6, 'the frame and the five stills')
    assert.equal(all(root, (e) => e.getAttribute('type') === 'range').length, 1, 'the Moment slider')
    assert.equal(byText(root, 'button', 'Find it').length, 1)
    assert.equal(byText(root, 'button', 'Snap to the webcam’s border').length, 1)
    assert.equal(all(root, (e) => e.getAttribute('type') === 'checkbox').length, 1, 'the Remember box')
    assert.equal(all(root, (e) => e.hasAttribute('data-box')).length, 0, 'no data-box on the desktop')
    await act(() => props(button(root, 'Snap to the webcam’s border')).onClick())
    assert.equal(spy.calls.layoutSnap, 1)
    await unmount()
  } finally {
    spy.restore()
  }
})

test('layout step: a file Chrome cannot decode gives no frames', async () => {
  const m = await load()
  // The stand-in <video> never loads, so the grab gives up at its timeout.
  const got = await m.Step.grabFrames(new Blob([new Uint8Array([0, 1, 2])], { type: 'video/mp4' }), 30)
  assert.equal(got, null)
  assert.deepEqual(m.Step.BLURRED, { preset: 'blurred', cam: null, by: 'user' })
})

test('layout step: (the stand-in DOM is taken away again)', () => {
  removeDom()
  assert.equal(typeof (globalThis as Record<string, unknown>).document, 'undefined')
})
