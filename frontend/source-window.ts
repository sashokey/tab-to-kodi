namespace SourceWindow {
  const CHROME_SHARING_BAR_DIP = 57
  const display = new KodiDisplay(enableControls)

  let opening = false
  let openedWindow: WindowCapture | undefined
  let lastOpenedKodiMode: KodiDisplayMode | undefined

  export function sourceChanged() {
    openedWindow = undefined
    enableControls()
  }

  function usesKodiDisplay(): boolean {
    return controls["source-new"].checked && controls["match-kodi-display"].checked
  }

  export async function loadKodiDisplay() {
    const address = kodiDestination()
    if (!settings || !usesKodiDisplay() || !validDestination(address)) {
      display.reset()
      enableControls()
      return
    }
    await display.load(address)
  }

  function displayStatus(lookup: DisplayLookup | undefined): string {
    if (lookup?.state === "ready") {
      const rate = Number(lookup.size.fps.toFixed(2))
      return "Kodi display: " + resolution(lookup.size) + " at " + rate + " Hz"
    }
    if (lookup?.state === "error") return lookup.message
    if (!validDestination(kodiDestination())) return "Enter a local Kodi IPv4 address and TCP port."
    return lookup?.state === "loading" ? "Reading Kodi display mode…" : "Waiting for Kodi display mode…"
  }

  export function renderDisplayControls() {
    const automatic = usesKodiDisplay()
    const lookup = display.current(kodiDestination())
    controls["kodi-display-fields"].hidden = !controls["source-new"].checked
    controls["kodi-display-mode"].hidden = !automatic
    controls["kodi-display-mode"].textContent = automatic ? displayStatus(lookup) : ""
    controls["retry-kodi-display"].hidden = !automatic || lookup?.state !== "error"
    for (const id of [...CAPTURE_SIZE_FIELDS, "fps"] as const) controls[id].disabled = automatic
  }

  export function requestedWindow(): WindowCapture | undefined {
    if (!usesKodiDisplay()) return { source: "manual", size: captureSize() }
    const lookup = display.current(kodiDestination())
    if (lookup?.state === "ready") return { source: "kodi", size: lookup.size, checkedAt: lookup.checkedAt }
  }

  export function matchingWindow(): WindowCapture | undefined {
    const requested = requestedWindow()
    if (!openedWindow || !requested || openedWindow.source !== requested.source) return
    if (requested.source === "kodi") {
      if (openedWindow.size === requested.size) return openedWindow
    } else if (TabVideo.sameFrameSize(openedWindow.size, requested.size)) return openedWindow
  }

  export async function openSourceWindow() {
    if (!settings || opening || !controls["source-new"].checked) return
    let requested = requestedWindow()
    if (!requested) return
    const refresh = requested.source === "kodi" && display.needsRefresh(requested, lastOpenedKodiMode)
    if (refresh) {
      const destination = destinationKey(kodiDestination())
      display.reset()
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
      const url = address ? SourceAddress.parse(address) : undefined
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
      else SourceAddress.showField(popup)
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

  export function isOpening() {
    return opening
  }

  export function retryLookup() {
    if (display.current(kodiDestination())?.state !== "error") return
    display.reset()
    void loadKodiDisplay()
  }
}
