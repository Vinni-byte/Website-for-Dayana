(() => {
  function upload(form, file, onProgress) {
    return new Promise((resolve, reject) => {
      const data = new FormData()
      data.append('csrf_token', form.elements.csrf_token.value)
      data.append('image', file)
      const xhr = new XMLHttpRequest()
      xhr.open('POST', form.action)
      xhr.responseType = 'json'
      xhr.upload.onprogress = event => {
        if (event.lengthComputable) onProgress(100 * event.loaded / event.total)
      }
      xhr.onload = () => {
        if (xhr.status === 201 && xhr.response?.id) resolve(xhr.response)
        else reject(new Error(xhr.response?.error || 'Upload failed. If your session ended, sign in again.'))
      }
      xhr.onerror = () => reject(new Error('The connection was interrupted. Try again.'))
      xhr.send(data)
    })
  }

  for (const form of document.querySelectorAll('[data-media-upload]')) {
    form.addEventListener('submit', async event => {
      event.preventDefault()
      const files = Array.from(form.elements.image.files)
      if (!files.length) return
      const button = form.querySelector('button[type="submit"]')
      const progress = form.querySelector('progress')
      const status = form.querySelector('[data-upload-status]')
      const errors = []
      const uploaded = []
      button.disabled = true
      progress.hidden = false
      for (const [index, file] of files.entries()) {
        status.textContent = `Uploading ${index + 1} of ${files.length}…`
        progress.value = 0
        try {
          uploaded.push(await upload(form, file, percent => {
            progress.value = percent
            if (percent >= 100) status.textContent = 'Optimizing image…'
          }))
        } catch (error) {
          errors.push(`${file.name}: ${error.message}`)
        }
      }
      button.disabled = false
      progress.hidden = true
      form.reset()
      status.textContent = [uploaded.length ? `${uploaded.length} image(s) uploaded.` : '', ...errors].filter(Boolean).join(' ')
      if (uploaded.length) {
        form.dispatchEvent(new CustomEvent('studio:uploaded', { bubbles: true, detail: uploaded }))
        if (!form.closest('dialog')) {
          const refresh = document.createElement('a')
          refresh.href = location.pathname
          refresh.textContent = 'Refresh library'
          status.append(' ', refresh)
        }
      }
    })
  }
})()
