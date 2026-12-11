namespace SourceWindow {
  type DisplayLookup = { destination: string } & (
    { state: "loading" } | { state: "ready"; mode: KodiDisplayMode; checkedAt: number } | { state: "error"; message: string }
  )

  const CHROME_SHARING_BAR_DIP = 57

  const KODI_DISPLAY_MAX_AGE_MS = 10_000

  const INVALID_SOURCE_URL = "Enter an HTTP or HTTPS URL."

  let opening = false
  let openedWindow: WindowCapture | undefined
  let displayLookup: DisplayLookup | undefined
  let lastOpenedKodiMode: KodiDisplayMode | undefined

  export function sourceChanged() {
    openedWindow = undefined
    enableControls()
  }

  function usesKodiDisplay(): boolean {
    return controls["source-new"].checked && controls["match-kodi-display"].checked
  }

  function currentDisplayLookup(): DisplayLookup | undefined {
    if (displayLookup?.destination === destinationKey(kodiDestination())) return displayLookup
  }

  export async function loadKodiDisplay() {
    const address = kodiDestination()
    if (!settings || !usesKodiDisplay() || !validDestination(address)) {
      displayLookup = undefined
      enableControls()
      return
    }
    if (currentDisplayLookup()) return

    const pending: DisplayLookup = { destination: destinationKey(address), state: "loading" }
    displayLookup = pending
    enableControls()
    let result: DisplayLookup
    try {
      const mode = await Server.readJson<KodiDisplayMode>("/api/kodi-display", "POST", JSON.stringify(address))
      result = { destination: pending.destination, state: "ready", mode, checkedAt: performance.now() }
    } catch (error) {
      result = { destination: pending.destination, state: "error", message: errorMessage(error) }
    }
    if (displayLookup !== pending) return
    displayLookup = result
    enableControls()
  }

  function displayStatus(lookup: DisplayLookup | undefined): string {
    if (lookup?.state === "ready") {
      const rate = Number(lookup.mode.fps.toFixed(2))
      return "Kodi display: " + resolution(lookup.mode) + " at " + rate + " Hz"
    }
    if (lookup?.state === "error") return lookup.message
    if (!validDestination(kodiDestination())) return "Enter a local Kodi IPv4 address and TCP port."
    return lookup?.state === "loading" ? "Reading Kodi display mode…" : "Waiting for Kodi display mode…"
  }

  export function renderDisplayControls() {
    const automatic = usesKodiDisplay()
    const lookup = currentDisplayLookup()
    controls["kodi-display-fields"].hidden = !controls["source-new"].checked
    controls["kodi-display-mode"].hidden = !automatic
    controls["kodi-display-mode"].textContent = automatic ? displayStatus(lookup) : ""
    controls["retry-kodi-display"].hidden = !automatic || lookup?.state !== "error"
    for (const id of [...CAPTURE_SIZE_FIELDS, "fps"] as const) controls[id].disabled = automatic
  }

  export function requestedWindow(): WindowCapture | undefined {
    if (!usesKodiDisplay()) return { source: "manual", size: captureSize() }
    const lookup = currentDisplayLookup()
    if (lookup?.state === "ready") return { source: "kodi", size: lookup.mode }
  }

  export function matchingWindow(): WindowCapture | undefined {
    const requested = requestedWindow()
    if (!openedWindow || !requested || openedWindow.source !== requested.source) return
    if (requested.source === "kodi") {
      if (openedWindow.size === requested.size) return openedWindow
    } else if (TabVideo.sameFrameSize(openedWindow.size, requested.size)) return openedWindow
  }

  export async function openSourceWindow() {
    if (!settings || opening || Capture.busy() || !controls["source-new"].checked) return
    let requested = requestedWindow()
    if (!requested) return
    const lookup = currentDisplayLookup()
    const refresh = requested.source === "kodi" && lookup?.state === "ready" &&
      (lastOpenedKodiMode === requested.size || performance.now() - lookup.checkedAt >= KODI_DISPLAY_MAX_AGE_MS)
    if (refresh) {
      const destination = destinationKey(kodiDestination())
      displayLookup = undefined
      await loadKodiDisplay()
      if (!usesKodiDisplay() || destinationKey(kodiDestination()) !== destination) return
      requested = requestedWindow()
      if (!requested) return
    }
    sourceChanged()
    if (requested.source === "manual" && !validateFields(CAPTURE_SIZE_FIELDS)) return
    opening = true
    enableControls()
    try {
      const address = controls["window-url"].value.trim()
      const url = address ? sourceUrl(address) : undefined
      const { size } = requested
      const { availLeft, availTop } = window.screen as Screen & { availLeft: number; availTop: number }
      const point = JSON.stringify({ x: availLeft + 1, y: availTop + 1 })
      const { scale } = await Server.readJson<{ scale: number }>("/api/display-scale", "POST", point)
      const { width, height } = popupSize(size, scale)
      if (refresh && navigator.userActivation?.isActive === false) {
        show("Kodi display mode is ready. Click Open Window.")
        return
      }
      const popup = window.open("about:blank", "_blank", `popup,width=${width},height=${height}`)
      if (!popup) throw new Error("Chrome blocked the pop-up. Allow pop-ups for Tab to Kodi and try again.")
      popup.opener = null
      if (url) popup.location.replace(url.href)
      else showPopupAddressField(popup)
      openedWindow = requested
      if (requested.source === "kodi") lastOpenedKodiMode = requested.size
      show(url ? "Window opened. Click Start and choose its tab under Chrome Tab." :
        "Window opened. Enter an address there, then click Start and choose its tab under Chrome Tab.")
    } catch (error) {
      show(errorMessage(error), "error")
    } finally {
      opening = false
      enableControls()
    }
  }

  function popupSize(size: FrameSize, scale: number): FrameSize {
    const width = Math.round(size.width / scale)
    const height = Math.round(size.height / scale)
    const pixels = { width: Math.round(width * scale), height: Math.round(height * scale) }
    if (!TabVideo.sameFrameSize(pixels, size)) {
      throw new Error("This display cannot match " + resolution(size) +
        ". Use " + resolution(pixels) + " in manual capture settings.")
    }
    return { width, height: height + CHROME_SHARING_BAR_DIP }
  }

  function showPopupAddressField(popup: Window) {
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
        popup.location.replace(sourceUrl(input.value.trim()).href)
      } catch {
        input.setCustomValidity(INVALID_SOURCE_URL)
        input.reportValidity()
      }
    })
    page.body.append(form)
    input.focus()
  }

  export function sourceUrl(value: string): URL {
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
  export function isOpening() {
    return opening
  }

  export function retryLookup() {
    if (currentDisplayLookup()?.state !== "error") return
    displayLookup = undefined
    void loadKodiDisplay()
  }
}
