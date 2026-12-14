(() => {
  const preference = window.matchMedia('(prefers-reduced-motion: reduce)')
  if (preference.matches || !('IntersectionObserver' in window) || !Element.prototype.animate) return

  const observer = new IntersectionObserver(entries => {
    for (const entry of entries) {
      if (!entry.isIntersecting) continue
      observer.unobserve(entry.target)
      if (!preference.matches && !entry.target.contains(document.activeElement)) {
        entry.target.animate([{ opacity: 0.88 }, { opacity: 1 }], {
          duration: 240,
          easing: 'ease-out',
        })
      }
    }
  }, { threshold: 0.1 })

  for (const section of document.querySelectorAll('[data-scroll-entrance]')) {
    if (section.getBoundingClientRect().top >= window.innerHeight) observer.observe(section)
  }
})()
