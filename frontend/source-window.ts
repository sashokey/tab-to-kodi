type SourceSelection =
  | { source: "existing" }
  | { source: "manual"; size: FrameSize }
  | { source: "kodi"; destination: KodiDestination; valid: boolean }

type SourceView = {
  selection(): SourceSelection
  address(): string
  validateSize(): boolean
  changed(): void
  show(message: string, tone?: string): void
}

function createSourceWindow(view: SourceView) {
  const CHROME_SHARING_BAR_DIP = 57
  const display = new KodiDisplay(view.changed)

  let opening = false
  let openedWindow: WindowCapture | undefined
  let lastOpenedKodiMode: KodiDisplayMode | undefined

  function sourceChanged() {
    openedWindow = undefined
    view.changed()
  }

  function currentDisplay() {
    const selection = view.selection()
    if (selection.source === "kodi") return display.current(selection.destination)
  }

  async function loadKodiDisplay() {
    const selection = view.selection()
    if (selection.source !== "kodi" || !selection.valid) {
      display.reset()
      view.changed()
      return
    }
    await display.load(selection.destination)
  }

  function requestedWindow(): WindowCapture | undefined {
    const selection = view.selection()
    if (selection.source === "manual") return selection
    if (selection.source !== "kodi") return
    const lookup = display.current(selection.destination)
    if (lookup?.state === "ready") return { source: "kodi", size: lookup.size, checkedAt: lookup.checkedAt }
  }

  function matchingWindow(): WindowCapture | undefined {
    const requested = requestedWindow()
    if (!openedWindow || !requested || openedWindow.source !== requested.source) return
    if (requested.source === "kodi") {
      if (openedWindow.size === requested.size) return openedWindow
    } else if (TabVideo.sameFrameSize(openedWindow.size, requested.size)) return openedWindow
  }

  async function openSourceWindow() {
    if (opening) return
    let requested = requestedWindow()
    if (!requested) return
    const refresh = requested.source === "kodi" && display.needsRefresh(requested, lastOpenedKodiMode)
    if (refresh) {
      const destination = currentDisplay()?.destination
      display.reset()
      await loadKodiDisplay()
      if (currentDisplay()?.destination !== destination) return
      requested = requestedWindow()
      if (!requested) return
    }
    sourceChanged()
    if (requested.source === "manual" && !view.validateSize()) return
    opening = true
    view.changed()
    try {
      const address = view.address()
      const url = address ? SourceAddress.parse(address) : undefined
      const { size } = requested
      const { availLeft, availTop } = window.screen as Screen & { availLeft: number; availTop: number }
      const point = JSON.stringify({ x: availLeft + 1, y: availTop + 1 })
      const { scale } = await Server.readJson("/api/display-scale", Responses.scale, "POST", point)
      const { width, height } = popupSize(size, scale)
      if (refresh && navigator.userActivation?.isActive === false) {
        view.show("Kodi display mode is ready. Click Open Window.")
        return
      }
      const popup = window.open("about:blank", "_blank", `popup,width=${width},height=${height}`)
      if (!popup) throw new Error("Chrome blocked the pop-up. Allow pop-ups for Tab to Kodi and try again.")
      popup.opener = null
      if (url) popup.location.replace(url.href)
      else SourceAddress.showField(popup)
      openedWindow = requested
      if (requested.source === "kodi") lastOpenedKodiMode = requested.size
      view.show(url ? "Window opened. Click Start and choose its tab under Chrome Tab." :
        "Window opened. Enter an address there, then click Start and choose its tab under Chrome Tab.")
    } catch (error) {
      view.show(errorMessage(error), "error")
    } finally {
      opening = false
      view.changed()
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

  function isOpening() {
    return opening
  }

  function retryLookup() {
    if (currentDisplay()?.state !== "error") return
    display.reset()
    void loadKodiDisplay()
  }

  return { sourceChanged, currentDisplay, loadKodiDisplay, requestedWindow, matchingWindow, openSourceWindow, isOpening, retryLookup }
}
