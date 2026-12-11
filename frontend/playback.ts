namespace KodiPlayback {
  export function stopMonitoring(active: CaptureSession) {
    clearInterval(active.monitor?.timer)
    active.monitor = undefined
  }

  async function refreshKodi(active: CaptureSession, monitor: PlaybackMonitor) {
    if (!Capture.isCurrent(active) || active.monitor !== monitor || monitor.polling) return
    monitor.polling = true
    let playback: Playback | null
    try {
      playback = (await Server.readJson<{ playback: Playback | null }>(active.path + "/kodi")).playback
    } catch {
      playback = null
    } finally {
      monitor.polling = false
    }
    if (!Capture.isCurrent(active) || active.monitor !== monitor) return
    Dashboard.updatePlayback(playback)
  }

  export async function open(active: CaptureSession) {
    if (!active.ready || active.connecting) return
    stopMonitoring(active)
    Dashboard.clearPlayback()
    active.playAttempted = true
    active.connecting = true
    enableControls()
    show("Opening the stream in Kodi…")
    try {
      await Server.request(active.path + "/play", "POST")
      if (Capture.isCurrent(active)) {
        show("Waiting for Kodi to confirm playback…")
        const monitor: PlaybackMonitor = { polling: false }
        active.monitor = monitor
        monitor.timer = setInterval(() => refreshKodi(active, monitor), 5000)
        void refreshKodi(active, monitor)
      }
    } catch (error) {
      if (!Capture.isCurrent(active)) return
      if (error instanceof Server.RequestError && error.status === 409) {
        active.ready = false
        active.playAttempted = false
        show("Building the HLS buffer…")
      } else {
        show(errorMessage(error), "error")
      }
    } finally {
      active.connecting = false
      enableControls()
    }
  }
}
