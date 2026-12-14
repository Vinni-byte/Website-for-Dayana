(() => {
  const selector = document.querySelector('#journal-code')
  const writingAreas = document.querySelectorAll('[data-journal-writing]')

  function updateDirection() {
    const option = selector.selectedOptions[0]
    for (const area of writingAreas) {
      area.lang = option.lang || 'en'
      area.dir = option.dir || 'ltr'
    }
  }

  selector.addEventListener('change', updateDirection)
  window.addEventListener('pageshow', updateDirection)
  updateDirection()
})()
