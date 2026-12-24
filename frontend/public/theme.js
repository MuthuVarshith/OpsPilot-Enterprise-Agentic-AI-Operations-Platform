// Runs before the first paint, so the page does not flash in the wrong theme.
const saved = localStorage.getItem('opspilot-theme')
const dark = saved ? saved === 'dark' : matchMedia('(prefers-color-scheme: dark)').matches
document.documentElement.classList.toggle('dark', dark)
