(() => {
  const component = document.querySelector('[data-search-history]')
  if (!component) return

  const form = component.closest('form')
  const input = form.elements.q
  const panel = component.querySelector('.search-history-panel')
  const list = panel.querySelector('[data-history-items]')
  const clear = panel.querySelector('[data-clear-history]')
  const key = 'dayana:recent-searches:' + component.dataset.searchHistory
  const limit = 5
  const identity = term => term.normalize('NFC').toLocaleLowerCase(panel.lang)

  function readHistory() {
    try {
      const entries = JSON.parse(localStorage.getItem(key) || '[]')
      if (!Array.isArray(entries)) return []
      const valid = []
      const seen = new Set()
      for (const entry of entries) {
        if (typeof entry !== 'string') continue
        const term = entry.trim()
        if (!term || term.length > input.maxLength || seen.has(identity(term))) continue
        valid.push(term)
        seen.add(identity(term))
        if (valid.length === limit) break
      }
      return valid
    } catch {
      return []
    }
  }

  function storeHistory(terms) {
    try {
      if (terms.length) localStorage.setItem(key, JSON.stringify(terms))
      else localStorage.removeItem(key)
      return true
    } catch {
      return false
    }
  }

  function close() {
    panel.hidden = true
  }

  function render(terms) {
    list.replaceChildren()
    for (const term of terms) {
      const row = document.createElement('li')
      const use = document.createElement('button')
      use.type = 'button'
      use.className = 'history-term'
      const icon = document.createElement('span')
      icon.className = 'history-clock'
      icon.setAttribute('aria-hidden', 'true')
      const label = document.createElement('bdi')
      label.textContent = term
      use.append(icon, label)
      use.addEventListener('click', () => {
        input.value = term
        form.requestSubmit()
      })
      const remove = document.createElement('button')
      remove.type = 'button'
      remove.className = 'history-remove'
      remove.textContent = '×'
      remove.setAttribute('aria-label', panel.dataset.removeLabel + ' ' + term)
      remove.addEventListener('click', () => {
        const index = [...list.children].indexOf(row)
        const remaining = readHistory().filter(item => identity(item) !== identity(term))
        if (!storeHistory(remaining)) {
          input.focus()
          close()
          return
        }
        if (!remaining.length) input.focus()
        render(remaining)
        list.children[Math.min(index, remaining.length - 1)]?.querySelector('.history-remove').focus()
      })
      row.append(use, remove)
      list.append(row)
    }
    panel.hidden = !terms.length
  }

  input.addEventListener('focus', () => render(readHistory()))
  input.addEventListener('click', () => {
    if (panel.hidden) render(readHistory())
  })
  form.addEventListener('submit', () => {
    const term = input.value.trim()
    if (term && term.length <= input.maxLength) {
      const prior = readHistory().filter(item => identity(item) !== identity(term))
      storeHistory([term, ...prior].slice(0, limit))
    }
    close()
  })
  clear.addEventListener('click', () => {
    storeHistory([])
    input.focus()
    close()
  })
  document.addEventListener('pointerdown', event => {
    if (!component.contains(event.target)) close()
  })
  component.addEventListener('focusout', event => {
    if (!component.contains(event.relatedTarget)) close()
  })
  component.addEventListener('keydown', event => {
    if (event.key === 'Escape' && !panel.hidden) {
      event.preventDefault()
      input.focus()
      close()
      return
    }
    if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return
    if (panel.hidden && event.target === input) render(readHistory())
    if (panel.hidden || (event.target !== input && !panel.contains(event.target))) return
    const buttons = [...list.querySelectorAll('.history-term')]
    if (!buttons.length) return
    event.preventDefault()
    const active = event.target.closest('li')?.querySelector('.history-term')
    const index = buttons.indexOf(active)
    const next = index < 0 ? (event.key === 'ArrowDown' ? 0 : buttons.length - 1)
      : (index + (event.key === 'ArrowDown' ? 1 : -1) + buttons.length) % buttons.length
    buttons[next].focus()
  })
})()
