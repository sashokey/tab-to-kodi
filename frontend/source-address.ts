namespace SourceAddress {
  const INVALID_SOURCE_URL = "Enter an HTTP or HTTPS URL."

  export function showField(popup: Window) {
    const page = popup.document
    page.title = "Tab to Kodi"
    page.documentElement.style.colorScheme = "light dark"
    const form = page.createElement("form")
    form.innerHTML = '<label>URL <input name="url" type="text" inputmode="url" required></label> <button>Open</button>'
    const input = form.elements.namedItem("url") as HTMLInputElement
    input.addEventListener("input", () => input.setCustomValidity(""))
    form.addEventListener("submit", event => {
      event.preventDefault()
      try {
        popup.location.replace(parse(input.value.trim()).href)
      } catch {
        input.setCustomValidity(INVALID_SOURCE_URL)
        input.reportValidity()
      }
    })
    page.body.append(form)
    input.focus()
  }

  export function parse(value: string): URL {
    const scheme = value.match(/^[a-z][a-z\d+.-]*:/i)?.[0].toLowerCase()
    const hasPort = /^[^:/?#]+:\d+(?:[/?#]|$)/.test(value)
    const hasScheme = scheme === "http:" || scheme === "https:" || (scheme !== undefined && !hasPort)
    try {
      const url = new URL(hasScheme ? value : "https://" + value.replace(/^\/\//, ""))
      if (url.protocol === "https:" || url.protocol === "http:") return url
    } catch {
      throw new Error(INVALID_SOURCE_URL)
    }
    throw new Error(INVALID_SOURCE_URL)
  }
}
