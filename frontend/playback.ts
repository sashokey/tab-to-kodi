type PlaybackMonitor = { polling: boolean; timer?: number }

type PlaybackView = {
  changed(): void
  show(message: string, tone?: string): void
  clearPlayback(): void
  updatePlayback(playback: Playback | null): void
}

class KodiPlayback {
  private monitor?: PlaybackMonitor
  private ready = false
  private attempted = false
  private connecting = false
  private closed = false

  constructor(private readonly path: string, private readonly view: PlaybackView) {}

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
      playback = (await Server.readJson(this.path + "/kodi", Responses.playback)).playback
    } catch {
      playback = null
    } finally {
      monitor.polling = false
    }
    if (this.monitor === monitor) this.view.updatePlayback(playback)
  }

  async open() {
    if (!this.canOpen) return
    this.stopMonitoring()
    this.view.clearPlayback()
    this.attempted = true
    this.connecting = true
    this.view.changed()
    this.view.show("Opening the stream in Kodi…")
    try {
      await Server.request(this.path + "/play", "POST")
      if (this.closed) return
      this.view.show("Waiting for Kodi to confirm playback…")
      const monitor: PlaybackMonitor = { polling: false }
      this.monitor = monitor
      monitor.timer = setInterval(() => this.refresh(monitor), 5000)
      void this.refresh(monitor)
    } catch (error) {
      if (this.closed) return
      if (error instanceof Server.RequestError && error.status === 409) {
        this.ready = false
        this.attempted = false
        this.view.show("Building the HLS buffer…")
      } else {
        this.view.show(errorMessage(error), "error")
      }
    } finally {
      this.connecting = false
      if (!this.closed) this.view.changed()
    }
  }
}
