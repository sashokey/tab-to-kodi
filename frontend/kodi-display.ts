type DisplayLookup = { destination: string } & (
  { state: "loading" } | { state: "ready"; mode: KodiDisplayMode; checkedAt: number } | { state: "error"; message: string }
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

  needsRefresh(mode: KodiDisplayMode, lastOpened?: KodiDisplayMode) {
    return mode === lastOpened || this.lookup?.state !== "ready" ||
      performance.now() - this.lookup.checkedAt >= KodiDisplay.maxAgeMs
  }

  async load(address: KodiDestination) {
    if (this.current(address)) return
    const destination = destinationKey(address)
    const pending: DisplayLookup = { destination, state: "loading" }
    this.lookup = pending
    this.changed()
    let result: DisplayLookup
    try {
      const mode = await Server.readJson<KodiDisplayMode>("/api/kodi-display", "POST", JSON.stringify(address))
      result = { destination, state: "ready", mode, checkedAt: performance.now() }
    } catch (error) {
      result = { destination, state: "error", message: errorMessage(error) }
    }
    if (this.lookup !== pending) return
    this.lookup = result
    this.changed()
  }
}
