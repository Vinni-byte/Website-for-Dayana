import { Editor } from '@tiptap/core'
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
  })],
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
