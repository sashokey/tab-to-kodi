namespace Capture {
  type Starting = { phase: "starting"; cancel: AbortController; media?: MediaStream }
  type State = { phase: "idle" } | Starting | { phase: "recording"; session: CaptureSession } | { phase: "stopping" }
  let state: State = { phase: "idle" }

  function current() { return state.phase === "recording" ? state.session : undefined }
  export function busy() { return state.phase !== "idle" }
  export function canStop() { return state.phase === "recording" }
  export function canPlay() { return !!current()?.playback.canOpen }
  export function play() { return current()?.playback.open() }

  function release(media?: MediaStream) {
    media?.getTracks().forEach(track => track.stop())
  }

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
    const starting: Starting = { phase: "starting", cancel: new AbortController() }
    state = starting
    enableControls()
    try {
      const mimeType = TabVideo.recorderFormat()
      const windowFrameSizes = captureWindow && TabVideo.allowedWindowFrameSizes(captureWindow.size, mimeType)
      const request = JSON.stringify(options.server)
      await Server.request("/api/session/check", "POST", request)
      if (state !== starting) return
      if (navigator.userActivation?.isActive === false) {
        show("Settings checked. Click Start to choose a tab.")
        return
      }
      show("Choose a Chrome tab in the sharing dialog.")
      const captured = await navigator.mediaDevices.getDisplayMedia(options.capture)
      if (state !== starting) {
        release(captured)
        return
      }
      starting.media = captured
      const videoTrack = await TabVideo.verify(captured, options, starting.cancel.signal, windowFrameSizes)
      if (state !== starting) return
      const recorder = new MediaRecorder(captured, { mimeType, ...options.recorder })
      const { id } = await Server.readJson("/api/session", Responses.session, "POST", request)
      const path = "/api/session/" + id
      if (state !== starting) {
        await Server.request(path + "/stop", "POST", undefined, { keepalive: true })
        return
      }
      const active: CaptureSession = {
        path,
        playback: new KodiPlayback(path, enableControls),
        captured,
        recorder,
        uploads: new UploadQueue(path + "/data", settings, message => {
          if (current() !== active) return
          if (active.uploads.failures) showStat("upload-errors", active.uploads.failures + " in browser")
          void stopCapture(message, "error")
        }),
        options,
        mimeType,
        windowFrameSizes,
      }
      state = { phase: "recording", session: active }
      try {
        beginRecording(active, videoTrack)
      } catch (error) {
        await stopCapture(errorMessage(error), "error")
      }
    } catch (error) {
      if (state !== starting) return
      if (error instanceof Server.RequestError && error.status === 400) {
        controls["playlist-size"].closest("details")?.setAttribute("open", "")
      }
      if (error instanceof Error && error.name === "NotAllowedError") show("Tab sharing was canceled.")
      else show(errorMessage(error), "error")
    } finally {
      if (state === starting) {
        release(starting.media)
        state = { phase: "idle" }
      }
      enableControls()
    }
  }

  function beginRecording(active: CaptureSession, videoTrack: MediaStreamTrack) {
    const { recorder, options } = active
    for (const id of STAT_IDS) showStat(id)
    recorder.addEventListener("dataavailable", event => queueChunk(active, event.data))
    recorder.addEventListener("error", event => {
      if (current() === active) stopCapture("error" in event ? errorMessage(event.error) : "Chrome stopped recording.", "error")
    })
    videoTrack.addEventListener("ended", () => {
      if (current() === active) stopCapture(captureEndMessage(active, "Tab sharing ended."))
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
      if (current() !== active) return
      const changed = activeWindowCaptureError(active)
      if (changed) void stopCapture("Capture stopped. " + changed, "error")
    })
  }

  function activeWindowCaptureError(active: CaptureSession): string | undefined {
    const sizes = active.windowFrameSizes
    if (sizes) return TabVideo.windowCaptureError(active.captured.getVideoTracks()[0], sizes)
  }

  function queueChunk(active: CaptureSession, data: Blob) {
    if (current() !== active || !data.size) return
    const mismatch = activeWindowCaptureError(active)
    if (mismatch) {
      stopCapture("Capture stopped. " + mismatch, "error")
      return
    }
    active.uploads.enqueue(data)
  }

  async function refresh(active: CaptureSession) {
    if (current() !== active || active.polling) return
    active.polling = true
    try {
      const state = await Server.readJson(active.path, Responses.status)
      if (current() !== active) return
      if (state.error) {
        await stopCapture(state.error, "error")
        return
      }
      Dashboard.updateCaptureStats(active)
      Dashboard.updateStreamStats(state, active)
      await active.playback.updateReady(state.ready)
      enableControls()
    } catch (error) {
      if (current() === active) await stopCapture(errorMessage(error), "error")
    } finally {
      active.polling = false
    }
  }

  function captureEndMessage(active: CaptureSession, reason: string): string {
    const size = resolution(active.captured.getVideoTracks()[0]?.getSettings()) ?? active.lastVideoSize
    return size ? reason + " Last measured: " + size + "." : reason
  }

  export async function stopCapture(message?: string, tone = "normal", keepalive = false) {
    if (state.phase === "starting") {
      const starting = state
      state = { phase: "idle" }
      starting.cancel.abort()
      release(starting.media)
      show(message ?? "Capture stopped.", tone)
      enableControls()
      return
    }
    const active = current()
    if (!active) return
    const feedback = message ?? captureEndMessage(active, "Capture stopped.")
    state = { phase: "stopping" }
    clearInterval(active.timer)
    active.uploads.close()
    active.playback.close()
    if (active.recorder.state !== "inactive") active.recorder.stop()
    release(active.captured)
    Dashboard.release()
    show(feedback, tone)
    enableControls()
    try {
      await Server.request(active.path + "/stop", "POST", undefined, { keepalive })
    } catch (error) {
      if (!keepalive) show(feedback + " " + errorMessage(error), "error")
    } finally {
      state = { phase: "idle" }
      enableControls()
    }
  }
}
