type DisplayLookup = { destination: string } & (
  { state: "loading" } | ({ state: "ready" } & TimedDisplay) | { state: "error"; message: string }
)

function destinationKey({ kodiHost, kodiPort }: KodiDestination): string {
  return kodiHost + ":" + kodiPort
}

class KodiDisplay {
  private static readonly maxAgeMs = 10_000
  private lookup?: DisplayLookup

  constructor(private readonly changed: () => void) {}

  current(address: KodiDestination) {
    if (this.lookup?.destination === destinationKey(address)) return this.lookup
  }

  reset() {
    this.lookup = undefined
  }

  needsRefresh({ size, checkedAt }: TimedDisplay, lastOpened?: KodiDisplayMode) {
    return size === lastOpened || performance.now() - checkedAt >= KodiDisplay.maxAgeMs
  }

  async load(address: KodiDestination) {
    if (this.current(address)) return
    const destination = destinationKey(address)
    const pending: DisplayLookup = { destination, state: "loading" }
    this.lookup = pending
    this.changed()
    let result: DisplayLookup
    try {
      const size = await Server.readJson("/api/kodi-display", Responses.display, "POST", JSON.stringify(address))
      result = { destination, state: "ready", size, checkedAt: performance.now() }
    } catch (error) {
      result = { destination, state: "error", message: errorMessage(error) }
    }
    if (this.lookup !== pending) return
    this.lookup = result
    this.changed()
  }
}
