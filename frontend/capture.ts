namespace Capture {
  let session: CaptureSession | undefined

  let changing = false

  export function isCurrent(active: CaptureSession) { return session === active }
  export function busy() { return changing || !!session }
  export function canStop() { return !!session && !changing }
  export function canPlay() { return canStop() && !!session?.ready && !session.connecting }
  export function play() { if (session) return KodiPlayback.open(session) }

  export async function startCapture() {
    if (!settings || busy() || SourceWindow.isOpening()) return
    const useNewWindow = controls["source-new"].checked
    const captureWindow = useNewWindow ? SourceWindow.matchingWindow() : undefined
    if (useNewWindow && !captureWindow) return
    if (!validateFields(FIELD_IDS)) return
    const options = currentOptions(captureWindow)
    if (!validKodiHost(options.server.kodiHost)) {
      show("Enter a local IPv4 address for Kodi.", "error")
      controls["kodi-host"].closest("details")?.setAttribute("open", "")
      controls["kodi-host"].focus()
      return
    }
    changing = true
    enableControls()
    let captured: MediaStream | undefined
    try {
      const mimeType = TabVideo.recorderFormat()
      const windowFrameSizes = captureWindow && TabVideo.allowedWindowFrameSizes(captureWindow.size, mimeType)
      const request = JSON.stringify(options.server)
      await Server.request("/api/session/check", "POST", request)
      if (navigator.userActivation?.isActive === false) {
        show("Settings checked. Click Start to choose a tab.")
        return
      }
      show("Choose a Chrome tab in the sharing dialog.")
      captured = await navigator.mediaDevices.getDisplayMedia(options.capture)
      const videoTrack = await TabVideo.verify(captured, options, windowFrameSizes)
      const recorder = new MediaRecorder(captured, { mimeType, ...options.recorder })
      const { id } = await Server.readJson<{ id: string }>("/api/session", "POST", request)
      const path = "/api/session/" + id
      const active: CaptureSession = {
        path,
        captured,
        recorder,
        uploads: new UploadQueue(path + "/data", settings.maxChunkBytes, message => {
          if (session !== active) return
          if (active.uploads.failures) showStat("upload-errors", active.uploads.failures + " in browser")
          void stopCapture(message, "error")
        }),
        options,
        mimeType,
        windowFrameSizes,
      }
      session = active
      beginRecording(active, videoTrack)
    } catch (error) {
      if (session) {
        await stopCapture(errorMessage(error), "error")
      } else {
        captured?.getTracks().forEach(track => track.stop())
        if (error instanceof Server.RequestError && error.status === 400) {
          controls["playlist-size"].closest("details")?.setAttribute("open", "")
        }
        if (error instanceof Error && error.name === "NotAllowedError") show("Tab sharing was canceled.")
        else show(errorMessage(error), "error")
      }
    } finally {
      changing = false
      enableControls()
    }
  }

  function beginRecording(active: CaptureSession, videoTrack: MediaStreamTrack) {
    const { recorder, options } = active
    for (const id of STAT_IDS) showStat(id)
    recorder.addEventListener("dataavailable", event => queueChunk(active, event.data))
    recorder.addEventListener("error", event => {
      if (session === active) stopCapture("error" in event ? errorMessage(event.error) : "Chrome stopped recording.", "error")
    })
    videoTrack.addEventListener("ended", () => {
      if (session === active) stopCapture(captureEndMessage(active, "Tab sharing ended."))
    }, { once: true })
    if (videoTrack.readyState === "ended") throw new Error("Tab sharing ended.")
    watchWindowSize(active, videoTrack)
    recorder.start(options.chunkMs)
    Dashboard.updateCaptureStats(active)
    active.timer = setInterval(() => refresh(active), 1000)
    show("Building the HLS buffer…")
  }

  function watchWindowSize(active: CaptureSession, track: MediaStreamTrack) {
    if (!active.windowFrameSizes) return
    const mismatch = activeWindowCaptureError(active)
    if (mismatch) throw new Error(mismatch)
    track.addEventListener("configurationchange", () => {
      if (session !== active) return
      const changed = activeWindowCaptureError(active)
      if (changed) void stopCapture("Capture stopped. " + changed, "error")
    })
  }

  function activeWindowCaptureError(active: CaptureSession): string | undefined {
    const sizes = active.windowFrameSizes
    if (sizes) return TabVideo.windowCaptureError(active.captured.getVideoTracks()[0], sizes)
  }

  function queueChunk(active: CaptureSession, data: Blob) {
    if (session !== active || !data.size) return
    const mismatch = activeWindowCaptureError(active)
    if (mismatch) {
      stopCapture("Capture stopped. " + mismatch, "error")
      return
    }
    active.uploads.enqueue(data)
  }

  async function refresh(active: CaptureSession) {
    if (session !== active || active.polling) return
    active.polling = true
    try {
      const state = await Server.readJson<StreamStatus>(active.path)
      if (session !== active) return
      if (state.error) {
        await stopCapture(state.error, "error")
        return
      }
      Dashboard.updateCaptureStats(active)
      Dashboard.updateStreamStats(state, active)
      active.ready = state.ready
      if (state.ready && !active.playAttempted) {
        await KodiPlayback.open(active)
      }
      enableControls()
    } catch (error) {
      if (session === active) await stopCapture(errorMessage(error), "error")
    } finally {
      active.polling = false
    }
  }

  function captureEndMessage(active: CaptureSession, reason: string): string {
    const size = resolution(active.captured.getVideoTracks()[0]?.getSettings()) ?? active.lastVideoSize
    return size ? reason + " Last measured: " + size + "." : reason
  }

  export async function stopCapture(message?: string, tone = "normal", keepalive = false) {
    const active = session
    if (!active) return
    const feedback = message ?? captureEndMessage(active, "Capture stopped.")
    session = undefined
    changing = true
    clearInterval(active.timer)
    active.uploads.close()
    KodiPlayback.stopMonitoring(active)
    if (active.recorder.state !== "inactive") active.recorder.stop()
    active.captured.getTracks().forEach(track => track.stop())
    Dashboard.release()
    show(feedback, tone)
    enableControls()
    try {
      await Server.request(active.path + "/stop", "POST", undefined, keepalive)
    } catch (error) {
      if (!keepalive) show(feedback + " " + errorMessage(error), "error")
    } finally {
      changing = false
      enableControls()
    }
  }
}
