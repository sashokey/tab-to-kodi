type PlaybackMonitor = { polling: boolean; timer?: number }

class KodiPlayback {
  private monitor?: PlaybackMonitor
  private ready = false
  private attempted = false
  private connecting = false
  private closed = false

  constructor(private readonly path: string, private readonly changed: () => void) {}

  get canOpen() { return this.ready && !this.connecting && !this.closed }

  async updateReady(ready: boolean) {
    this.ready = ready
    if (ready && !this.attempted) await this.open()
  }

  close() {
    this.closed = true
    this.stopMonitoring()
  }

  private stopMonitoring() {
    clearInterval(this.monitor?.timer)
    this.monitor = undefined
  }

  private async refresh(monitor: PlaybackMonitor) {
    if (this.monitor !== monitor || monitor.polling) return
    monitor.polling = true
    let playback: Playback | null
    try {
      playback = (await Server.readJson<{ playback: Playback | null }>(this.path + "/kodi")).playback
    } catch {
      playback = null
    } finally {
      monitor.polling = false
    }
    if (this.monitor === monitor) Dashboard.updatePlayback(playback)
  }

  async open() {
    if (!this.canOpen) return
    this.stopMonitoring()
    Dashboard.clearPlayback()
    this.attempted = true
    this.connecting = true
    this.changed()
    show("Opening the stream in Kodi…")
    try {
      await Server.request(this.path + "/play", "POST")
      if (this.closed) return
      show("Waiting for Kodi to confirm playback…")
      const monitor: PlaybackMonitor = { polling: false }
      this.monitor = monitor
      monitor.timer = setInterval(() => this.refresh(monitor), 5000)
      void this.refresh(monitor)
    } catch (error) {
      if (this.closed) return
      if (error instanceof Server.RequestError && error.status === 409) {
        this.ready = false
        this.attempted = false
        show("Building the HLS buffer…")
      } else {
        show(errorMessage(error), "error")
      }
    } finally {
      this.connecting = false
      if (!this.closed) this.changed()
    }
  }
}
