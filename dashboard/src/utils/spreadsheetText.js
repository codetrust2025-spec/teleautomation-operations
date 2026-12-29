// Keep user-provided text literal when opened in a spreadsheet.
export function spreadsheetText(value) {
  const text = String(value ?? '')
  if (typeof value === 'string' && (/^[\s\uFEFF]*[=+\-@]/u.test(text) || /^[\t\r\n]/u.test(text))) {
    return "'" + text
  }
  return text
}
