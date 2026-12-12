type CaptureView = PlaybackView & {
  openSettings(): void
  showPlan(plan?: CapturePlan): void
  reset(): void
  uploadFailure(count: number): void
  updateCaptureStats(stats: CaptureStats): void
  updateStreamStats(status: StreamStatus, uploadFailures: number): void
  release(): void
}

function createCapture(view: CaptureView, limits: Pick<ServerSettings, "maxChunkBytes" | "maxQueueBytes">) {
  type Starting = { phase: "starting"; cancel: AbortController; media?: MediaStream }
  type State = { phase: "idle" } | Starting | { phase: "recording"; session: CaptureSession } | { phase: "stopping" }
  let state: State = { phase: "idle" }
  const retryLifetimeMs = 5000
  let retry: { request: string; expiresAt: number } | undefined

  function invalidateCheck() {
    retry = undefined
    view.showPlan()
  }

  function takeCheck(request: string) {
    const saved = retry
    retry = undefined
    return saved?.request === request && performance.now() < saved.expiresAt &&
      navigator.userActivation?.isActive === true
  }

  function current() { return state.phase === "recording" ? state.session : undefined }
  function busy() { return state.phase !== "idle" }
  function canStop() { return state.phase === "recording" }
  function canPlay() { return !!current()?.playback.canOpen }
  function play() { return current()?.playback.open() }

  function release(media?: MediaStream) {
    media?.getTracks().forEach(track => track.stop())
  }

  async function startCapture(options: StreamOptions, captureWindow?: WindowCapture) {
    if (busy()) return
    const starting: Starting = { phase: "starting", cancel: new AbortController() }
    state = starting
    view.changed()
    try {
      const request = JSON.stringify({ ...options.server, estimate: true })
      const checked = takeCheck(request)
      const mimeType = TabVideo.recorderFormat()
      const windowFrameSizes = captureWindow && TabVideo.allowedWindowFrameSizes(captureWindow.size, mimeType)
      if (!checked) {
        view.showPlan()
        const plan = await Server.readJson("/api/session/check", Responses.plan, "POST", request)
        if (state !== starting) return
        view.showPlan(plan)
        if (navigator.userActivation?.isActive === false) {
          retry = { request, expiresAt: performance.now() + retryLifetimeMs }
          view.show("Settings checked. Click Start to choose a tab.")
          return
        }
      }
      view.show("Choose a Chrome tab in the sharing dialog.")
      const captured = await navigator.mediaDevices.getDisplayMedia(options.capture)
      if (state !== starting) {
        release(captured)
        return
      }
      starting.media = captured
      if (windowFrameSizes) view.show("Waiting for the Chrome tab video…")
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
        playback: new KodiPlayback(path, view),
        captured,
        recorder,
        uploads: new UploadQueue(path + "/data", limits, message => {
          if (current() !== active) return
          if (active.uploads.failures) view.uploadFailure(active.uploads.failures)
          void stopCapture(message, "error")
        }),
        options,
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
        view.openSettings()
      }
      if (error instanceof Error && error.name === "NotAllowedError") view.show("Tab sharing was canceled.")
      else view.show(errorMessage(error), "error")
    } finally {
      if (state === starting) {
        release(starting.media)
        state = { phase: "idle" }
      }
      view.changed()
    }
  }

  function beginRecording(active: CaptureSession, videoTrack: MediaStreamTrack) {
    const { recorder, options } = active
    view.reset()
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
    sampleCapture(active)
    active.timer = setInterval(() => refresh(active), 1000)
    view.show("Building the HLS buffer…")
  }

  function sampleCapture(active: CaptureSession) {
    const { captured, options } = active
    const video = captured.getVideoTracks()[0]?.getSettings()
    if (video?.width && video.height) active.lastFrame = { width: video.width, height: video.height }
    view.updateCaptureStats({
      video,
      audio: captured.getAudioTracks()[0]?.getSettings?.(),
      requestedMute: options.capture.audio && options.capture.audio.suppressLocalAudioPlayback,
      queuedBytes: active.uploads.bytes,
    })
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
    let ready: boolean
    try {
      const state = await Server.readJson(active.path, Responses.status)
      if (current() !== active) return
      if (state.error) {
        await stopCapture(state.error, "error")
        return
      }
      sampleCapture(active)
      view.updateStreamStats(state, active.uploads.failures)
      ready = state.ready
    } catch (error) {
      if (current() === active) await stopCapture(errorMessage(error), "error")
      return
    } finally {
      active.polling = false
    }
    await active.playback.updateReady(ready)
    if (current() === active) view.changed()
  }

  function captureEndMessage(active: CaptureSession, reason: string): string {
    const size = resolution(active.captured.getVideoTracks()[0]?.getSettings()) ?? resolution(active.lastFrame)
    return size ? reason + " Last measured: " + size + "." : reason
  }

  async function stopCapture(message?: string, tone = "normal", keepalive = false) {
    if (state.phase === "starting") {
      const starting = state
      state = { phase: "idle" }
      starting.cancel.abort()
      release(starting.media)
      view.show(message ?? "Capture stopped.", tone)
      view.changed()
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
    view.release()
    view.show(feedback, tone)
    view.changed()
    try {
      await Server.request(active.path + "/stop", "POST", undefined, { keepalive })
    } catch (error) {
      if (!keepalive) view.show(feedback + " " + errorMessage(error), "error")
    } finally {
      state = { phase: "idle" }
      view.changed()
    }
  }

  return { busy, canStop, canPlay, play, startCapture, stopCapture, invalidateCheck }
}
