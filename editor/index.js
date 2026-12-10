import { Editor, Node as TiptapNode } from '@tiptap/core'
import StarterKit from '@tiptap/starter-kit'

const form = document.querySelector('[data-editor-form]')
const field = form.elements.document
const toolbar = form.querySelector('.writing-toolbar')
const dialog = form.querySelector('[data-link-dialog]')
const linkField = dialog.querySelector('#link-url')
const linkError = dialog.querySelector('[data-link-error]')
const status = form.querySelector('[data-save-status]')
let dirty = false
let submitting = false

function changed() {
  dirty = true
  status.textContent = 'Unsaved changes'
}

function refreshToolbar(editor) {
  for (const button of toolbar.querySelectorAll('button[data-command]')) {
    const command = button.dataset.command
    const active = command.startsWith('heading')
      ? editor.isActive('heading', { level: Number(command.at(-1)) })
      : editor.isActive(command)
    button.setAttribute('aria-pressed', String(active))
  }
}

const mediaUrl = id => /^[a-f0-9]{32}$/.test(id) ? form.dataset.mediaUrl.replace('ASSET_ID', id) : null

const MediaImage = TiptapNode.create({
  name: 'mediaImage',
  group: 'block',
  atom: true,
  addAttributes() {
    return { mediaId: { default: '' }, alt: { default: '' }, caption: { default: '' } }
  },
  renderHTML({ node }) {
    const { mediaId, alt, caption } = node.attrs
    const src = mediaUrl(mediaId)
    if (!src) return ['figure', {}, 'Image unavailable']
    const image = ['img', { src, alt }]
    return caption ? ['figure', {}, image, ['figcaption', {}, caption]] : ['figure', {}, image]
  },
})

const editor = new Editor({
  element: form.querySelector('[data-writing-area]'),
  extensions: [StarterKit.configure({
    heading: { levels: [2, 3] },
    code: false,
    codeBlock: false,
    horizontalRule: false,
    strike: false,
    underline: false,
    link: { openOnClick: false, protocols: ['http', 'https'], autolink: false, linkOnPaste: false },
  }), MediaImage],
  content: JSON.parse(field.value),
  editorProps: { attributes: {
    'aria-labelledby': 'writing-label',
    'aria-multiline': 'true',
    role: 'textbox',
    class: 'visual-writing',
  } },
  onUpdate({ editor }) {
    field.value = JSON.stringify(editor.getJSON())
    changed()
  },
  onTransaction({ editor }) { refreshToolbar(editor) },
})

const commands = {
  heading2: chain => chain.toggleHeading({ level: 2 }).run(),
  heading3: chain => chain.toggleHeading({ level: 3 }).run(),
  bold: chain => chain.toggleBold().run(),
  italic: chain => chain.toggleItalic().run(),
  bulletList: chain => chain.toggleBulletList().run(),
  orderedList: chain => chain.toggleOrderedList().run(),
  blockquote: chain => chain.toggleBlockquote().run(),
}

let linkSelection
toolbar.addEventListener('click', event => {
  const button = event.target.closest('button[data-command]')
  if (!button) return
  const command = button.dataset.command
  if (command === 'link') {
    linkSelection = editor.state.selection
    linkError.hidden = true
    linkField.value = editor.getAttributes('link').href || ''
    dialog.showModal()
    linkField.focus()
  } else {
    commands[command](editor.chain().focus())
  }
})

dialog.querySelector('[data-link-save]').addEventListener('click', () => {
  const value = linkField.value.trim()
  let url
  try { url = new URL(value) } catch { /* The field error below explains the expected format. */ }
  if (!url || !['https:', 'http:'].includes(url.protocol) || url.username || url.password) {
    linkError.hidden = false
    linkField.focus()
    return
  }
  dialog.close()
  const chain = editor.chain().focus().setTextSelection({ from: linkSelection.from, to: linkSelection.to })
  if (linkSelection.empty && !editor.isActive('link')) {
    chain.insertContent({ type: 'text', text: url.href, marks: [{ type: 'link', attrs: { href: url.href } }] }).run()
  } else {
    chain.extendMarkRange('link').setLink({ href: url.href }).run()
  }
})
dialog.querySelector('[data-link-remove]').addEventListener('click', () => {
  dialog.close()
  editor.chain().focus().setTextSelection({ from: linkSelection.from, to: linkSelection.to })
    .extendMarkRange('link').unsetLink().run()
})
dialog.querySelector('[data-link-cancel]').addEventListener('click', () => dialog.close())
linkField.addEventListener('keydown', event => {
  if (event.key === 'Enter') {
    event.preventDefault()
    dialog.querySelector('[data-link-save]').click()
  }
})

const picker = document.querySelector('[data-media-picker]')
const grid = picker.querySelector('[data-picker-grid]')
const pickerStatus = picker.querySelector('[data-picker-status]')
const selectionFields = picker.querySelector('[data-media-selection]')
const searchForm = picker.querySelector('[data-media-search]')
let pickerMode
let imageSelection
let chosenAsset
let replaceInline
let searchGeneration = 0

function chooseAsset(asset) {
  chosenAsset = asset
  const existing = pickerMode === 'cover'
    ? { mediaId: form.elements.cover_id.value, alt: form.elements.cover_alt.value, caption: form.elements.cover_caption.value }
    : replaceInline?.attrs
  const details = existing?.mediaId === asset.id ? existing : asset
  selectionFields.querySelector('[name="alt"]').value = details.alt
  selectionFields.querySelector('[name="caption"]').value = details.caption
  selectionFields.hidden = false
  for (const tile of grid.querySelectorAll('button')) {
    tile.setAttribute('aria-pressed', String(tile.dataset.assetId === asset.id))
  }
}

async function loadLibrary(selectAsset) {
  const generation = ++searchGeneration
  grid.replaceChildren()
  pickerStatus.textContent = 'Loading images…'
  try {
    const url = new URL(picker.dataset.searchUrl, location.origin)
    url.searchParams.set('q', searchForm.elements.q.value)
    const result = await fetch(url, { cache: 'no-store' })
    if (!result.ok || result.redirected) throw new Error()
    const assets = await result.json()
    if (generation !== searchGeneration) return
    for (const asset of assets) {
      const tile = document.createElement('button')
      tile.type = 'button'
      tile.dataset.assetId = asset.id
      tile.setAttribute('aria-pressed', String(chosenAsset?.id === asset.id))
      const image = document.createElement('img')
      image.src = asset.thumb
      image.alt = ''
      const name = document.createElement('span')
      name.textContent = asset.name
      tile.append(image, name)
      tile.addEventListener('click', () => chooseAsset(asset))
      grid.append(tile)
    }
    pickerStatus.textContent = assets.length ? '' : 'No images found. Try a different search or upload a photo.'
    if (selectAsset) chooseAsset(selectAsset)
  } catch {
    if (generation === searchGeneration) pickerStatus.textContent = 'Could not load the library. Try again or sign back in.'
  }
}

for (const button of form.querySelectorAll('[data-media-open]')) {
  button.addEventListener('click', () => {
    pickerMode = button.dataset.mediaOpen
    imageSelection = editor.state.selection
    replaceInline = imageSelection.node?.type.name === 'mediaImage' ? imageSelection.node : null
    chosenAsset = null
    selectionFields.hidden = true
    searchForm.reset()
    picker.showModal()
    loadLibrary()
  })
}
picker.querySelector('[data-media-close]').addEventListener('click', () => picker.close())
searchForm.addEventListener('submit', event => { event.preventDefault(); loadLibrary() })
picker.addEventListener('studio:uploaded', event => {
  searchForm.reset()
  loadLibrary(event.detail.at(-1))
})

const coverPreview = form.querySelector('[data-cover-preview]')
const removeCover = form.querySelector('[data-cover-remove]')
function setCover(asset) {
  form.elements.cover_id.value = asset?.id || ''
  form.elements.cover_alt.value = asset?.alt || ''
  form.elements.cover_caption.value = asset?.caption || ''
  const image = coverPreview.querySelector('img')
  if (asset) image.src = asset.thumb
  else image.removeAttribute('src')
  coverPreview.hidden = !asset
  removeCover.hidden = !asset
  changed()
}

removeCover.addEventListener('click', () => setCover(null))
picker.querySelector('[data-media-apply]').addEventListener('click', () => {
  if (!chosenAsset) return
  const asset = {
    ...chosenAsset,
    alt: selectionFields.querySelector('[name="alt"]').value,
    caption: selectionFields.querySelector('[name="caption"]').value,
  }
  picker.close()
  if (pickerMode === 'cover') setCover(asset)
  else {
    const image = { type: 'mediaImage', attrs: { mediaId: asset.id, alt: asset.alt, caption: asset.caption } }
    editor.chain().focus().insertContentAt(
      { from: imageSelection.from, to: imageSelection.to }, image
    ).run()
  }
})

form.addEventListener('input', event => {
  if (!dialog.contains(event.target) && !editor.view.dom.contains(event.target)) changed()
})
form.addEventListener('submit', event => {
  if (submitting || form.hasAttribute('data-conflict')) {
    event.preventDefault()
    return
  }
  if (!event.submitter) {
    event.preventDefault()
    return
  }
  field.value = JSON.stringify(editor.getJSON())
  submitting = true
  status.textContent = {
    save: 'Saving draft…', preview: 'Saving and opening preview…', publish: 'Publishing…',
  }[event.submitter.value]
})
function confirmNavigation(event) {
  if (!dirty || submitting) return
  if (window.confirm('You have unsaved changes. Leave this editor?')) {
    submitting = true
  } else {
    event.preventDefault()
  }
}

document.addEventListener('click', event => {
  const link = event.target.closest('a[href]')
  if (link && !event.defaultPrevented && !link.target && !link.download
      && !event.ctrlKey && !event.metaKey && !event.shiftKey && !event.altKey) {
    confirmNavigation(event)
  }
})
document.addEventListener('submit', event => {
  if (event.target !== form && !event.defaultPrevented) confirmNavigation(event)
})
if (form.hasAttribute('data-conflict')) dirty = true

window.addEventListener('pageshow', () => { submitting = false })
window.addEventListener('beforeunload', event => {
  if (dirty && !submitting) {
    event.preventDefault()
    event.returnValue = ''
  }
})

toolbar.hidden = false
form.querySelector('[data-editor-fallback]').hidden = true
if (!form.hasAttribute('data-conflict')) {
  for (const button of form.querySelectorAll('button[type="submit"]')) button.disabled = false
}
